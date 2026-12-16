from datetime import datetime

from app.core.crypto import decrypt_text, encrypt_text, normalize_indian_phone, phone_lookup_hash
from app.models.crm import Lead, LeadEvent, Note, Patient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def upsert_patient_and_lead(
    db: AsyncSession,
    *,
    clinic_id: str,
    actor_user_id: str | None,
    name: str,
    phone: str,
    source: str,
    consent_source: str,
    consent_proof: str | None = None,
    consent_at: datetime | None = None,
    city: str | None = None,
    age: int | None = None,
    specialty: str | None = None,
    campaign: str | None = None,
    ad_id: str | None = None,
    score: str = "warm",
    for_whom: str | None = None,
    relation: str | None = None,
    patient_age: int | None = None,
    notes: str | None = None,
    custom_fields: dict | None = None,
    queued_for_call: bool = False,
) -> tuple[Patient, Lead, bool]:
    e164 = normalize_indian_phone(phone)
    p_hash = phone_lookup_hash(clinic_id, e164)
    patient = (
        await db.execute(
            select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone_hash == p_hash)
        )
    ).scalar_one_or_none()
    deduped = patient is not None
    clean_name = name.strip()
    if len(clean_name) < 2:
        raise ValueError("Patient name must be at least 2 characters")
    if patient is None:
        patient = Patient(
            clinic_id=clinic_id,
            name_enc=encrypt_text(clean_name),
            phone_enc=encrypt_text(e164),
            phone_hash=p_hash,
            city=city.strip() if city else None,
            age=age,
        )
        db.add(patient)
        await db.flush()
    else:
        if city and not patient.city:
            patient.city = city.strip()
        if age is not None and patient.age is None:
            patient.age = age

    lead = Lead(
        clinic_id=clinic_id,
        patient_id=patient.id,
        source=source,
        campaign=campaign.strip() if campaign else None,
        ad_id=ad_id.strip() if ad_id else None,
        specialty=specialty.strip() if specialty else None,
        stage="New",
        score=score,
        consent_source=consent_source,
        consent_proof=consent_proof.strip()[:250] if consent_proof and consent_proof.strip() else None,
        for_whom=for_whom,
        relation=relation.strip() if relation else None,
        patient_age=patient_age,
        custom_fields=custom_fields or {},
        queued_for_call=queued_for_call,
    )
    if consent_at is not None:
        lead.consent_at = consent_at
    db.add(lead)
    await db.flush()

    db.add(
        LeadEvent(
            clinic_id=clinic_id,
            lead_id=lead.id,
            actor_user_id=actor_user_id,
            event_type="created",
            detail=f"Source: {source}, consent: {consent_source}",
        )
    )
    if queued_for_call:
        db.add(
            LeadEvent(
                clinic_id=clinic_id,
                lead_id=lead.id,
                actor_user_id=actor_user_id,
                event_type="import_queued",
                detail="Marked for calling queue",
            )
        )
    if notes and notes.strip():
        db.add(
            Note(
                clinic_id=clinic_id,
                patient_id=patient.id,
                lead_id=lead.id,
                author_user_id=actor_user_id,
                content_enc=encrypt_text(notes.strip()),
            )
        )
        db.add(
            LeadEvent(
                clinic_id=clinic_id,
                lead_id=lead.id,
                actor_user_id=actor_user_id,
                event_type="note_added",
                detail="Initial note recorded",
            )
        )
    return patient, lead, deduped


def serialize_patient(patient: Patient) -> dict:
    return {
        "id": patient.id,
        "name": decrypt_text(patient.name_enc),
        "phone": decrypt_text(patient.phone_enc),
        "city": patient.city,
        "age": patient.age,
        "opted_out": patient.opted_out,
        "dnd": patient.dnd,
        "created_at": patient.created_at.isoformat(),
    }


def serialize_lead(lead: Lead, patient: Patient) -> dict:
    return {
        "id": lead.id,
        "patient_id": patient.id,
        "patient_name": decrypt_text(patient.name_enc),
        "patient_phone": decrypt_text(patient.phone_enc),
        "city": patient.city,
        "source": lead.source,
        "campaign": lead.campaign,
        "ad_id": lead.ad_id,
        "specialty": lead.specialty,
        "stage": lead.stage,
        "lost_reason": lead.lost_reason,
        "score": lead.score,
        "consent_source": lead.consent_source,
        "consent_proof": lead.consent_proof,
        "consent_at": lead.consent_at.isoformat(),
        "for_whom": lead.for_whom,
        "relation": lead.relation,
        "patient_age": lead.patient_age,
        "custom_fields": lead.custom_fields,
        "queued_for_call": lead.queued_for_call,
        "created_at": lead.created_at.isoformat(),
    }
