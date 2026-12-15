import re
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.clinic_setup import (
    FAQ,
    Branch,
    ClinicSettings,
    Doctor,
    DoctorSchedule,
    ScheduleException,
    Service,
)
from app.models.identity import AuditLog
from app.services.clinic_import import parse_tabular_upload
from app.services.templates import CALL_TYPES, build_agent_preview, default_clinic_settings

router = APIRouter(prefix="/clinic", tags=["clinic-setup"])
Db = Annotated[AsyncSession, Depends(get_session)]
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsBody(BaseModel):
    agent_name: str = Field(min_length=1, max_length=80)
    agent_gender: Literal["female", "male", "neutral"] = "female"
    languages: list[str] = Field(min_length=1, max_length=10)
    greeting_override: str = Field(default="", max_length=400)
    calling_window_start: str = Field(default="09:00")
    calling_window_end: str = Field(default="20:00")
    emergency_number: str = Field(default="112", min_length=2, max_length=32)
    transfer_number: str = Field(default="", max_length=32)
    duty_doctor_number: str = Field(default="", max_length=32)
    do_not_say: list[str] = Field(default_factory=list, max_length=50)
    offers: list[str] = Field(default_factory=list, max_length=50)
    review_link: str = Field(default="", max_length=300)
    map_link: str = Field(default="", max_length=300)
    whatsapp_enabled: bool = True
    inbound_mode: Literal["always_ai", "after_hours_only", "when_staff_busy"] = "always_ai"
    reminder_enabled: bool = True
    reminder_hours_before: int = Field(default=3, ge=1, le=48)
    delay_enabled: bool = True
    delay_whatsapp_wait_minutes: int = Field(default=10, ge=1, le=60)
    post_care_enabled: bool = True
    review_enabled: bool = True
    review_hours_after: int = Field(default=2, ge=1, le=48)
    recall_enabled: bool = True

    @field_validator("calling_window_start", "calling_window_end")
    @classmethod
    def valid_hhmm(cls, value: str) -> str:
        if not TIME_RE.match(value):
            raise ValueError("Time must be HH:MM")
        return value


class BranchBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    address: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=32)


class DoctorBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    specialty: str = Field(min_length=2, max_length=120)
    qualification: str | None = Field(default=None, max_length=200)


class ServiceBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    specialty: str = Field(min_length=2, max_length=120)
    fee_min: int = Field(ge=0, le=10_000_000)
    fee_max: int = Field(ge=0, le=10_000_000)
    post_care_after_hours: int | None = Field(default=None, ge=1, le=336)

    @field_validator("fee_max")
    @classmethod
    def check_fee_range(cls, value: int, info) -> int:
        fee_min = info.data.get("fee_min", 0)
        if value < fee_min:
            raise ValueError("fee_max must be >= fee_min")
        return value


class ScheduleBody(BaseModel):
    doctor_id: str = Field(min_length=36, max_length=36)
    branch_id: str | None = Field(default=None, min_length=36, max_length=36)
    weekday: int = Field(ge=0, le=6)
    start_time: str
    end_time: str
    slot_minutes: int = Field(default=15, ge=5, le=120)

    @field_validator("start_time", "end_time")
    @classmethod
    def valid_hhmm(cls, value: str) -> str:
        if not TIME_RE.match(value):
            raise ValueError("Time must be HH:MM")
        return value

    @field_validator("end_time")
    @classmethod
    def end_after_start(cls, value: str, info) -> str:
        start = info.data.get("start_time", "")
        if start and value <= start:
            raise ValueError("end_time must be after start_time")
        return value


class ExceptionBody(BaseModel):
    doctor_id: str | None = Field(default=None, min_length=36, max_length=36)
    exception_date: date
    is_off: bool = True
    reason: str | None = Field(default=None, max_length=200)


class FAQBody(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)


