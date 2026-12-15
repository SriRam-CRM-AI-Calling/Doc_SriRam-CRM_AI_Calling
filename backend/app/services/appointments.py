from datetime import UTC, date, datetime, time, timedelta, timezone

from app.core.crypto import decrypt_text, normalize_indian_phone, phone_lookup_hash
from app.models.appointments import ACTIVE_APPOINTMENT_STATUSES, Appointment
from app.models.clinic_setup import Doctor, DoctorSchedule, ScheduleException
from app.models.crm import Lead, LeadEvent, Patient
from app.services.crm import upsert_patient_and_lead
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

IST = timezone(timedelta(hours=5, minutes=30), "IST")


class NotFoundError(ValueError):
    pass


class ConflictError(ValueError):
    pass


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _set_lead_stage(
    db: AsyncSession,
    *,
    clinic_id: str,
    lead: Lead,
    new_stage: str,
    actor_user_id: str | None,
    detail: str,
) -> None:
    if lead.stage == new_stage:
        return
    prev = lead.stage
    lead.stage = new_stage
    db.add(
        LeadEvent(
            clinic_id=clinic_id,
            lead_id=lead.id,
            actor_user_id=actor_user_id,
            event_type="stage_changed",
            detail=f"{prev} -> {new_stage} ({detail})",
        )
    )


async def find_slots(
    db: AsyncSession,
    *,
    clinic_id: str,
    doctor_id: str,
    date_from: date,
    date_to: date,
) -> list[dict]:
    if date_to < date_from or (date_to - date_from).days > 31:
        raise ValueError("Date range must be 0-31 days")
    doctor = (
        await db.execute(
            select(Doctor).where(Doctor.id == doctor_id, Doctor.clinic_id == clinic_id)
        )
    ).scalar_one_or_none()
    if doctor is None:
        raise NotFoundError("Doctor not found")

    schedules = list(
        (
            await db.execute(
                select(DoctorSchedule).where(
                    DoctorSchedule.clinic_id == clinic_id,
                    DoctorSchedule.doctor_id == doctor.id,
                )
            )
        ).scalars()
    )
    exceptions = list(
        (
            await db.execute(
                select(ScheduleException).where(
                    ScheduleException.clinic_id == clinic_id,
                    ScheduleException.exception_date >= date_from,
                    ScheduleException.exception_date <= date_to,
                    or_(
                        ScheduleException.doctor_id == doctor.id,
                        ScheduleException.doctor_id.is_(None),
                    ),
                )
            )
        ).scalars()
    )
    off_dates = {exc.exception_date for exc in exceptions if exc.is_off}

    range_start = datetime.combine(date_from, time.min, tzinfo=IST).astimezone(UTC)
    range_end = datetime.combine(date_to, time.max, tzinfo=IST).astimezone(UTC)
    booked_rows = (
        await db.execute(
            select(Appointment.slot_start).where(
                Appointment.clinic_id == clinic_id,
                Appointment.doctor_id == doctor.id,
                Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                Appointment.slot_start >= range_start,
                Appointment.slot_start <= range_end,
            )
        )
    ).scalars()
    booked_starts = {_as_utc(dt) for dt in booked_rows}

    slots: list[dict] = []
    cur = date_from
    while cur <= date_to:
        if cur not in off_dates:
            wd = cur.weekday()
            for sched in schedules:
                if sched.weekday != wd:
                    continue
                sh, sm = map(int, sched.start_time.split(":"))
                eh, em = map(int, sched.end_time.split(":"))
                cursor = datetime.combine(cur, time(sh, sm), tzinfo=IST)
                end_dt = datetime.combine(cur, time(eh, em), tzinfo=IST)
                step = timedelta(minutes=sched.slot_minutes)
                while cursor + step <= end_dt:
                    utc_start = cursor.astimezone(UTC)
                    utc_end = (cursor + step).astimezone(UTC)
                    if utc_start not in booked_starts:
                        slots.append(
                            {
                                "doctor_id": doctor.id,
                                "branch_id": sched.branch_id,
                                "slot_start": utc_start.isoformat(),
                                "slot_end": utc_end.isoformat(),
                                "local_time": cursor.strftime("%Y-%m-%d %H:%M"),
                            }
                        )
                    cursor += step
        cur += timedelta(days=1)
    slots.sort(key=lambda s: s["slot_start"])
    return slots


