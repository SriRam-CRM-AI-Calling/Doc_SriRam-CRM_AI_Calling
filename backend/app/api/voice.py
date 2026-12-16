from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.live_session import GeminiLiveSession
from app.ai.prompt_builder import build as build_ai_prompt
from app.ai.tools.healthcare_tools import TOOL_DEFINITIONS, HealthcareToolExecutor
from app.core.auth import require_csrf
from app.core.crypto import encrypt_text, normalize_indian_phone, phone_lookup_hash
from app.core.database import SessionFactory, get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.appointments import Appointment
from app.models.crm import Lead, LeadEvent, Patient
from app.models.queue import CallJob, DndNumber
from app.models.voice_calls import Call, Callback
from app.services.appointments import IST
from app.services.inbound import handle_inbound_call, schedule_missed_inbound_callback
from app.services.post_call import (
    decrypt_extracted,
    decrypt_summary,
    load_call_tool_logs,
    process_call_end,
)
from app.services.queue_compliance import has_verified_lead_consent, is_dnd
from app.services.voice_calls import (
    AdmissionError,
    VoicePipelineSession,
    admit_inbound_call,
    admit_outbound_call,
    apply_webhook_status,
    load_call_transcript,
    save_call_transcript,
    verify_hook_signature,
    verify_inbound_hook_signature,
    verify_stream_token,
    verify_voicelink_raw_signature_db,
)
from app.voice.media_bridge import CallMediaBridge

router = APIRouter(tags=["voice"])
Db = Annotated[AsyncSession, Depends(get_session)]
CALL_INITIATORS = ("clinic_admin", "receptionist")


class TestCallBody(BaseModel):
    phone: str = Field(min_length=10, max_length=24)
    confirmed_own_or_test_number: bool = False
    confirmation_note: str | None = Field(default=None, max_length=200)


class WebhookBody(BaseModel):
    call_id: str = Field(min_length=36, max_length=36)
    status: str = Field(min_length=2, max_length=32)
    duration_sec: int = Field(default=0, ge=0)
    call_sid: str | None = Field(default=None, max_length=128)


class InboundCallBody(BaseModel):
    did: str = Field(min_length=8, max_length=32)
    caller_phone: str = Field(min_length=10, max_length=24)
    call_sid: str | None = Field(default=None, max_length=128)
    staff_busy: bool = False
    missed: bool = False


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
        payload["tool_logs"] = load_call_tool_logs(call)
        payload["summary"] = decrypt_summary(call)
        payload["extracted"] = decrypt_extracted(call)
        payload["score_reason"] = call.score_reason
        payload["post_processed_at"] = (
            call.post_processed_at.isoformat() if call.post_processed_at else None
        )
    return payload


@router.post("/calls/test", status_code=201, dependencies=[Depends(require_csrf)])
async def start_test_call(body: TestCallBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    if not body.confirmed_own_or_test_number:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Explicit confirmation that this is your own/test number is required",
        )
    try:
        e164 = normalize_indian_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    p_hash = phone_lookup_hash(clinic.id, e164)
    dnd_hit = (
        await db.execute(
            select(DndNumber.id).where(
                DndNumber.clinic_id == clinic.id, DndNumber.phone_hash == p_hash
            )
        )
    ).scalar_one_or_none()
    if dnd_hit is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Target number is on clinic DND list")
    patient_hit = (
        await db.execute(
            select(Patient).where(Patient.clinic_id == clinic.id, Patient.phone_hash == p_hash)
        )
    ).scalar_one_or_none()
    if patient_hit is not None and (patient_hit.opted_out or patient_hit.dnd):
        raise HTTPException(status.HTTP_409_CONFLICT, "Patient has opted out or is on DND")

    try:
        call = await admit_outbound_call(
            db,
            clinic_id=clinic.id,
            lead_id=None,
            patient_id=None,
            call_type="new_lead",
        )
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    now = datetime.now(UTC)
    job = CallJob(
        clinic_id=clinic.id,
        lead_id=None,
        patient_id=None,
        call_id=call.id,
        job_type="test_call",
        status="pending",
        run_after=now,
        idempotency_key=f"test_call:{call.id}",
        payload_json={
            "phone_enc": encrypt_text(e164),
            "phone_hash": p_hash,
            "test_call_confirmed": True,
            "confirmed_by_user_id": identity.user.id,
            "confirmed_at": now.isoformat(),
            "confirmation_note": (body.confirmation_note or "Admin-confirmed test number").strip(),
        },
    )
    db.add(job)
    await db.commit()
    return {
        "call_id": call.id,
        "job_id": job.id,
        "status": call.status,
        "queued": True,
        "dialed": False,
        "recording_key": call.recording_key,
        "webhook_path": "/api/voicelink/webhook",
        "stream_path": f"/api/voicelink/stream?call_id={call.id}",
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
    if await is_dnd(db, clinic_id=clinic.id, patient=patient):
        raise HTTPException(status.HTTP_409_CONFLICT, "Patient has opted out or is on DND")
    if not has_verified_lead_consent(lead):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Lead lacks verified calling consent proof and timestamp",
        )
    try:
        call = await admit_outbound_call(
            db, clinic_id=clinic.id, lead_id=lead.id, patient_id=patient.id, call_type="new_lead"
        )
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    job = CallJob(
        clinic_id=clinic.id,
        lead_id=lead.id,
        patient_id=patient.id,
        call_id=call.id,
        job_type="new_lead",
        status="pending",
        run_after=datetime.now(UTC),
        idempotency_key=f"lead_call:{call.id}",
    )
    db.add(job)
    db.add(
        LeadEvent(
            clinic_id=clinic.id,
            lead_id=lead.id,
            actor_user_id=identity.user.id,
            event_type="call_initiated",
            detail=f"Call {call.id} (Job {job.id})",
        )
    )
    await db.commit()
    return {
        "call_id": call.id,
        "job_id": job.id,
        "status": call.status,
        "queued": True,
        "dialed": False,
        "recording_key": call.recording_key,
    }


