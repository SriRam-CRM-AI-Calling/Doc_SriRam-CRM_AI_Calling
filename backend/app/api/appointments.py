from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.appointments import Appointment
from app.models.clinic_setup import Doctor
from app.models.crm import Patient
from app.services.appointments import (
    IST,
    ConflictError,
    NotFoundError,
    book_appointment,
    cancel_appointment,
    find_slots,
    mark_no_show,
    mark_visited,
    register_walk_in,
    reschedule_appointment,
    serialize_appointment,
)

router = APIRouter(prefix="/clinic", tags=["appointments"])
Db = Annotated[AsyncSession, Depends(get_session)]
APPT_WRITERS = ("clinic_admin", "receptionist")


class BookBody(BaseModel):
    doctor_id: str = Field(min_length=36, max_length=36)
    patient_id: str = Field(min_length=36, max_length=36)
    lead_id: str | None = Field(default=None, min_length=36, max_length=36)
    branch_id: str | None = Field(default=None, min_length=36, max_length=36)
    service_id: str | None = Field(default=None, min_length=36, max_length=36)
    slot_start: datetime
    source: Literal["ai_call", "staff", "walk_in"] = "staff"


class RescheduleBody(BaseModel):
    slot_start: datetime


class WalkInBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=10, max_length=24)
    doctor_id: str = Field(min_length=36, max_length=36)
    slot_start: datetime
    specialty: str | None = Field(default=None, max_length=120)


@router.get("/slots")
async def get_slots(
    identity: CurrentIdentity,
    db: Db,
    doctor_id: Annotated[str, Query(min_length=36, max_length=36)],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
) -> dict:
    clinic = require_clinic(identity)
    try:
        items = await find_slots(
            db, clinic_id=clinic.id, doctor_id=doctor_id, date_from=date_from, date_to=date_to
        )
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {"items": items}


@router.get("/appointments")
async def list_appointments(
    identity: CurrentIdentity,
    db: Db,
    doctor_id: str | None = Query(default=None),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> dict:
    clinic = require_clinic(identity)
    stmt = (
        select(Appointment, Patient, Doctor)
        .join(Patient, Appointment.patient_id == Patient.id)
        .join(Doctor, Appointment.doctor_id == Doctor.id)
        .where(Appointment.clinic_id == clinic.id)
    )
    if doctor_id:
        stmt = stmt.where(Appointment.doctor_id == doctor_id)
    if date_from:
        stmt = stmt.where(Appointment.slot_start >= datetime.combine(date_from, time.min, tzinfo=IST))
    if date_to:
        stmt = stmt.where(
            Appointment.slot_start
            <= datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=IST)
        )
    rows = (await db.execute(stmt.order_by(Appointment.slot_start).limit(300))).all()
    return {"items": [serialize_appointment(a, p, d) for a, p, d in rows]}


@router.post("/appointments", status_code=201, dependencies=[Depends(require_csrf)])
async def create_appointment(body: BookBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt = await book_appointment(
            db,
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            doctor_id=body.doctor_id,
            patient_id=body.patient_id,
            slot_start=body.slot_start,
            source=body.source,
            lead_id=body.lead_id,
            branch_id=body.branch_id,
            service_id=body.service_id,
        )
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    patient = await db.get(Patient, appt.patient_id)
    doctor = await db.get(Doctor, appt.doctor_id)
    return serialize_appointment(appt, patient, doctor)


@router.patch("/appointments/{appointment_id}/reschedule", dependencies=[Depends(require_csrf)])
async def reschedule(
    appointment_id: str, body: RescheduleBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt = await reschedule_appointment(
            db, clinic_id=clinic.id, appointment_id=appointment_id, new_slot_start=body.slot_start
        )
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    patient = await db.get(Patient, appt.patient_id)
    doctor = await db.get(Doctor, appt.doctor_id)
    return serialize_appointment(appt, patient, doctor)


@router.post("/appointments/{appointment_id}/cancel", dependencies=[Depends(require_csrf)])
async def cancel(appointment_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt = await cancel_appointment(db, clinic_id=clinic.id, appointment_id=appointment_id)
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return serialize_appointment(appt)


@router.post("/appointments/{appointment_id}/visited", dependencies=[Depends(require_csrf)])
async def visited(appointment_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt = await mark_visited(
            db, clinic_id=clinic.id, actor_user_id=identity.user.id, appointment_id=appointment_id
        )
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return serialize_appointment(appt)


@router.post("/appointments/{appointment_id}/no-show", dependencies=[Depends(require_csrf)])
async def no_show(appointment_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt = await mark_no_show(db, clinic_id=clinic.id, appointment_id=appointment_id)
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return serialize_appointment(appt)


@router.post("/walk-in", status_code=201, dependencies=[Depends(require_csrf)])
async def walk_in(body: WalkInBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *APPT_WRITERS)
    clinic = require_clinic(identity)
    try:
        appt, lead, matched_existing = await register_walk_in(
            db,
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            name=body.name,
            phone=body.phone,
            doctor_id=body.doctor_id,
            slot_start=body.slot_start,
            specialty=body.specialty,
        )
        await db.commit()
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {
        "appointment": serialize_appointment(appt),
        "lead_id": lead.id,
        "campaign": lead.campaign,
        "matched_existing_lead": matched_existing,
    }
