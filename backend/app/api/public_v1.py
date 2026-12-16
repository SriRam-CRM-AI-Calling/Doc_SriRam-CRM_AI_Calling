from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import normalize_indian_phone, phone_lookup_hash
from app.core.database import get_session
from app.models.crm import Lead, Patient
from app.models.identity import Clinic
from app.models.queue import CallJob
from app.models.voice_calls import Call
from app.services.crm import upsert_patient_and_lead
from app.services.platform_api import authenticate_api_key
from app.services.post_call import decrypt_extracted, decrypt_summary
from app.services.voice_calls import AdmissionError, admit_outbound_call

router = APIRouter(prefix="/v1", tags=["public-v1"])
Db = Annotated[AsyncSession, Depends(get_session)]
VERIFIED_CONSENT_SOURCES = ("form", "called_us", "walk_in", "staff_entered")


async def require_api_clinic(
    db: Db,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Clinic:
    raw = x_api_key
    if not raw and authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    clinic = await authenticate_api_key(db, raw or "")
    if clinic is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or disabled API key")
    await db.commit()
    return clinic


ApiClinic = Annotated[Clinic, Depends(require_api_clinic)]


class PublicLeadBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    phone: str = Field(min_length=10, max_length=24)
    specialty: str | None = Field(default=None, max_length=120)
    campaign: str | None = Field(default=None, max_length=120)
    consent_source: Literal["form", "called_us", "walk_in", "staff_entered"] = "form"
    consent_proof: str | None = Field(default=None, min_length=3, max_length=250)
    consent_at: datetime | None = None


class PublicCallBody(BaseModel):
    name: str = Field(default="Caller", min_length=2, max_length=160)
    phone: str = Field(min_length=10, max_length=24)
    call_type: Literal["new_lead", "reminder", "delay", "post_care", "review", "recall"] = "new_lead"
    specialty: str | None = Field(default=None, max_length=120)
    consent_source: Literal["form", "called_us", "walk_in", "staff_entered"] | None = None
    consent_proof: str | None = Field(default=None, min_length=3, max_length=250)
    consent_at: datetime | None = None


@router.post("/leads", status_code=201)
async def v1_create_lead(body: PublicLeadBody, clinic: ApiClinic, db: Db) -> dict:
    if body.consent_at is not None:
        ts = body.consent_at if body.consent_at.tzinfo else body.consent_at.replace(tzinfo=UTC)
        if ts > datetime.now(UTC):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "consent_at cannot be in the future")
    try:
        patient, lead, created = await upsert_patient_and_lead(
            db,
            clinic_id=clinic.id,
            actor_user_id=None,
            name=body.name.strip(),
            phone=body.phone.strip(),
            source="api",
            campaign=body.campaign,
            specialty=body.specialty,
            consent_source=body.consent_source,
            consent_proof=body.consent_proof,
            consent_at=body.consent_at,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return {
        "lead_id": lead.id,
        "patient_id": patient.id,
        "created": created,
        "stage": lead.stage,
    }


@router.post("/calls", status_code=201)
async def v1_create_call(body: PublicCallBody, clinic: ApiClinic, db: Db) -> dict:
    try:
        e164 = normalize_indian_phone(body.phone.strip())
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    now = datetime.now(UTC)
    has_explicit_consent = bool(
        body.consent_source
        and body.consent_proof
        and body.consent_proof.strip()
        and body.consent_at
    )
    if body.consent_at is not None:
        ts = body.consent_at if body.consent_at.tzinfo else body.consent_at.replace(tzinfo=UTC)
        if ts > now:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "consent_at cannot be in the future")

    patient: Patient | None = None
    lead: Lead | None = None
    if has_explicit_consent:
        try:
            patient, lead, _ = await upsert_patient_and_lead(
                db,
                clinic_id=clinic.id,
                actor_user_id=None,
                name=body.name.strip(),
                phone=e164,
                source="api",
                specialty=body.specialty,
                consent_source=body.consent_source,  # type: ignore[arg-type]
                consent_proof=body.consent_proof,
                consent_at=body.consent_at,
            )
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    else:
        p_hash = phone_lookup_hash(clinic.id, e164)
        patient = (
            await db.execute(
                select(Patient).where(Patient.clinic_id == clinic.id, Patient.phone_hash == p_hash)
            )
        ).scalar_one_or_none()
        if patient is not None:
            lead = (
                await db.execute(
                    select(Lead)
                    .where(
                        Lead.clinic_id == clinic.id,
                        Lead.patient_id == patient.id,
                        Lead.consent_source.in_(VERIFIED_CONSENT_SOURCES),
                        Lead.consent_at.is_not(None),
                        Lead.consent_proof.is_not(None),
                        Lead.consent_proof != "",
                    )
                    .order_by(Lead.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if patient is None or lead is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Explicit consent_source, consent_proof, and consent_at are required",
            )

    if patient.opted_out or patient.dnd:
        raise HTTPException(status.HTTP_409_CONFLICT, "Patient opted out or on DND")
    try:
        call = await admit_outbound_call(
            db,
            clinic_id=clinic.id,
            lead_id=lead.id,
            patient_id=patient.id,
            call_type=body.call_type,
        )
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    job = CallJob(
        clinic_id=clinic.id,
        lead_id=lead.id,
        patient_id=patient.id,
        call_id=call.id,
        job_type=body.call_type if body.call_type in ("new_lead", "callback", "reminder", "delay", "post_care", "review", "recall") else "new_lead",
        status="pending",
        run_after=now,
        idempotency_key=f"public_v1:{call.id}",
    )
    db.add(job)
    await db.commit()
    return {
        "call_id": call.id,
        "job_id": job.id,
        "lead_id": lead.id,
        "status": call.status,
        "queued": True,
        "dialed": False,
    }


@router.get("/calls/{call_id}")
async def v1_get_call(call_id: str, clinic: ApiClinic, db: Db) -> dict:
    call = (
        await db.execute(select(Call).where(Call.id == call_id, Call.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    return {
        "call_id": call.id,
        "direction": call.direction,
        "call_type": call.call_type,
        "status": call.status,
        "duration_sec": call.duration_sec,
        "outcome": call.outcome,
        "summary": decrypt_summary(call),
        "extracted": decrypt_extracted(call),
        "recording_url": call.recording_key,
    }
