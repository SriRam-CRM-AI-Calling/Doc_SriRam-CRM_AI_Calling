import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from app.core.auth import signing_key
from app.core.crypto import decrypt_text, encrypt_text
from app.models.identity import Clinic
from app.models.voice_calls import Call, PhoneNumber, WebhookReplayEvent
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

ACTIVE_CALL_STATUSES = ("queued", "ringing", "in_progress")
TERMINAL_CALL_STATUSES = ("completed", "failed", "no_answer", "busy", "cancelled")


class AdmissionError(ValueError):
    pass


def hook_signature(call_id: str) -> str:
    return hmac.new(signing_key().encode(), f"voicelink:{call_id}".encode(), hashlib.sha256).hexdigest()


def verify_hook_signature(call_id: str, provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(hook_signature(call_id), provided)


def inbound_hook_signature(did: str) -> str:
    clean = "".join(ch for ch in did if ch.isdigit()) or did
    return hmac.new(signing_key().encode(), f"voicelink-inbound:{clean}".encode(), hashlib.sha256).hexdigest()


def verify_inbound_hook_signature(did: str, provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(inbound_hook_signature(did), provided)


_SEEN_WEBHOOK_EVENTS: dict[str, float] = {}


def create_stream_token(target_id: str, *, kind: str = "outbound", ttl_sec: int = 900) -> str:
    import time

    exp = int(time.time()) + ttl_sec
    mac = hmac.new(
        signing_key().encode("utf-8"),
        f"voicelink-stream:{kind}:{target_id}:{exp}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{exp}.{mac}"


def verify_stream_token(target_id: str, provided: str | None, *, kind: str = "outbound") -> bool:
    import time

    if not provided or "." not in provided:
        return False
    exp_str, _, mac = provided.partition(".")
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected = hmac.new(
        signing_key().encode("utf-8"),
        f"voicelink-stream:{kind}:{target_id}:{exp}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, mac.strip().lower())


def _verify_raw_hmac(*, raw_body: bytes, signature: str, timestamp: str, max_skew_sec: int) -> tuple[bool, int]:
    import time

    try:
        ts = int(timestamp)
    except ValueError:
        return False, 0
    now_ts = int(time.time())
    if abs(now_ts - ts) > max_skew_sec:
        return False, ts
    from app.core.config import settings

    secret = settings.VOICELINK_API_TOKEN or signing_key()
    signed_payload = f"{timestamp}.".encode() + raw_body
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    provided = signature.removeprefix("sha256=")
    return hmac.compare_digest(expected, provided.strip().lower()), ts


def verify_voicelink_raw_signature(
    *,
    raw_body: bytes,
    signature: str | None,
    timestamp: str | None,
    event_id: str | None = None,
    max_skew_sec: int = 300,
) -> bool:
    import time

    if not signature or not timestamp:
        return False
    ok, ts = _verify_raw_hmac(
        raw_body=raw_body, signature=signature, timestamp=timestamp, max_skew_sec=max_skew_sec
    )
    if not ok:
        return False
    now_ts = int(time.time())
    expired = [k for k, exp in _SEEN_WEBHOOK_EVENTS.items() if exp < now_ts]
    for k in expired:
        _SEEN_WEBHOOK_EVENTS.pop(k, None)
    body_digest = hashlib.sha256(f"{ts}.".encode() + raw_body).hexdigest()
    if body_digest in _SEEN_WEBHOOK_EVENTS:
        return False
    if event_id and f"evt:{event_id}" in _SEEN_WEBHOOK_EVENTS:
        return False
    _SEEN_WEBHOOK_EVENTS[body_digest] = now_ts + max_skew_sec
    if event_id:
        _SEEN_WEBHOOK_EVENTS[f"evt:{event_id}"] = now_ts + max_skew_sec
    return True


async def verify_voicelink_raw_signature_db(
    db: AsyncSession,
    *,
    raw_body: bytes,
    signature: str | None,
    timestamp: str | None,
    event_id: str | None = None,
    max_skew_sec: int = 300,
) -> bool:
    if not signature or not timestamp:
        return False
    ok, ts = _verify_raw_hmac(
        raw_body=raw_body, signature=signature, timestamp=timestamp, max_skew_sec=max_skew_sec
    )
    if not ok:
        return False
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=max_skew_sec)
    await db.execute(delete(WebhookReplayEvent).where(WebhookReplayEvent.expires_at < now))
    body_digest = hashlib.sha256(f"{ts}.".encode() + raw_body).hexdigest()
    keys = [f"sig:{body_digest}"]
    if event_id:
        keys.append(f"evt:{event_id[:120]}")
    try:
        async with db.begin_nested():
            for key in keys:
                db.add(
                    WebhookReplayEvent(
                        provider="voicelink",
                        event_key=key,
                        expires_at=expires_at,
                    )
                )
            await db.flush()
    except IntegrityError:
        return False
    return True


def recording_s3_key(clinic_id: str, call_id: str, now: datetime | None = None) -> str:
    dt = now or datetime.now(UTC)
    return f"{clinic_id}/{dt.year:04d}/{dt.month:02d}/{call_id}.wav"


async def _clinic_concurrency_usage(db: AsyncSession, clinic_id: str) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(Call)
        .where(Call.clinic_id == clinic_id, Call.status.in_(ACTIVE_CALL_STATUSES))
    )
    return int(count or 0)


async def admit_outbound_call(
    db: AsyncSession,
    *,
    clinic_id: str,
    lead_id: str | None = None,
    patient_id: str | None = None,
    call_type: str = "new_lead",
    phone_number_id: str | None = None,
) -> Call:
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None or not clinic.enabled:
        raise AdmissionError("Clinic is not active")

    from app.services.billing import has_sufficient_balance

    if not await has_sufficient_balance(db, clinic_id):
        raise AdmissionError("Insufficient clinic wallet balance")

    numbers_stmt = select(PhoneNumber).where(
        PhoneNumber.clinic_id == clinic_id,
        PhoneNumber.active.is_(True),
        PhoneNumber.outbound_enabled.is_(True),
    )
    if phone_number_id:
        numbers_stmt = numbers_stmt.where(PhoneNumber.id == phone_number_id)
    numbers = list((await db.execute(numbers_stmt.order_by(PhoneNumber.created_at))).scalars())
    if not numbers:
        raise AdmissionError("No outbound phone number assigned to clinic")

    total_cap = sum(n.channels for n in numbers)
    if await _clinic_concurrency_usage(db, clinic_id) >= total_cap:
        raise AdmissionError("Clinic outbound concurrency limit reached")

    chosen = numbers[0]
    call = Call(
        clinic_id=clinic_id,
        lead_id=lead_id,
        patient_id=patient_id,
        phone_number_id=chosen.id,
        direction="outbound",
        call_type=call_type,
        status="queued",
    )
    db.add(call)
    await db.flush()
    call.recording_key = recording_s3_key(clinic_id, call.id)
    return call


async def admit_inbound_call(
    db: AsyncSession,
    *,
    did: str,
    voicelink_call_sid: str | None = None,
) -> Call:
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

    total_cap = await db.scalar(
        select(func.coalesce(func.sum(PhoneNumber.channels), 0)).where(
            PhoneNumber.clinic_id == clinic.id,
            PhoneNumber.active.is_(True),
            PhoneNumber.inbound_enabled.is_(True),
        )
    )
    if await _clinic_concurrency_usage(db, clinic.id) >= int(total_cap or 0):
        raise AdmissionError("Clinic inbound concurrency limit reached")

    call = Call(
        clinic_id=clinic.id,
        phone_number_id=number.id,
        direction="inbound",
        call_type="inbound",
        status="in_progress",
        voicelink_call_sid=voicelink_call_sid,
    )
    db.add(call)
    await db.flush()
    call.recording_key = recording_s3_key(clinic.id, call.id)
    return call


async def apply_webhook_status(
    db: AsyncSession,
    *,
    call_id: str,
    status_str: str,
    duration_sec: int = 0,
    call_sid: str | None = None,
) -> Call | None:
    call = await db.get(Call, call_id)
    if call is None:
        return None
    normalized = status_str.strip().lower()
    allowed = set(ACTIVE_CALL_STATUSES) | set(TERMINAL_CALL_STATUSES)
    if normalized in allowed:
        call.status = normalized
    if duration_sec >= 0:
        call.duration_sec = duration_sec
    if call_sid:
        call.voicelink_call_sid = call_sid
    if call.status in TERMINAL_CALL_STATUSES and call.ended_at is None:
        call.ended_at = datetime.now(UTC)
    if call.status in TERMINAL_CALL_STATUSES and (call.duration_sec or 0) > 0:
        from app.services.billing import bill_call_end

        await bill_call_end(db, call_id=call.id)
    if call.status in TERMINAL_CALL_STATUSES:
        from app.models.queue import CallJob

        job = (
            await db.execute(
                select(CallJob).where(CallJob.call_id == call.id, CallJob.status == "processing")
            )
        ).scalar_one_or_none()
        if job is not None:
            job.status = "completed" if call.status == "completed" else "failed"
            job.last_error = None if call.status == "completed" else f"call_{call.status}"
    return call


async def release_stale_calls(db: AsyncSession, *, ring_timeout_sec: int = 45) -> int:
    cutoff = datetime.now(UTC) - timedelta(seconds=ring_timeout_sec + 60)
    stale = list(
        (
            await db.execute(
                select(Call).where(
                    Call.status.in_(("queued", "ringing")),
                    Call.created_at <= cutoff,
                )
            )
        ).scalars()
    )
    now = datetime.now(UTC)
    for call in stale:
        call.status = "no_answer"
        call.ended_at = now
        call.outcome = call.outcome or "no_answer"
    return len(stale)


def save_call_transcript(call: Call, turns: list[dict]) -> None:
    call.transcript_enc = encrypt_text(json.dumps(turns, ensure_ascii=False))


def load_call_transcript(call: Call) -> list[dict]:
    if not call.transcript_enc:
        return []
    return json.loads(decrypt_text(call.transcript_enc))


class VoicePipelineSession:
    """Healthcare-only two-way voice pipeline session bound to CallMediaBridge."""

    def __init__(
        self,
        *,
        system_prompt: str,
        tool_definitions: list[dict],
        tool_executor: Callable[[str, dict], Awaitable[dict]],
        on_caller_audio: Callable[[bytes], Awaitable[bytes | None]] | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.system_prompt = system_prompt
        self.tool_definitions = tool_definitions
        self.tool_executor = tool_executor
        self.on_caller_audio = on_caller_audio
        self.on_close = on_close
        self.bridge = None
        self.closed = False
        self.caller_audio_bytes = 0
        self.agent_audio_bytes = 0

    def attach_bridge(self, bridge) -> None:
        self.bridge = bridge
        bridge.pipeline = self
        bridge.pipeline_ready.set()

    async def deliver_agent_audio(self, ulaw_audio: bytes) -> None:
        if self.closed or not ulaw_audio or self.bridge is None:
            return
        self.agent_audio_bytes += len(ulaw_audio)
        await self.bridge.send_audio(ulaw_audio)

    async def send_caller_audio(self, audio: bytes) -> None:
        if self.closed or not audio:
            return
        self.caller_audio_bytes += len(audio)
        if self.on_caller_audio is not None:
            reply_audio = await self.on_caller_audio(audio)
            if reply_audio:
                await self.deliver_agent_audio(reply_audio)

    async def execute_tool(self, name: str, args: dict) -> dict:
        return await self.tool_executor(name, args)

    async def close(self) -> None:
        self.closed = True
        if self.on_close is not None:
            await self.on_close()
        self.bridge = None
