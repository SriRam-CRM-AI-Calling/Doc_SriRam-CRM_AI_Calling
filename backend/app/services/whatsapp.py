"""Clinic-scoped WhatsApp outbox and dispatch."""
from datetime import UTC

from app.core.crypto import decrypt_text
from app.integrations.whatsapp import MetaCloudAdapter, WhatsAppSendError
from app.models.clinic_setup import ClinicSettings
from app.models.crm import Lead, LeadEvent, Patient
from app.models.whatsapp import WhatsAppConfig, WhatsAppMessage, WhatsAppTemplate
from app.services.appointments import IST
from app.services.templates import default_clinic_settings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

TYPES = (
    "appointment_confirmation", "clinic_location", "reminder", "delay_notice",
    "review_request", "doctor_profile",
)


async def enqueue_template(
    db: AsyncSession, *, clinic_id: str, patient_id: str, lead_id: str | None,
    message_type: str, idempotency_key: str, appointment_id: str | None = None,
) -> WhatsAppMessage | None:
    if message_type not in TYPES:
        raise ValueError("Unsupported WhatsApp message type")
    if not lead_id:
        return None
    existing = (await db.execute(select(WhatsAppMessage).where(
        WhatsAppMessage.clinic_id == clinic_id, WhatsAppMessage.idempotency_key == idempotency_key
    ))).scalar_one_or_none()
    if existing:
        return existing
    patient = (await db.execute(select(Patient).where(
        Patient.id == patient_id, Patient.clinic_id == clinic_id
    ))).scalar_one_or_none()
    if lead_id:
        lead = (await db.execute(select(Lead).where(
            Lead.id == lead_id, Lead.clinic_id == clinic_id, Lead.patient_id == patient_id
        ))).scalar_one_or_none()
        if lead is None or lead.consent_at is None:
            return None
    config = (await db.execute(select(WhatsAppConfig).where(
        WhatsAppConfig.clinic_id == clinic_id, WhatsAppConfig.active.is_(True)
    ))).scalar_one_or_none()
    template = (await db.execute(select(WhatsAppTemplate).where(
        WhatsAppTemplate.clinic_id == clinic_id, WhatsAppTemplate.message_type == message_type
    ))).scalar_one_or_none()
    settings = (await db.execute(select(ClinicSettings).where(
        ClinicSettings.clinic_id == clinic_id).order_by(ClinicSettings.version.desc()).limit(1)
    )).scalar_one_or_none()
    enabled = (settings.settings_json if settings else default_clinic_settings()).get("whatsapp_enabled", False)
    if not patient or patient.opted_out or patient.dnd or not config or not template or not enabled:
        return None
    row = WhatsAppMessage(
        clinic_id=clinic_id, patient_id=patient_id, lead_id=lead_id,
        appointment_id=appointment_id, idempotency_key=idempotency_key,
        message_type=message_type, status="queued",
    )
    db.add(row)
    await db.flush()
    if lead_id:
        db.add(LeadEvent(clinic_id=clinic_id, lead_id=lead_id, event_type="whatsapp_queued", detail=message_type))
    return row