async def _validate_slot_for_doctor(
    db: AsyncSession, clinic_id: str, doctor_id: str, slot_start: datetime
) -> tuple[datetime, datetime, str | None]:
    utc_start = _as_utc(slot_start)
    ist_start = utc_start.astimezone(IST)
    local_date = ist_start.date()
    off = (
        await db.execute(
            select(ScheduleException).where(
                ScheduleException.clinic_id == clinic_id,
                ScheduleException.exception_date == local_date,
                ScheduleException.is_off.is_(True),
                or_(ScheduleException.doctor_id == doctor_id, ScheduleException.doctor_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if off is not None:
        raise ConflictError("Doctor is unavailable on this date")

    schedules = list(
        (
            await db.execute(
                select(DoctorSchedule).where(
                    DoctorSchedule.clinic_id == clinic_id,
                    DoctorSchedule.doctor_id == doctor_id,
                    DoctorSchedule.weekday == local_date.weekday(),
                )
            )
        ).scalars()
    )
    for sched in schedules:
        sh, sm = map(int, sched.start_time.split(":"))
        eh, em = map(int, sched.end_time.split(":"))
        start_ist = datetime.combine(local_date, time(sh, sm), tzinfo=IST)
        end_ist = datetime.combine(local_date, time(eh, em), tzinfo=IST)
        step = timedelta(minutes=sched.slot_minutes)
        if ist_start >= start_ist and ist_start + step <= end_ist:
            diff_min = int((ist_start - start_ist).total_seconds() // 60)
            if diff_min % sched.slot_minutes == 0:
                return utc_start, utc_start + step, sched.branch_id
    raise ConflictError("Selected time is outside doctor's schedule")


async def book_appointment(
    db: AsyncSession,
    *,
    clinic_id: str,
    actor_user_id: str | None,
    doctor_id: str,
    patient_id: str,
    slot_start: datetime,
    source: str = "staff",
    lead_id: str | None = None,
    branch_id: str | None = None,
    service_id: str | None = None,
) -> Appointment:
    doctor = (
        await db.execute(
            select(Doctor).where(Doctor.id == doctor_id, Doctor.clinic_id == clinic_id).with_for_update()
        )
    ).scalar_one_or_none()
    if doctor is None:
        raise NotFoundError("Doctor not found")
    patient = (
        await db.execute(
            select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise NotFoundError("Patient not found")

    utc_start, utc_end, sched_branch_id = await _validate_slot_for_doctor(
        db, clinic_id, doctor_id, slot_start
    )

    lead: Lead | None = None
    if lead_id is not None:
        lead = (
            await db.execute(
                select(Lead).where(
                    Lead.id == lead_id,
                    Lead.clinic_id == clinic_id,
                    Lead.patient_id == patient.id,
                )
            )
        ).scalar_one_or_none()
        if lead is None:
            raise NotFoundError("Lead not found for patient")
    else:
        lead = (
            await db.execute(
                select(Lead)
                .where(Lead.clinic_id == clinic_id, Lead.patient_id == patient.id)
                .order_by(Lead.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if branch_id is not None:
        from app.models.clinic_setup import Branch

        branch = (
            await db.execute(
                select(Branch).where(Branch.id == branch_id, Branch.clinic_id == clinic_id)
            )
        ).scalar_one_or_none()
        if branch is None:
            raise NotFoundError("Branch not found")
        if sched_branch_id and branch_id != sched_branch_id:
            raise ConflictError("Branch does not match doctor's schedule")

    if service_id is not None:
        from app.models.clinic_setup import Service

        svc = (
            await db.execute(
                select(Service).where(
                    Service.id == service_id,
                    Service.clinic_id == clinic_id,
                    Service.active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if svc is None:
            raise NotFoundError("Service not found")

    appt = Appointment(
        clinic_id=clinic_id,
        doctor_id=doctor.id,
        branch_id=branch_id or sched_branch_id,
        patient_id=patient.id,
        lead_id=lead.id if lead else None,
        service_id=service_id,
        slot_start=utc_start,
        slot_end=utc_end,
        status="booked",
        source=source,
    )
    try:
        db.add(appt)
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Slot is already booked") from exc

    if lead is not None and source != "walk_in":
        await _set_lead_stage(
            db,
            clinic_id=clinic_id,
            lead=lead,
            new_stage="Appointment booked",
            actor_user_id=actor_user_id,
            detail="Appointment booked",
        )
    from app.services.whatsapp import enqueue_template
    await enqueue_template(
        db, clinic_id=clinic_id, patient_id=patient.id,
        lead_id=lead.id if lead else None, message_type="appointment_confirmation",
        idempotency_key=f"appointment:{appt.id}:confirmation", appointment_id=appt.id,
    )
    from app.services.platform_api import enqueue_outbound_event

    await enqueue_outbound_event(
        db,
        clinic_id=clinic_id,
        event_type="appointment.booked",
        payload={
            "appointment_id": appt.id,
            "doctor_id": appt.doctor_id,
            "patient_id": appt.patient_id,
            "slot_start": appt.slot_start.isoformat(),
            "source": appt.source,
        },
    )
    return appt


async def reschedule_appointment(
    db: AsyncSession,
    *,
    clinic_id: str,
    appointment_id: str,
    new_slot_start: datetime,
) -> Appointment:
    appt = (
        await db.execute(
            select(Appointment)
            .where(Appointment.id == appointment_id, Appointment.clinic_id == clinic_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status in ("cancelled", "visited", "no_show"):
        raise ConflictError("Cannot reschedule a closed appointment")

    utc_start, utc_end, sched_branch_id = await _validate_slot_for_doctor(
        db, clinic_id, appt.doctor_id, new_slot_start
    )
    appt.slot_start = utc_start
    appt.slot_end = utc_end
    appt.branch_id = sched_branch_id or appt.branch_id
    appt.status = "rescheduled"
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("Target slot is already booked") from exc
    return appt


async def cancel_appointment(
    db: AsyncSession, *, clinic_id: str, appointment_id: str
) -> Appointment:
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appointment_id, Appointment.clinic_id == clinic_id
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status not in ACTIVE_APPOINTMENT_STATUSES:
        raise ConflictError("Cannot cancel a closed appointment")
    appt.status = "cancelled"
    return appt


async def mark_visited(
    db: AsyncSession, *, clinic_id: str, actor_user_id: str | None, appointment_id: str
) -> Appointment:
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appointment_id, Appointment.clinic_id == clinic_id
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status not in ACTIVE_APPOINTMENT_STATUSES:
        raise ConflictError("Cannot mark a closed appointment as visited")
    appt.status = "visited"
    appt.visited_at = datetime.now(UTC)
    if appt.lead_id:
        lead = (
            await db.execute(
                select(Lead).where(Lead.id == appt.lead_id, Lead.clinic_id == clinic_id)
            )
        ).scalar_one_or_none()
        if lead is not None:
            await _set_lead_stage(
                db,
                clinic_id=clinic_id,
                lead=lead,
                new_stage="Visited",
                actor_user_id=actor_user_id,
                detail="Patient visited clinic",
            )
    return appt


async def mark_no_show(
    db: AsyncSession, *, clinic_id: str, appointment_id: str
) -> Appointment:
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appointment_id, Appointment.clinic_id == clinic_id
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise NotFoundError("Appointment not found")
    if appt.status not in ACTIVE_APPOINTMENT_STATUSES:
        raise ConflictError("Cannot mark a closed appointment as no-show")
    appt.status = "no_show"
    return appt


async def register_walk_in(
    db: AsyncSession,
    *,
    clinic_id: str,
    actor_user_id: str | None,
    name: str,
    phone: str,
    doctor_id: str,
    slot_start: datetime,
    specialty: str | None = None,
) -> tuple[Appointment, Lead, bool]:
    e164 = normalize_indian_phone(phone)
    p_hash = phone_lookup_hash(clinic_id, e164)
    patient = (
        await db.execute(
            select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone_hash == p_hash)
        )
    ).scalar_one_or_none()
    matched_existing = False
    if patient is not None:
        lead = (
            await db.execute(
                select(Lead)
                .where(Lead.clinic_id == clinic_id, Lead.patient_id == patient.id)
                .order_by(Lead.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if lead is not None:
            matched_existing = True
        else:
            _, lead, _ = await upsert_patient_and_lead(
                db,
                clinic_id=clinic_id,
                actor_user_id=actor_user_id,
                name=name,
                phone=e164,
                specialty=specialty,
                source="walk_in",
                consent_source="walk_in",
            )
    else:
        patient, lead, _ = await upsert_patient_and_lead(
            db,
            clinic_id=clinic_id,
            actor_user_id=actor_user_id,
            name=name,
            phone=e164,
            specialty=specialty,
            source="walk_in",
            consent_source="walk_in",
        )

    appt = await book_appointment(
        db,
        clinic_id=clinic_id,
        actor_user_id=actor_user_id,
        doctor_id=doctor_id,
        patient_id=patient.id,
        slot_start=slot_start,
        source="walk_in",
        lead_id=lead.id,
    )
    appt.status = "visited"
    appt.visited_at = datetime.now(UTC)
    await _set_lead_stage(
        db,
        clinic_id=clinic_id,
        lead=lead,
        new_stage="Visited",
        actor_user_id=actor_user_id,
        detail="Walk-in visit registered",
    )
    return appt, lead, matched_existing


def serialize_appointment(appt: Appointment, patient: Patient | None = None, doctor: Doctor | None = None) -> dict:
    return {
        "id": appt.id,
        "doctor_id": appt.doctor_id,
        "doctor_name": doctor.name if doctor else None,
        "branch_id": appt.branch_id,
        "patient_id": appt.patient_id,
        "patient_name": decrypt_text(patient.name_enc) if patient else None,
        "patient_phone": decrypt_text(patient.phone_enc) if patient else None,
        "lead_id": appt.lead_id,
        "slot_start": _as_utc(appt.slot_start).isoformat(),
        "slot_end": _as_utc(appt.slot_end).isoformat(),
        "status": appt.status,
        "source": appt.source,
        "created_at": appt.created_at.isoformat(),
    }

