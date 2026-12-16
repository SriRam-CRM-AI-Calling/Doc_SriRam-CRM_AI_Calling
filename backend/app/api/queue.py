from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.crypto import decrypt_text
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.crm import Lead
from app.models.queue import CallJob, Campaign, DndNumber
from app.services.queue_compliance import (
    VERIFIED_CONSENT_SOURCES,
    add_to_dnd,
    has_verified_lead_consent,
)

router = APIRouter(prefix="/clinic", tags=["queue"])
Db = Annotated[AsyncSession, Depends(get_session)]
QUEUE_WRITERS = ("clinic_admin", "receptionist")


class CampaignBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    stage: str | None = Field(default=None, max_length=32)
    source: str | None = Field(default=None, max_length=64)
    specialty: str | None = Field(default=None, max_length=120)
    score: str | None = Field(default=None, max_length=16)


class DndBody(BaseModel):
    phone: str = Field(min_length=10, max_length=24)
    reason: str = Field(default="Manual DND", max_length=250)


def _serialize_campaign(camp: Campaign, counts: dict[str, int]) -> dict:
    return {
        "id": camp.id,
        "name": camp.name,
        "filter": camp.filter_json,
        "status": camp.status,
        "total_count": camp.total_count,
        "counts": {
            "pending": counts.get("pending", 0),
            "processing": counts.get("processing", 0),
            "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0),
            "cancelled": counts.get("cancelled", 0),
            "paused": counts.get("paused", 0),
        },
        "created_at": camp.created_at.isoformat(),
    }


async def _campaign_json(db: AsyncSession, camp: Campaign) -> dict:
    rows = (
        await db.execute(
            select(CallJob.status, func.count())
            .where(CallJob.clinic_id == camp.clinic_id, CallJob.campaign_id == camp.id)
            .group_by(CallJob.status)
        )
    ).all()
    return _serialize_campaign(camp, {st: int(cnt) for st, cnt in rows})