async def dispatch_one(db: AsyncSession, message_id: str, *, clinic_id: str) -> dict:
    row = (await db.execute(select(WhatsAppMessage).where(
        WhatsAppMessage.id == message_id, WhatsAppMessage.clinic_id == clinic_id).with_for_update()
    )).scalar_one_or_none()
    if row is None or row.status != "queued":
        return {"sent": False, "reason": "not_queued"}
    row.status = "sending"
    await db.commit()  # Durable uncertain state before a network call. Never auto-resend it.
    patient = (await db.execute(select(Patient).where(
        Patient.id == row.patient_id, Patient.clinic_id == row.clinic_id
    ))).scalar_one_or_none()
    if not row.lead_id:
        row.status = "suppressed"
        await db.commit()
        return {"sent": False, "reason": "consent_missing"}
    if row.lead_id:
        lead = (await db.execute(select(Lead).where(
            Lead.id == row.lead_id, Lead.clinic_id == row.clinic_id,
            Lead.patient_id == row.patient_id
        ))).scalar_one_or_none()
        if lead is None or lead.consent_at is None:
            row.status = "suppressed"
            await db.commit()
            return {"sent": False, "reason": "consent_missing"}
    config = (await db.execute(select(WhatsAppConfig).where(
        WhatsAppConfig.clinic_id == row.clinic_id, WhatsAppConfig.active.is_(True)
    ))).scalar_one_or_none()
    template = (await db.execute(select(WhatsAppTemplate).where(
        WhatsAppTemplate.clinic_id == row.clinic_id, WhatsAppTemplate.message_type == row.message_type
    ))).scalar_one_or_none()
    settings = (await db.execute(select(ClinicSettings).where(
        ClinicSettings.clinic_id == row.clinic_id).order_by(ClinicSettings.version.desc()).limit(1)
    )).scalar_one_or_none()
    enabled = (settings.settings_json if settings else default_clinic_settings()).get("whatsapp_enabled", False)
    if not patient or patient.opted_out or patient.dnd or not config or not template or not enabled:
        row.status = "suppressed"
        await db.commit()
        return {"sent": False, "reason": "suppressed"}
    values = []
    for key in template.variables:
        if key == "map_link":
            value = (settings.settings_json if settings else {}).get("map_link", "")
        elif key == "review_link":
            value = (settings.settings_json if settings else {}).get("review_link", "")
        elif key in ("slot_start", "doctor_name") and row.appointment_id:
            from app.models.appointments import Appointment
            from app.models.clinic_setup import Doctor

            appointment = (await db.execute(select(Appointment).where(
                Appointment.id == row.appointment_id, Appointment.clinic_id == row.clinic_id
            ))).scalar_one_or_none()
            if key == "slot_start":
                value = (appointment.slot_start if appointment.slot_start.tzinfo else appointment.slot_start.replace(tzinfo=UTC)).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST") if appointment else ""
            else:
                doc = await db.get(Doctor, appointment.doctor_id) if appointment else None
                value = doc.name if doc else ""
        elif key in ("delay_minutes", "new_suggested_time") and row.appointment_id:
            from app.models.queue import CallJob

            delay_job = (await db.execute(select(CallJob).where(
                CallJob.clinic_id == row.clinic_id,
                CallJob.appointment_id == row.appointment_id,
                CallJob.job_type == "delay",
            ).order_by(CallJob.created_at.desc()).limit(1))).scalar_one_or_none()
            payload = (delay_job.payload_json or {}) if delay_job else {}
            value = str(payload.get(key) or "")
        else:
            value = ""
        if not value:
            row.status = "failed"
            row.error_code = "missing_template_variable"
            await db.commit()
            return {"sent": False, "reason": row.error_code}
        values.append(str(value))
    try:
        adapter = MetaCloudAdapter(phone_number_id=config.phone_number_id, token=decrypt_text(config.token_enc))
        receipt = await adapter.send_template(decrypt_text(patient.phone_enc), template.meta_name, template.language, values)
    except (WhatsAppSendError, ValueError):
        row.status = "uncertain"
        row.error_code = "send_unconfirmed"
        await db.commit()
        return {"sent": False, "reason": "send_unconfirmed"}
    row.meta_message_id = receipt
    row.status = "sent"
    if row.lead_id:
        db.add(LeadEvent(clinic_id=row.clinic_id, lead_id=row.lead_id, event_type="whatsapp_sent", detail=row.message_type))
    await db.commit()
    return {"sent": True, "message_id": row.id, "status": row.status}


async def process_whatsapp_queue(db: AsyncSession) -> int:
    ids = (await db.execute(select(WhatsAppMessage.id, WhatsAppMessage.clinic_id).where(
        WhatsAppMessage.status == "queued"
    ).order_by(WhatsAppMessage.created_at).limit(5))).all()
    for message_id, clinic_id in ids:
        await dispatch_one(db, message_id, clinic_id=clinic_id)
    return len(ids)






