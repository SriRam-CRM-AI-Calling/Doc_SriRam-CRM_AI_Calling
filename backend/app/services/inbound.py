from datetime import UTC, datetime, timedelta

from app.ai.prompt_builder import build as build_ai_prompt
from app.core.crypto import normalize_indian_phone, phone_lookup_hash
from app.models.appointments import ACTIVE_APPOINTMENT_STATUSES, Appointment
from app.models.clinic_setup import ClinicSettings
from app.models.crm import Lead, LeadEvent, Patient
from app.models.identity import Clinic
from app.models.queue import CallJob
from app.models.voice_calls import Callback, PhoneNumber
from app.services.crm import upsert_patient_and_lead
from app.services.queue_compliance import (
    has_verified_lead_consent,
    is_inside_calling_window,
)
from app.services.templates import default_clinic_settings
from app.services.voice_calls import AdmissionError, admit_inbound_call
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def should_ai_answer_inbound(
    cfg: dict, *, now_utc: datetime | None = None, staff_busy: bool = False
) -> tuple[bool, str]:
    mode = cfg.get("inbound_mode", "always_ai")
    if mode == "after_hours_only":
        inside = is_inside_calling_window(cfg, now_utc)
        return (not inside, "after_hours_only" if not inside else "within_clinic_hours_staff")
    if mode == "when_staff_busy":
        return (staff_busy, "staff_busy" if staff_busy else "staff_available")
    return (True, "always_ai")