@router.get("/campaigns")
async def list_campaigns(
    identity: CurrentIdentity,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    clinic = require_clinic(identity)
    camps = list(
        (
            await db.execute(
                select(Campaign)
                .where(Campaign.clinic_id == clinic.id)
                .order_by(Campaign.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars()
    )
    if not camps:
        return {"items": []}
    camp_ids = [c.id for c in camps]
    agg_rows = (
        await db.execute(
            select(CallJob.campaign_id, CallJob.status, func.count())
            .where(CallJob.clinic_id == clinic.id, CallJob.campaign_id.in_(camp_ids))
            .group_by(CallJob.campaign_id, CallJob.status)
        )
    ).all()
    counts_by_camp: dict[str, dict[str, int]] = {cid: {} for cid in camp_ids}
    for cid, st, cnt in agg_rows:
        if cid in counts_by_camp:
            counts_by_camp[cid][st] = int(cnt)
    return {"items": [_serialize_campaign(c, counts_by_camp[c.id]) for c in camps]}


@router.post("/campaigns", status_code=201, dependencies=[Depends(require_csrf)])
async def create_campaign(body: CampaignBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *QUEUE_WRITERS)
    clinic = require_clinic(identity)
    stmt = select(Lead).where(
        Lead.clinic_id == clinic.id,
        Lead.consent_source.in_(VERIFIED_CONSENT_SOURCES),
        Lead.consent_at.is_not(None),
        Lead.consent_proof.is_not(None),
        Lead.consent_proof != "",
    )
    if body.stage:
        stmt = stmt.where(Lead.stage == body.stage)
    if body.source:
        stmt = stmt.where(Lead.source == body.source)
    if body.specialty:
        stmt = stmt.where(Lead.specialty == body.specialty)
    if body.score:
        stmt = stmt.where(Lead.score == body.score)
    leads = list((await db.execute(stmt.limit(500))).scalars())

    filt = {
        k: v
        for k, v in {
            "stage": body.stage,
            "source": body.source,
            "specialty": body.specialty,
            "score": body.score,
        }.items()
        if v
    }
    camp = Campaign(
        clinic_id=clinic.id,
        name=body.name.strip(),
        filter_json=filt,
        status="draft",
        total_count=len(leads),
    )
    db.add(camp)
    await db.flush()

    now = datetime.now(UTC)
    for lead in leads:
        db.add(
            CallJob(
                clinic_id=clinic.id,
                campaign_id=camp.id,
                lead_id=lead.id,
                patient_id=lead.patient_id,
                job_type="campaign",
                status="paused",
                run_after=now,
            )
        )
    await db.commit()
    return await _campaign_json(db, camp)


@router.post("/campaigns/{campaign_id}/{action}", dependencies=[Depends(require_csrf)])
async def control_campaign(
    campaign_id: str, action: str, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *QUEUE_WRITERS)
    if action not in ("start", "pause", "stop"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid campaign action")
    clinic = require_clinic(identity)
    camp = (
        await db.execute(
            select(Campaign).where(Campaign.id == campaign_id, Campaign.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if camp is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found")

    jobs = list(
        (
            await db.execute(
                select(CallJob).where(
                    CallJob.clinic_id == clinic.id, CallJob.campaign_id == camp.id
                )
            )
        ).scalars()
    )
    if action == "start":
        camp.status = "running"
        for job in jobs:
            if job.status == "paused":
                lead = (
                    await db.execute(
                        select(Lead).where(
                            Lead.id == job.lead_id,
                            Lead.clinic_id == clinic.id,
                            Lead.patient_id == job.patient_id,
                        )
                    )
                ).scalar_one_or_none()
                if has_verified_lead_consent(lead):
                    job.status = "pending"
                else:
                    job.status = "cancelled"
                    job.last_error = "missing_consent"
    elif action == "pause":
        camp.status = "paused"
        for job in jobs:
            if job.status == "pending":
                job.status = "paused"
    else:
        camp.status = "stopped"
        for job in jobs:
            if job.status in ("pending", "paused"):
                job.status = "cancelled"
    await db.commit()
    return await _campaign_json(db, camp)


@router.get("/dnd")
async def list_dnd(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(DndNumber)
            .where(DndNumber.clinic_id == clinic.id)
            .order_by(DndNumber.created_at.desc())
        )
    ).scalars()
    return {
        "items": [
            {
                "id": d.id,
                "phone": decrypt_text(d.phone_enc),
                "reason": d.reason,
                "created_at": d.created_at.isoformat(),
            }
            for d in rows
        ]
    }


@router.post("/dnd", status_code=201, dependencies=[Depends(require_csrf)])
async def create_dnd(body: DndBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *QUEUE_WRITERS)
    clinic = require_clinic(identity)
    try:
        entry = await add_to_dnd(db, clinic_id=clinic.id, phone=body.phone, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return {
        "id": entry.id,
        "phone": decrypt_text(entry.phone_enc),
        "reason": entry.reason,
    }


@router.delete("/dnd/{dnd_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_dnd(dnd_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, *QUEUE_WRITERS)
    clinic = require_clinic(identity)
    entry = (
        await db.execute(
            select(DndNumber).where(DndNumber.id == dnd_id, DndNumber.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "DND entry not found")
    await db.delete(entry)
    await db.commit()


@router.get("/call-jobs")
async def list_call_jobs(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(CallJob)
            .where(CallJob.clinic_id == clinic.id)
            .order_by(CallJob.run_after.desc())
            .limit(100)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": j.id,
                "campaign_id": j.campaign_id,
                "lead_id": j.lead_id,
                "job_type": j.job_type,
                "status": j.status,
                "attempts": j.attempts,
                "max_attempts": j.max_attempts,
                "run_after": j.run_after.isoformat(),
                "last_error": j.last_error,
            }
            for j in rows
        ]
    }
