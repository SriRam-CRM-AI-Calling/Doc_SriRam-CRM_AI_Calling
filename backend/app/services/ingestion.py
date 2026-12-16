import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import aiohttp
from app.models.clinic_setup import ClinicSettings
from app.models.crm import Lead
from app.models.queue import CallJob
from app.models.voice_calls import Call
from app.services.crm import upsert_patient_and_lead
from app.services.queue_compliance import (
    VERIFIED_CONSENT_SOURCES,
    is_inside_calling_window,
    next_window_start,
)
from app.services.templates import default_clinic_settings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def secret_digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def verify_secret(provided: str | None, expected_hash: str) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(secret_digest(provided), expected_hash)


async def _clinic_cfg(db: AsyncSession, clinic_id: str) -> dict:
    row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic_id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row.settings_json if row else default_clinic_settings()


async def ingest_lead_and_enqueue(
    db: AsyncSession,
    *,
    clinic_id: str,
    name: str,
    phone: str,
    source: str,
    consent_source: str = "form",
    consent_proof: str | None = None,
    consent_at: datetime | None = None,
    city: str | None = None,
    specialty: str | None = None,
    campaign: str | None = None,
    ad_id: str | None = None,
    notes: str | None = None,
    form_id: str | None = None,
    form_mappings: dict | None = None,
    default_specialty: str | None = None,
    event_id: str | None = None,
    now_utc: datetime | None = None,
) -> dict:
    if consent_source not in VERIFIED_CONSENT_SOURCES:
        raise ValueError("Invalid consent_source")
    if not consent_proof or not consent_proof.strip():
        raise ValueError("Verified consent_proof is required before queueing lead call")
    resolved_specialty = specialty
    if not resolved_specialty and form_mappings:
        for key in (form_id, campaign):
            if key and isinstance(form_mappings.get(key), dict):
                resolved_specialty = form_mappings[key].get("specialty") or resolved_specialty
                break
    if not resolved_specialty:
        resolved_specialty = default_specialty

    now = now_utc or datetime.now(UTC)
    custom_fields = {"form_id": form_id} if form_id else {}
    patient, lead, deduped = await upsert_patient_and_lead(
        db,
        clinic_id=clinic_id,
        actor_user_id=None,
        name=name,
        phone=phone,
        city=city,
        specialty=resolved_specialty,
        source=source,
        campaign=campaign,
        ad_id=ad_id,
        consent_source=consent_source,
        consent_proof=consent_proof,
        consent_at=consent_at or now,
        notes=notes,
        custom_fields=custom_fields,
        queued_for_call=True,
    )
    cfg = await _clinic_cfg(db, clinic_id)
    run_after = (
        now + timedelta(seconds=10)
        if is_inside_calling_window(cfg, now)
        else next_window_start(cfg, now)
    )
    idem_key = f"{source}:{event_id}" if event_id else None
    existing_job = None
    if idem_key:
        existing_job = (
            await db.execute(
                select(CallJob).where(
                    CallJob.clinic_id == clinic_id, CallJob.idempotency_key == idem_key
                )
            )
        ).scalar_one_or_none()
    if existing_job is None:
        existing_job = (
            await db.execute(
                select(CallJob).where(
                    CallJob.clinic_id == clinic_id,
                    CallJob.lead_id == lead.id,
                    CallJob.job_type == "new_lead",
                    CallJob.status.in_(("pending", "processing", "paused")),
                )
            )
        ).scalar_one_or_none()
    if existing_job is not None:
        return {
            "lead_id": lead.id,
            "patient_id": patient.id,
            "deduped": deduped,
            "specialty": lead.specialty,
            "job_id": existing_job.id,
            "job_reused": True,
            "run_after": existing_job.run_after.isoformat(),
        }

    job = CallJob(
        clinic_id=clinic_id,
        lead_id=lead.id,
        patient_id=patient.id,
        job_type="new_lead",
        status="pending",
        run_after=run_after,
        idempotency_key=idem_key,
    )
    db.add(job)
    await db.flush()
    return {
        "lead_id": lead.id,
        "patient_id": patient.id,
        "deduped": deduped,
        "specialty": lead.specialty,
        "job_id": job.id,
        "job_reused": False,
        "run_after": run_after.isoformat(),
    }


async def fetch_meta_lead_graph(page_token: str, leadgen_id: str) -> dict:
    from app.core.config import settings

    url = f"{settings.meta_graph_base_url.rstrip('/')}/{leadgen_id}"
    headers = {"Authorization": f"Bearer {page_token}"}
    async with (
        aiohttp.ClientSession() as session,
        session.get(
            url,
            headers=headers,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp,
    ):
        resp.raise_for_status()
        return await resp.json()


def extract_meta_fields(graph_payload: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in graph_payload.get("field_data") or []:
        key = str(entry.get("name") or "").strip().lower()
        values = entry.get("values") or []
        if key and values:
            out[key] = str(values[0]).strip()
    return out


async def source_report(db: AsyncSession, *, clinic_id: str, days: int = 90) -> list[dict]:
    from sqlalchemy import case, func

    cutoff = datetime.now(UTC) - timedelta(days=days)
    connected_sq = (
        select(Call.lead_id)
        .where(
            Call.clinic_id == clinic_id,
            Call.lead_id.is_not(None),
            Call.status.in_(("in_progress", "completed")),
            Call.outcome != "no_answer",
        )
        .distinct()
        .subquery()
    )
    campaign_col = func.coalesce(Lead.campaign, "direct")
    rows = (
        await db.execute(
            select(
                Lead.source,
                campaign_col.label("campaign"),
                func.count(Lead.id),
                func.count(connected_sq.c.lead_id),
                func.coalesce(
                    func.sum(
                        case(
                            (Lead.stage.in_(("Appointment booked", "Visited", "Treatment started")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (Lead.stage.in_(("Visited", "Treatment started")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .outerjoin(connected_sq, Lead.id == connected_sq.c.lead_id)
            .where(Lead.clinic_id == clinic_id, Lead.created_at >= cutoff)
            .group_by(Lead.source, campaign_col)
            .order_by(Lead.source, campaign_col)
        )
    ).all()
    return [
        {
            "source": src,
            "campaign": camp,
            "leads": int(total),
            "connected": int(conn),
            "booked": int(booked),
            "visited": int(visited),
        }
        for src, camp, total, conn, booked, visited in rows
    ]
