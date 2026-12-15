import hashlib
import hmac
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import aiohttp
from app.models.clinic_setup import ClinicSettings
from app.models.crm import Lead
from app.models.queue import CallJob
from app.models.voice_calls import Call
from app.services.crm import upsert_patient_and_lead
from app.services.queue_compliance import is_inside_calling_window, next_window_start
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
    city: str | None = None,
    specialty: str | None = None,
    campaign: str | None = None,
    ad_id: str | None = None,
    notes: str | None = None,
    form_id: str | None = None,
    form_mappings: dict | None = None,
    default_specialty: str | None = None,
    now_utc: datetime | None = None,
) -> dict:
    resolved_specialty = specialty
    if not resolved_specialty and form_mappings:
        for key in (form_id, campaign):
            if key and isinstance(form_mappings.get(key), dict):
                resolved_specialty = form_mappings[key].get("specialty") or resolved_specialty
                break
    if not resolved_specialty:
        resolved_specialty = default_specialty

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
        notes=notes,
        custom_fields=custom_fields,
        queued_for_call=True,
    )

    now = now_utc or datetime.now(UTC)
    cfg = await _clinic_cfg(db, clinic_id)
    run_after = (
        now + timedelta(seconds=10)
        if is_inside_calling_window(cfg, now)
        else next_window_start(cfg, now)
    )
    job = CallJob(
        clinic_id=clinic_id,
        lead_id=lead.id,
        patient_id=patient.id,
        job_type="new_lead",
        status="pending",
        run_after=run_after,
    )
    db.add(job)
    await db.flush()
    return {
        "lead_id": lead.id,
        "patient_id": patient.id,
        "deduped": deduped,
        "specialty": lead.specialty,
        "job_id": job.id,
        "run_after": run_after.isoformat(),
    }


async def fetch_meta_lead_graph(page_token: str, leadgen_id: str) -> dict:
    url = f"https://graph.facebook.com/v21.0/{leadgen_id}"
    async with (
        aiohttp.ClientSession() as session,
        session.get(url, params={"access_token": page_token}, timeout=aiohttp.ClientTimeout(total=10)) as resp,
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


async def source_report(db: AsyncSession, *, clinic_id: str) -> list[dict]:
    leads = list((await db.execute(select(Lead).where(Lead.clinic_id == clinic_id))).scalars())
    connected_lead_ids = set(
        (
            await db.execute(
                select(Call.lead_id).where(
                    Call.clinic_id == clinic_id,
                    Call.lead_id.is_not(None),
                    Call.status.in_(("in_progress", "completed")),
                    Call.outcome != "no_answer",
                )
            )
        ).scalars()
    )

    grouped: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"leads": 0, "connected": 0, "booked": 0, "visited": 0}
    )
    for lead in leads:
        key = (lead.source, lead.campaign or "direct")
        bucket = grouped[key]
        bucket["leads"] += 1
        if lead.id in connected_lead_ids:
            bucket["connected"] += 1
        if lead.stage in ("Appointment booked", "Visited", "Treatment started"):
            bucket["booked"] += 1
        if lead.stage in ("Visited", "Treatment started"):
            bucket["visited"] += 1

    return [
        {"source": src, "campaign": camp, **counts}
        for (src, camp), counts in sorted(grouped.items())
    ]