async def _identify_or_create_caller(
    db: AsyncSession,
    *,
    clinic_id: str,
    caller_phone: str,
    now_utc: datetime,
    call_proof: str = "inbound_call",
) -> tuple[Patient, Lead, list[Appointment], bool]:
    e164 = normalize_indian_phone(caller_phone)
    p_hash = phone_lookup_hash(clinic_id, e164)
    patient = (
        await db.execute(
            select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone_hash == p_hash)
        )
    ).scalar_one_or_none()
    is_new_caller = patient is None
    if patient is None:
        patient, lead, _ = await upsert_patient_and_lead(
            db,
            clinic_id=clinic_id,
            actor_user_id=None,
            name="Inbound Caller",
            phone=e164,
            source="inbound_call",
            consent_source="called_us",
            consent_proof=call_proof,
            consent_at=now_utc,
        )
        return patient, lead, [], True

    lead = (
        await db.execute(
            select(Lead)
            .where(Lead.clinic_id == clinic_id, Lead.patient_id == patient.id)
            .order_by(Lead.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if lead is None:
        _, lead, _ = await upsert_patient_and_lead(
            db,
            clinic_id=clinic_id,
            actor_user_id=None,
            name="Inbound Caller",
            phone=e164,
            source="inbound_call",
            consent_source="called_us",
            consent_proof=call_proof,
            consent_at=now_utc,
        )
    elif not has_verified_lead_consent(lead):
        lead.consent_source = "called_us"
        lead.consent_proof = call_proof[:250]
        lead.consent_at = now_utc
    upcoming = list(
        (
            await db.execute(
                select(Appointment)
                .where(
                    Appointment.clinic_id == clinic_id,
                    Appointment.patient_id == patient.id,
                    Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                    Appointment.slot_start >= now_utc,
                )
                .order_by(Appointment.slot_start)
                .limit(3)
            )
        ).scalars()
    )
    return patient, lead, upcoming, is_new_caller


async def schedule_missed_inbound_callback(
    db: AsyncSession,
    *,
    clinic_id: str,
    lead_id: str,
    patient_id: str,
    call_id: str | None = None,
    reason: str = "Missed or dropped inbound call",
    now_utc: datetime | None = None,
) -> tuple[CallJob, Callback]:
    now = now_utc or datetime.now(UTC)
    due_at = now + timedelta(minutes=5)
    idem = f"missed_inbound:{call_id}" if call_id else None
    if call_id:
        existing_cb = (
            await db.execute(
                select(Callback).where(Callback.clinic_id == clinic_id, Callback.call_id == call_id)
            )
        ).scalar_one_or_none()
        existing_job = (
            await db.execute(
                select(CallJob).where(
                    CallJob.clinic_id == clinic_id, CallJob.idempotency_key == idem
                )
            )
        ).scalar_one_or_none()
        if existing_cb is not None and existing_job is not None:
            return existing_job, existing_cb
    lead = (
        await db.execute(
            select(Lead).where(
                Lead.id == lead_id, Lead.clinic_id == clinic_id, Lead.patient_id == patient_id
            )
        )
    ).scalar_one_or_none()
    if not has_verified_lead_consent(lead):
        raise ValueError("Lead lacks verified calling consent proof")
    job = CallJob(
        clinic_id=clinic_id,
        lead_id=lead_id,
        patient_id=patient_id,
        job_type="callback",
        status="pending",
        run_after=due_at,
        call_id=call_id,
        idempotency_key=idem,
    )
    cb = Callback(
        clinic_id=clinic_id,
        call_id=call_id,
        lead_id=lead_id,
        patient_id=patient_id,
        due_at=due_at,
        reason=reason[:250],
        status="pending",
    )
    db.add_all([job, cb])
    db.add(
        LeadEvent(
            clinic_id=clinic_id,
            lead_id=lead_id,
            event_type="callback_scheduled",
            detail="Missed inbound call — 5 min callback scheduled",
        )
    )
    await db.flush()
    return job, cb


async def handle_inbound_call(
    db: AsyncSession,
    *,
    did: str,
    caller_phone: str,
    voicelink_call_sid: str | None = None,
    staff_busy: bool = False,
    missed: bool = False,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or datetime.now(UTC)
    clean_did = "".join(ch for ch in did if ch.isdigit())
    number = (
        await db.execute(
            select(PhoneNumber).where(
                PhoneNumber.did.in_([did, clean_did, f"+{clean_did}"]),
                PhoneNumber.active.is_(True),
                PhoneNumber.inbound_enabled.is_(True),
                PhoneNumber.clinic_id.is_not(None),
            )
        )
    ).scalar_one_or_none()
    if number is None or number.clinic_id is None:
        raise AdmissionError("DID not assigned for inbound calls")

    clinic = await db.get(Clinic, number.clinic_id)
    if clinic is None or not clinic.enabled:
        raise AdmissionError("Clinic is not active")

    cfg_row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic.id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    cfg = cfg_row.settings_json if cfg_row else default_clinic_settings()

    patient, lead, upcoming, is_new_caller = await _identify_or_create_caller(
        db,
        clinic_id=clinic.id,
        caller_phone=caller_phone,
        now_utc=now,
        call_proof=f"inbound_call:{voicelink_call_sid or clean_did or did}",
    )

    if missed:
        job, cb = await schedule_missed_inbound_callback(
            db,
            clinic_id=clinic.id,
            lead_id=lead.id,
            patient_id=patient.id,
            now_utc=now,
        )
        return {
            "handled_by": "missed_callback",
            "clinic_id": clinic.id,
            "patient_id": patient.id,
            "lead_id": lead.id,
            "is_new_caller": is_new_caller,
            "callback_job_id": job.id,
            "callback_id": cb.id,
            "run_after": job.run_after.isoformat(),
        }

    use_ai, mode_reason = should_ai_answer_inbound(cfg, now_utc=now, staff_busy=staff_busy)
    if not use_ai:
        return {
            "handled_by": "staff_transfer",
            "reason": mode_reason,
            "transfer_number": cfg.get("transfer_number") or "",
            "clinic_id": clinic.id,
            "patient_id": patient.id,
            "lead_id": lead.id,
            "is_new_caller": is_new_caller,
        }

    call = await admit_inbound_call(db, did=did, voicelink_call_sid=voicelink_call_sid)
    call.patient_id = patient.id
    call.lead_id = lead.id
    prompt = await build_ai_prompt(db, clinic_id=clinic.id, call_type="inbound", lead_id=lead.id)
    if upcoming:
        appt_lines = "\n".join(
            f"- appointment_id={a.id} slot_start={a.slot_start.isoformat()} status={a.status}"
            for a in upcoming
        )
        prompt = f"{prompt}\n\n# Upcoming Appointments\n{appt_lines}"

    return {
        "handled_by": "ai_receptionist",
        "reason": mode_reason,
        "call_id": call.id,
        "clinic_id": clinic.id,
        "patient_id": patient.id,
        "lead_id": lead.id,
        "is_new_caller": is_new_caller,
        "upcoming_appointment_ids": [a.id for a in upcoming],
        "prompt": prompt,
    }