@router.get("/clinic/calls")
async def list_calls(
    identity: CurrentIdentity,
    db: Db,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    outcome: Annotated[str | None, Query()] = None,
    score: Annotated[str | None, Query()] = None,
    campaign: Annotated[str | None, Query()] = None,
) -> dict:
    clinic = require_clinic(identity)
    stmt = select(Call).outerjoin(Lead, Call.lead_id == Lead.id).where(Call.clinic_id == clinic.id)
    if date_from:
        stmt = stmt.where(Call.created_at >= datetime.combine(date_from, time.min, tzinfo=IST))
    if date_to:
        stmt = stmt.where(
            Call.created_at <= datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=IST)
        )
    if outcome:
        stmt = stmt.where(Call.outcome == outcome)
    if score:
        stmt = stmt.where(Lead.score == score)
    if campaign:
        stmt = stmt.where(Lead.campaign == campaign)
    rows = (await db.execute(stmt.order_by(Call.created_at.desc()).limit(100))).scalars()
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


@router.post("/clinic/calls/{call_id}/analyze", dependencies=[Depends(require_csrf)])
async def analyze_call_endpoint(call_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *CALL_INITIATORS)
    clinic = require_clinic(identity)
    call = (
        await db.execute(select(Call).where(Call.id == call_id, Call.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    await process_call_end(db, call_id=call.id)
    await db.commit()
    await db.refresh(call)
    return _call_json(call, include_details=True)


@router.get("/clinic/dashboard")
async def clinic_dashboard(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    today_start = datetime.combine(datetime.now(IST).date(), time.min, tzinfo=IST).astimezone(UTC)
    calls_today = await db.scalar(
        select(func.count())
        .select_from(Call)
        .where(Call.clinic_id == clinic.id, Call.created_at >= today_start)
    )
    connected_today = await db.scalar(
        select(func.count())
        .select_from(Call)
        .where(
            Call.clinic_id == clinic.id,
            Call.created_at >= today_start,
            Call.status.in_(("in_progress", "completed")),
            Call.outcome != "no_answer",
        )
    )
    booked_by_ai = await db.scalar(
        select(func.count())
        .select_from(Appointment)
        .where(Appointment.clinic_id == clinic.id, Appointment.source == "ai_call")
    )
    hot_leads = await db.scalar(
        select(func.count())
        .select_from(Lead)
        .where(Lead.clinic_id == clinic.id, Lead.score == "hot")
    )
    total_today = int(calls_today or 0)
    connected_pct = round((int(connected_today or 0) / total_today) * 100) if total_today else 0
    return {
        "calls_today": total_today,
        "connected_pct": connected_pct,
        "appointments_booked_by_ai": int(booked_by_ai or 0),
        "hot_leads": int(hot_leads or 0),
    }


@router.get("/clinic/callbacks")
async def list_callbacks(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(Callback)
            .where(Callback.clinic_id == clinic.id)
            .order_by(Callback.due_at)
            .limit(100)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": cb.id,
                "call_id": cb.call_id,
                "lead_id": cb.lead_id,
                "patient_id": cb.patient_id,
                "due_at": cb.due_at.isoformat(),
                "reason": cb.reason,
                "status": cb.status,
            }
            for cb in rows
        ]
    }


class CallbackUpdateBody(BaseModel):
    status: Literal["pending", "completed", "cancelled"]


@router.patch("/clinic/callbacks/{callback_id}", dependencies=[Depends(require_csrf)])
async def update_callback(
    callback_id: str, body: CallbackUpdateBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *CALL_INITIATORS)
    clinic = require_clinic(identity)
    cb = (
        await db.execute(
            select(Callback).where(Callback.id == callback_id, Callback.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if cb is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Callback not found")
    cb.status = body.status
    await db.commit()
    return {"id": cb.id, "status": cb.status}


def create_live_session(
    *,
    system_prompt: str,
    tool_definitions: list[dict],
    tool_executor,
    on_agent_audio,
    on_barge_in,
    on_transcript_turn,
):
    return GeminiLiveSession(
        system_prompt=system_prompt,
        tool_definitions=tool_definitions,
        tool_executor=tool_executor,
        on_agent_audio=on_agent_audio,
        on_barge_in=on_barge_in,
        on_transcript_turn=on_transcript_turn,
    )


@asynccontextmanager
async def _open_ws_db(websocket: WebSocket):
    override = websocket.app.dependency_overrides.get(get_session)
    if override is not None:
        gen = override()
        db = await anext(gen)
        try:
            yield db
        finally:
            await gen.aclose()
    else:
        async with SessionFactory() as db:
            yield db


async def _verify_voicelink_hook(
    request: Request, db: AsyncSession, *, target_id: str, hook_key: str | None, is_inbound: bool
) -> None:
    from app.core.config import settings

    raw_sig = request.headers.get("X-VoiceLink-Signature")
    raw_ts = request.headers.get("X-VoiceLink-Timestamp")
    event_id = request.headers.get("X-VoiceLink-Event-Id")
    if raw_sig or raw_ts:
        raw_body = await request.body()
        if not await verify_voicelink_raw_signature_db(
            db,
            raw_body=raw_body,
            signature=raw_sig,
            timestamp=raw_ts,
            event_id=event_id,
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid raw webhook signature")
        return
    if settings.environment.lower() == "production":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Signed VoiceLink headers required")
    header_key = request.headers.get("X-VoiceLink-Hook-Key")
    supplied = header_key or hook_key
    ok = (
        verify_inbound_hook_signature(target_id, supplied)
        if is_inbound
        else verify_hook_signature(target_id, supplied)
    )
    if not ok:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid webhook signature")


@router.post("/voicelink/inbound")
async def voicelink_inbound(
    request: Request,
    body: InboundCallBody,
    db: Db,
    hook_key: Annotated[str | None, Query(min_length=16)] = None,
) -> dict:
    await _verify_voicelink_hook(
        request, db, target_id=body.did, hook_key=hook_key, is_inbound=True
    )
    try:
        res = await handle_inbound_call(
            db,
            did=body.did,
            caller_phone=body.caller_phone,
            voicelink_call_sid=body.call_sid,
            staff_busy=body.staff_busy,
            missed=body.missed,
        )
    except AdmissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return res


@router.post("/voicelink/webhook")
async def voicelink_webhook(
    request: Request,
    body: WebhookBody,
    db: Db,
    hook_key: Annotated[str | None, Query(min_length=16)] = None,
) -> dict:
    await _verify_voicelink_hook(
        request, db, target_id=body.call_id, hook_key=hook_key, is_inbound=False
    )
    call = await apply_webhook_status(
        db,
        call_id=body.call_id,
        status_str=body.status,
        duration_sec=body.duration_sec,
        call_sid=body.call_sid,
    )
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    if (
        call.direction == "inbound"
        and call.status in ("no_answer", "busy", "failed", "cancelled")
        and call.lead_id
        and call.patient_id
    ):
        await schedule_missed_inbound_callback(
            db,
            clinic_id=call.clinic_id,
            lead_id=call.lead_id,
            patient_id=call.patient_id,
            call_id=call.id,
        )
    await db.commit()
    return {"ok": True, "call_id": call.id, "status": call.status}


@router.websocket("/voicelink/stream")
async def voicelink_stream(
    websocket: WebSocket,
    call_id: str | None = Query(default=None),
    token: str | None = Query(default=None),
    hook_key: str | None = Query(default=None),
    did: str | None = Query(default=None),
) -> None:
    from app.core.config import settings

    auth_header = websocket.headers.get("authorization", "")
    bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else None
    header_stream_token = websocket.headers.get("x-voicelink-stream-token") or bearer_token
    header_hook_key = websocket.headers.get("x-voicelink-hook-key")
    is_prod = settings.environment.lower() == "production"

    stream_tok = header_stream_token or token
    authorized = (
        bool(call_id)
        and (
            verify_stream_token(call_id, stream_tok, kind="outbound")
            or (not is_prod and verify_hook_signature(call_id, header_hook_key or hook_key))
        )
    ) or (
        bool(did)
        and (
            verify_stream_token(did, stream_tok, kind="inbound")
            or (not is_prod and verify_inbound_hook_signature(did, header_hook_key or hook_key))
        )
    )

    if not authorized:
        await websocket.close(code=4403)
        return

    await websocket.accept()
    active_call_id = call_id
    active_pipeline: VoicePipelineSession | None = None
    transcript_turns: list[dict] = []

    async def on_start(start_data: dict, call_sid: str) -> None:
        nonlocal active_call_id, active_pipeline
        async with _open_ws_db(websocket) as db:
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
            call = await db.get(Call, active_call_id) if active_call_id else None
            if call is None:
                await db.commit()
                await websocket.close(code=4404)
                return

            clinic_id = call.clinic_id
            call_row_id = call.id
            lead_id = call.lead_id
            patient_id = call.patient_id
            prompt = await build_ai_prompt(
                db, clinic_id=clinic_id, call_type=call.call_type, lead_id=lead_id
            )
            await db.commit()

        async def execute_live_tool(name: str, args: dict) -> dict:
            async with _open_ws_db(websocket) as tool_db:
                executor = HealthcareToolExecutor(
                    tool_db,
                    clinic_id=clinic_id,
                    call_id=call_row_id,
                    lead_id=lead_id,
                    patient_id=patient_id,
                )
                result = await executor.execute(name, args)
                await tool_db.commit()
                return result

        def record_turn(speaker: str, text: str) -> None:
            if text.strip():
                transcript_turns.append({"speaker": speaker, "text": text.strip()})

        pipeline_holder: dict[str, VoicePipelineSession] = {}

        async def forward_agent_audio(ulaw_audio: bytes) -> None:
            p = pipeline_holder.get("session")
            if p is not None:
                await p.deliver_agent_audio(ulaw_audio)

        live_session = create_live_session(
            system_prompt=prompt,
            tool_definitions=TOOL_DEFINITIONS,
            tool_executor=execute_live_tool,
            on_agent_audio=forward_agent_audio,
            on_barge_in=bridge.clear_audio,
            on_transcript_turn=record_turn,
        )
        try:
            await live_session.start()
        except (RuntimeError, OSError, ValueError):
            await live_session.close()
            async with _open_ws_db(websocket) as err_db:
                failed_call = await err_db.get(Call, call_row_id)
                if failed_call is not None and failed_call.status in ("queued", "ringing", "in_progress"):
                    failed_call.status = "failed"
                    failed_call.ended_at = datetime.now(UTC)
                    await err_db.commit()
            await websocket.close(code=1011)
            return

        active_pipeline = VoicePipelineSession(
            system_prompt=prompt,
            tool_definitions=TOOL_DEFINITIONS,
            tool_executor=execute_live_tool,
            on_caller_audio=live_session.send_caller_audio,
            on_close=live_session.close,
        )
        pipeline_holder["session"] = active_pipeline
        active_pipeline.attach_bridge(bridge)

    import asyncio

    from anyio import ClosedResourceError

    bridge = CallMediaBridge(websocket, on_start=on_start, dialect="voicelink")
    input_task = asyncio.create_task(bridge.input_worker())
    output_task = asyncio.create_task(bridge.output_worker())
    try:
        await bridge.reader()
    except (WebSocketDisconnect, ClosedResourceError):
        pass
    finally:
        try:
            await bridge.close()
            if active_pipeline is not None:
                await active_pipeline.close()
            for task in (input_task, output_task):
                task.cancel()
                try:
                    await task
                except (
                    asyncio.CancelledError,
                    RuntimeError,
                    WebSocketDisconnect,
                    ClosedResourceError,
                    OSError,
                ):
                    pass
        finally:
            if active_call_id:
                async with _open_ws_db(websocket) as db:
                    call = await db.get(Call, active_call_id)
                    if call is not None:
                        if transcript_turns:
                            save_call_transcript(call, transcript_turns)
                        if call.status in ("queued", "ringing", "in_progress"):
                            call.status = "completed"
                            call.ended_at = datetime.now(UTC)
                        await db.commit()