@router.get("/settings")
async def get_settings(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic.id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return {"version": 0, "settings": default_clinic_settings()}
    return {"version": row.version, "settings": row.settings_json}


@router.put("/settings", dependencies=[Depends(require_csrf)])
async def save_settings(body: SettingsBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    latest = await db.scalar(
        select(func.max(ClinicSettings.version)).where(ClinicSettings.clinic_id == clinic.id)
    )
    next_version = (latest or 0) + 1
    row = ClinicSettings(
        clinic_id=clinic.id,
        version=next_version,
        settings_json=body.model_dump(),
        created_by_user_id=identity.user.id,
    )
    db.add(row)
    await db.flush()
    db.add(
        AuditLog(
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            action="settings_updated",
            target_id=row.id,
        )
    )
    await db.commit()
    return {"version": row.version, "settings": row.settings_json}


@router.get("/branches")
async def list_branches(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(select(Branch).where(Branch.clinic_id == clinic.id).order_by(Branch.name))
    ).scalars()
    return {
        "items": [
            {"id": b.id, "name": b.name, "address": b.address, "phone": b.phone, "active": b.active}
            for b in rows
        ]
    }


@router.post("/branches", status_code=201, dependencies=[Depends(require_csrf)])
async def create_branch(body: BranchBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    branch = Branch(
        clinic_id=clinic.id,
        name=body.name.strip(),
        address=body.address.strip() if body.address else None,
        phone=body.phone.strip() if body.phone else None,
    )
    db.add(branch)
    await db.commit()
    return {
        "id": branch.id,
        "name": branch.name,
        "address": branch.address,
        "phone": branch.phone,
        "active": branch.active,
    }


@router.delete("/branches/{branch_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_branch(branch_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    branch = (
        await db.execute(select(Branch).where(Branch.id == branch_id, Branch.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if branch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Branch not found")
    await db.delete(branch)
    await db.commit()


@router.get("/doctors")
async def list_doctors(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(select(Doctor).where(Doctor.clinic_id == clinic.id).order_by(Doctor.name))
    ).scalars()
    return {
        "items": [
            {
                "id": d.id,
                "name": d.name,
                "specialty": d.specialty,
                "qualification": d.qualification,
                "active": d.active,
            }
            for d in rows
        ]
    }


@router.post("/doctors", status_code=201, dependencies=[Depends(require_csrf)])
async def create_doctor(body: DoctorBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    doc = Doctor(
        clinic_id=clinic.id,
        name=body.name.strip(),
        specialty=body.specialty.strip(),
        qualification=body.qualification.strip() if body.qualification else None,
    )
    db.add(doc)
    await db.commit()
    return {
        "id": doc.id,
        "name": doc.name,
        "specialty": doc.specialty,
        "qualification": doc.qualification,
        "active": doc.active,
    }


@router.delete("/doctors/{doctor_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_doctor(doctor_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    doc = (
        await db.execute(select(Doctor).where(Doctor.id == doctor_id, Doctor.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    await db.delete(doc)
    await db.commit()


@router.get("/services")
async def list_services(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(Service).where(Service.clinic_id == clinic.id).order_by(Service.name)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": s.id,
                "name": s.name,
                "specialty": s.specialty,
                "fee_min": s.fee_min,
                "fee_max": s.fee_max,
                "post_care_after_hours": s.post_care_after_hours,
                "active": s.active,
            }
            for s in rows
        ]
    }


@router.post("/services", status_code=201, dependencies=[Depends(require_csrf)])
async def create_service(body: ServiceBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    svc = Service(
        clinic_id=clinic.id,
        name=body.name.strip(),
        specialty=body.specialty.strip(),
        fee_min=body.fee_min,
        fee_max=body.fee_max,
        post_care_after_hours=body.post_care_after_hours,
    )
    db.add(svc)
    await db.commit()
    return {
        "id": svc.id,
        "name": svc.name,
        "specialty": svc.specialty,
        "fee_min": svc.fee_min,
        "fee_max": svc.fee_max,
        "post_care_after_hours": svc.post_care_after_hours,
        "active": svc.active,
    }


@router.delete("/services/{service_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_service(service_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    svc = (
        await db.execute(
            select(Service).where(Service.id == service_id, Service.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if svc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Service not found")
    await db.delete(svc)
    await db.commit()


@router.get("/schedules")
async def list_schedules(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(DoctorSchedule)
            .where(DoctorSchedule.clinic_id == clinic.id)
            .order_by(DoctorSchedule.weekday, DoctorSchedule.start_time)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": s.id,
                "doctor_id": s.doctor_id,
                "branch_id": s.branch_id,
                "weekday": s.weekday,
                "start_time": s.start_time,
                "end_time": s.end_time,
                "slot_minutes": s.slot_minutes,
            }
            for s in rows
        ]
    }


@router.post("/schedules", status_code=201, dependencies=[Depends(require_csrf)])
async def create_schedule(body: ScheduleBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    doc = (
        await db.execute(
            select(Doctor).where(Doctor.id == body.doctor_id, Doctor.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    if body.branch_id is not None:
        branch = (
            await db.execute(
                select(Branch).where(Branch.id == body.branch_id, Branch.clinic_id == clinic.id)
            )
        ).scalar_one_or_none()
        if branch is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Branch not found")
    sched = DoctorSchedule(
        clinic_id=clinic.id,
        doctor_id=body.doctor_id,
        branch_id=body.branch_id,
        weekday=body.weekday,
        start_time=body.start_time,
        end_time=body.end_time,
        slot_minutes=body.slot_minutes,
    )
    db.add(sched)
    await db.commit()
    return {
        "id": sched.id,
        "doctor_id": sched.doctor_id,
        "branch_id": sched.branch_id,
        "weekday": sched.weekday,
        "start_time": sched.start_time,
        "end_time": sched.end_time,
        "slot_minutes": sched.slot_minutes,
    }


@router.delete("/schedules/{schedule_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_schedule(schedule_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    sched = (
        await db.execute(
            select(DoctorSchedule).where(
                DoctorSchedule.id == schedule_id, DoctorSchedule.clinic_id == clinic.id
            )
        )
    ).scalar_one_or_none()
    if sched is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Schedule not found")
    await db.delete(sched)
    await db.commit()


@router.get("/schedule-exceptions")
async def list_exceptions(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(ScheduleException)
            .where(ScheduleException.clinic_id == clinic.id)
            .order_by(ScheduleException.exception_date)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": e.id,
                "doctor_id": e.doctor_id,
                "exception_date": e.exception_date.isoformat(),
                "is_off": e.is_off,
                "reason": e.reason,
            }
            for e in rows
        ]
    }


@router.post("/schedule-exceptions", status_code=201, dependencies=[Depends(require_csrf)])
async def create_exception(body: ExceptionBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    if body.doctor_id is not None:
        doc = (
            await db.execute(
                select(Doctor).where(Doctor.id == body.doctor_id, Doctor.clinic_id == clinic.id)
            )
        ).scalar_one_or_none()
        if doc is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    exc = ScheduleException(
        clinic_id=clinic.id,
        doctor_id=body.doctor_id,
        exception_date=body.exception_date,
        is_off=body.is_off,
        reason=body.reason.strip() if body.reason else None,
    )
    db.add(exc)
    await db.commit()
    return {
        "id": exc.id,
        "doctor_id": exc.doctor_id,
        "exception_date": exc.exception_date.isoformat(),
        "is_off": exc.is_off,
        "reason": exc.reason,
    }


@router.delete(
    "/schedule-exceptions/{exception_id}", status_code=204, dependencies=[Depends(require_csrf)]
)
async def delete_exception(exception_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    exc = (
        await db.execute(
            select(ScheduleException).where(
                ScheduleException.id == exception_id, ScheduleException.clinic_id == clinic.id
            )
        )
    ).scalar_one_or_none()
    if exc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Schedule exception not found")
    await db.delete(exc)
    await db.commit()


@router.get("/faqs")
async def list_faqs(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(select(FAQ).where(FAQ.clinic_id == clinic.id).order_by(FAQ.created_at))
    ).scalars()
    return {
        "items": [{"id": f.id, "question": f.question, "answer": f.answer} for f in rows]
    }


@router.post("/faqs", status_code=201, dependencies=[Depends(require_csrf)])
async def create_faq(body: FAQBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    faq = FAQ(clinic_id=clinic.id, question=body.question.strip(), answer=body.answer.strip())
    db.add(faq)
    await db.commit()
    return {"id": faq.id, "question": faq.question, "answer": faq.answer}


@router.delete("/faqs/{faq_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def delete_faq(faq_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    faq = (
        await db.execute(select(FAQ).where(FAQ.id == faq_id, FAQ.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if faq is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "FAQ not found")
    await db.delete(faq)
    await db.commit()


@router.post("/import/{kind}", dependencies=[Depends(require_csrf)])
async def import_fixed_rows(
    kind: Literal["doctors", "services", "faqs"],
    identity: CurrentIdentity,
    db: Db,
    file: Annotated[UploadFile, File()],
) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    raw = await file.read()
    try:
        rows = parse_tabular_upload(file.filename or "", raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    created = 0
    errors: list[dict] = []
    for row in rows:
        d = row.data
        try:
            if kind == "doctors":
                body = DoctorBody(
                    name=d.get("name", ""),
                    specialty=d.get("specialty", ""),
                    qualification=d.get("qualification") or None,
                )
                db.add(
                    Doctor(
                        clinic_id=clinic.id,
                        name=body.name.strip(),
                        specialty=body.specialty.strip(),
                        qualification=body.qualification.strip() if body.qualification else None,
                    )
                )
            elif kind == "services":
                body = ServiceBody(
                    name=d.get("name", ""),
                    specialty=d.get("specialty", ""),
                    fee_min=int(d.get("fee_min", "0") or 0),
                    fee_max=int(d.get("fee_max", "0") or 0),
                )
                db.add(
                    Service(
                        clinic_id=clinic.id,
                        name=body.name.strip(),
                        specialty=body.specialty.strip(),
                        fee_min=body.fee_min,
                        fee_max=body.fee_max,
                    )
                )
            else:
                body = FAQBody(question=d.get("question", ""), answer=d.get("answer", ""))
                db.add(
                    FAQ(
                        clinic_id=clinic.id,
                        question=body.question.strip(),
                        answer=body.answer.strip(),
                    )
                )
            created += 1
        except (ValueError, ValidationError) as exc:
            errors.append({"row": row.row_number, "error": str(exc)})
    if created:
        await db.commit()
    return {"created": created, "errors": errors}


@router.get("/agent-preview")
async def agent_preview(
    identity: CurrentIdentity,
    db: Db,
    call_type: str = Query(default="new_lead"),
) -> dict:
    clinic = require_clinic(identity)
    if call_type not in CALL_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unsupported call_type")
    return await build_agent_preview(db, clinic, call_type)
