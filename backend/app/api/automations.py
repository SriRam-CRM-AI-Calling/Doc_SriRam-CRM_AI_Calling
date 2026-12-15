from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.queue import ClinicTask, DoctorAlert
from app.services.automations import (
    broadcast_doctor_delay,
    create_recall_campaign,
    handle_post_care_checkin,
    handle_review_rating,
    schedule_due_reminders,
    schedule_visit_followups,
)

router = APIRouter(prefix="/clinic", tags=["automations"])
Db = Annotated[AsyncSession, Depends(get_session)]
OPS_ROLES = ("clinic_admin", "receptionist", "doctor")


class DelayBroadcastBody(BaseModel):
    delay_minutes: int = Field(ge=5, le=240)
    for_date: date | None = None


class PostCareBody(BaseModel):
    patient_id: str = Field(min_length=36, max_length=36)
    appointment_id: str | None = Field(default=None, min_length=36, max_length=36)
    call_id: str | None = Field(default=None, min_length=36, max_length=36)
    pain_score: int = Field(ge=1, le=10)
    fever: bool = False
    bleeding: bool = False
    medicine_taken: bool = True
    notes: str = Field(default="", max_length=500)


class ReviewBody(BaseModel):
    patient_id: str = Field(min_length=36, max_length=36)
    appointment_id: str | None = Field(default=None, min_length=36, max_length=36)
    call_id: str | None = Field(default=None, min_length=36, max_length=36)
    rating: int = Field(ge=1, le=5)
    feedback: str = Field(default="", max_length=500)


class RecallBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    inactive_days: int = Field(default=180, ge=30, le=1825)
    service_id: str | None = Field(default=None, min_length=36, max_length=36)
    specialty: str | None = Field(default=None, max_length=120)


@router.post("/doctors/{doctor_id}/delay-broadcast", dependencies=[Depends(require_csrf)])
async def doctor_delay_broadcast(
    doctor_id: str, body: DelayBroadcastBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "clinic_admin", "receptionist")
    clinic = require_clinic(identity)
    try:
        res = await broadcast_doctor_delay(
            db,
            clinic_id=clinic.id,
            doctor_id=doctor_id,
            delay_minutes=body.delay_minutes,
            for_date=body.for_date,
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await db.commit()
    return res


@router.post("/automations/run-schedulers", dependencies=[Depends(require_csrf)])
async def run_automation_schedulers(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    require_clinic(identity)
    reminders = await schedule_due_reminders(db)
    followups = await schedule_visit_followups(db)
    await db.commit()
    return {"reminders_scheduled": reminders, "followups_scheduled": followups}


@router.post("/automations/post-care", dependencies=[Depends(require_csrf)])
async def record_post_care(body: PostCareBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *OPS_ROLES)
    clinic = require_clinic(identity)
    res = await handle_post_care_checkin(
        db,
        clinic_id=clinic.id,
        patient_id=body.patient_id,
        appointment_id=body.appointment_id,
        call_id=body.call_id,
        pain_score=body.pain_score,
        fever=body.fever,
        bleeding=body.bleeding,
        medicine_taken=body.medicine_taken,
        notes=body.notes,
    )
    await db.commit()
    return res


@router.post("/automations/review", dependencies=[Depends(require_csrf)])
async def record_review(body: ReviewBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *OPS_ROLES)
    clinic = require_clinic(identity)
    res = await handle_review_rating(
        db,
        clinic_id=clinic.id,
        patient_id=body.patient_id,
        appointment_id=body.appointment_id,
        call_id=body.call_id,
        rating=body.rating,
        feedback=body.feedback,
    )
    await db.commit()
    return res


@router.post("/automations/recall-campaigns", status_code=201, dependencies=[Depends(require_csrf)])
async def launch_recall_campaign(body: RecallBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin", "receptionist")
    clinic = require_clinic(identity)
    try:
        res = await create_recall_campaign(
            db,
            clinic_id=clinic.id,
            name=body.name,
            inactive_days=body.inactive_days,
            service_id=body.service_id,
            specialty=body.specialty,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await db.commit()
    return res


@router.get("/tasks")
async def list_tasks(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(ClinicTask)
            .where(ClinicTask.clinic_id == clinic.id)
            .order_by(ClinicTask.created_at.desc())
            .limit(100)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": t.id,
                "task_type": t.task_type,
                "title": t.title,
                "details": t.details,
                "status": t.status,
                "assigned_role": t.assigned_role,
                "patient_id": t.patient_id,
                "appointment_id": t.appointment_id,
                "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
    }


@router.post("/tasks/{task_id}/resolve", dependencies=[Depends(require_csrf)])
async def resolve_task(task_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *OPS_ROLES)
    clinic = require_clinic(identity)
    task = (
        await db.execute(
            select(ClinicTask).where(ClinicTask.id == task_id, ClinicTask.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    task.status = "resolved"
    task.resolved_at = datetime.now(UTC)
    await db.commit()
    return {"id": task.id, "status": task.status}


@router.get("/alerts")
async def list_alerts(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(DoctorAlert)
            .where(DoctorAlert.clinic_id == clinic.id)
            .order_by(DoctorAlert.created_at.desc())
            .limit(100)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": a.id,
                "severity": a.severity,
                "channel": a.channel,
                "duty_doctor_number": a.duty_doctor_number,
                "message": a.message,
                "status": a.status,
                "patient_id": a.patient_id,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }
