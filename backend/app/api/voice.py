from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompt_builder import build as build_ai_prompt
from app.ai.tools.healthcare_tools import TOOL_DEFINITIONS, HealthcareToolExecutor
from app.core.auth import require_csrf
from app.core.crypto import normalize_indian_phone
from app.core.database import SessionFactory, get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.crm import Lead, LeadEvent, Patient
from app.models.voice_calls import Call
from app.services.voice_calls import (
    AdmissionError,
    VoicePipelineSession,
    admit_inbound_call,
    admit_outbound_call,
    apply_webhook_status,
    hook_signature,
    load_call_transcript,
    verify_hook_signature,
)
from app.voice.media_bridge import CallMediaBridge

router = APIRouter(tags=["voice"])
Db = Annotated[AsyncSession, Depends(get_session)]
CALL_INITIATORS = ("clinic_admin", "receptionist")


class TestCallBody(BaseModel):
    phone: str = Field(min_length=10, max_length=24)


class WebhookBody(BaseModel):
    call_id: str = Field(min_length=36, max_length=36)
    status: str = Field(min_length=2, max_length=32)
    duration_sec: int = Field(default=0, ge=0)
    call_sid: str | None = Field(default=None, max_length=128)


def _call_json(call: Call, include_details: bool = False) -> dict:
    payload = {
        "id": call.id,
        "lead_id": call.lead_id,
        "patient_id": call.patient_id,
        "phone_number_id": call.phone_number_id,
        "direction": call.direction,
        "call_type": call.call_type,
        "status": call.status,
        "duration_sec": call.duration_sec,
        "recording_key": call.recording_key,
        "outcome": call.outcome,
        "emergency_flagged": call.emergency_flagged,
        "created_at": call.created_at.isoformat(),
        "ended_at": call.ended_at.isoformat() if call.ended_at else None,
    }
    if include_details:
        payload["transcript"] = load_call_transcript(call)
        payload["tool_logs"] = call.tool_logs
    return payload


@router.post("/calls/test", status_code=201, dependencies=[Depends(require_csrf)])
async def start_test_call(body: TestCallBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    try:
        normalize_indian_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    try:
        call = await admit_outbound_call(db, clinic_id=clinic.id, call_type="new_lead")
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await db.commit()
    sig = hook_signature(call.id)
    return {
        "call_id": call.id,
        "status": call.status,
        "recording_key": call.recording_key,
        "webhook_path": f"/api/voicelink/webhook?hook_key={sig}",
        "stream_path": f"/api/voicelink/stream?call_id={call.id}&hook_key={sig}",
    }


@router.post("/clinic/leads/{lead_id}/call", status_code=201, dependencies=[Depends(require_csrf)])
async def call_lead(lead_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *CALL_INITIATORS)
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Lead, Patient)
            .join(Patient, Lead.patient_id == Patient.id)
            .where(Lead.id == lead_id, Lead.clinic_id == clinic.id, Patient.clinic_id == clinic.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    lead, patient = row
    if patient.opted_out or patient.dnd:
        raise HTTPException(status.HTTP_409_CONFLICT, "Patient has opted out or is on DND")
    try:
        call = await admit_outbound_call(
            db, clinic_id=clinic.id, lead_id=lead.id, patient_id=patient.id, call_type="new_lead"
        )
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    prompt = await build_ai_prompt(db, clinic_id=clinic.id, call_type="new_lead", lead_id=lead.id)
    executor = HealthcareToolExecutor(
        db, clinic_id=clinic.id, call_id=call.id, lead_id=lead.id, patient_id=patient.id
    )
    VoicePipelineSession(
        system_prompt=prompt, tool_definitions=TOOL_DEFINITIONS, tool_executor=executor.execute
    )
    db.add(
        LeadEvent(
            clinic_id=clinic.id,
            lead_id=lead.id,
            actor_user_id=identity.user.id,
            event_type="call_initiated",
            detail=f"Call {call.id}",
        )
    )
    await db.commit()
    sig = hook_signature(call.id)
    return {
        "call_id": call.id,
        "status": call.status,
        "recording_key": call.recording_key,
        "hook_key": sig,
    }


@router.get("/clinic/calls")
async def list_calls(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(Call).where(Call.clinic_id == clinic.id).order_by(Call.created_at.desc()).limit(100)
        )
    ).scalars()
    return {"items": [_call_json(c) for c in rows]}


@router.get("/clinic/calls/{call_id}")
async def get_call(call_id: str, identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    call = (
        await db.execute(select(Call).where(Call.id == call_id, Call.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    return _call_json(call, include_details=True)


@router.post("/voicelink/webhook")
async def voicelink_webhook(
    body: WebhookBody,
    db: Db,
    hook_key: Annotated[str, Query(min_length=16)],
) -> dict:
    if not verify_hook_signature(body.call_id, hook_key):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid webhook signature")
    call = await apply_webhook_status(
        db,
        call_id=body.call_id,
        status_str=body.status,
        duration_sec=body.duration_sec,
        call_sid=body.call_sid,
    )
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    await db.commit()
    return {"ok": True, "call_id": call.id, "status": call.status}


@router.websocket("/voicelink/stream")
async def voicelink_stream(
    websocket: WebSocket,
    call_id: str | None = Query(default=None),
    hook_key: str | None = Query(default=None),
    did: str | None = Query(default=None),
) -> None:
    if call_id:
        if not verify_hook_signature(call_id, hook_key):
            await websocket.close(code=4403)
            return
    elif not did or not hook_key:
        await websocket.close(code=4403)
        return

    await websocket.accept()
    active_call_id = call_id

    async def on_start(start_data: dict, call_sid: str) -> None:
        nonlocal active_call_id
        async with SessionFactory() as db:
            if active_call_id is None and did:
                try:
                    inbound = await admit_inbound_call(db, did=did, voicelink_call_sid=call_sid)
                    active_call_id = inbound.id
                except AdmissionError:
                    await websocket.close(code=4403)
                    return
            elif active_call_id:
                call = await db.get(Call, active_call_id)
                if call is not None:
                    call.status = "in_progress"
                    call.voicelink_call_sid = call_sid or call.voicelink_call_sid
                    call.voicelink_stream_sid = start_data.get("stream_sid") or start_data.get("streamSid")
            await db.commit()

    bridge = CallMediaBridge(websocket, on_start=on_start, dialect="voicelink")
    try:
        await bridge.reader()
    except WebSocketDisconnect:
        pass
    finally:
        if active_call_id:
            async with SessionFactory() as db:
                call = await db.get(Call, active_call_id)
                if call is not None and call.status in ("queued", "ringing", "in_progress"):
                    call.status = "completed"
                    call.ended_at = datetime.now(UTC)
                    await db.commit()
