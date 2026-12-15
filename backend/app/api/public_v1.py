from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.models.identity import Clinic
from app.models.voice_calls import Call
from app.services.crm import upsert_patient_and_lead
from app.services.platform_api import authenticate_api_key
from app.services.post_call import decrypt_extracted, decrypt_summary
from app.services.voice_calls import AdmissionError, admit_outbound_call

router = APIRouter(prefix="/v1", tags=["public-v1"])
Db = Annotated[AsyncSession, Depends(get_session)]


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


class PublicCallBody(BaseModel):
    name: str = Field(default="Caller", min_length=1, max_length=160)
    phone: str = Field(min_length=10, max_length=24)
    call_type: str = Field(default="new_lead", max_length=32)
    specialty: str | None = Field(default=None, max_length=120)


@router.post("/leads", status_code=201)
async def v1_create_lead(body: PublicLeadBody, clinic: ApiClinic, db: Db) -> dict:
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
        patient, lead, _ = await upsert_patient_and_lead(
            db,
            clinic_id=clinic.id,
            actor_user_id=None,
            name=body.name.strip(),
            phone=body.phone.strip(),
            source="api",
            specialty=body.specialty,
            consent_source="form",
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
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
    await db.commit()
    return {"call_id": call.id, "lead_id": lead.id, "status": call.status}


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
