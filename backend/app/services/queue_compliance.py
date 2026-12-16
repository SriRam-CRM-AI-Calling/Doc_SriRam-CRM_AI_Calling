from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta

from app.core.crypto import decrypt_text, encrypt_text, normalize_indian_phone, phone_lookup_hash
from app.models.clinic_setup import ClinicSettings
from app.models.crm import Lead, Patient
from app.models.identity import Clinic, Membership
from app.models.queue import CallJob, Campaign, DndNumber
from app.models.voice_calls import Call, PhoneNumber
from app.models.whatsapp import WhatsAppMessage
from app.services.appointments import IST
from app.services.templates import default_clinic_settings
from app.services.voice_calls import (
    TERMINAL_CALL_STATUSES,
    AdmissionError,
    admit_outbound_call,
    create_stream_token,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

VERIFIED_CONSENT_SOURCES = ("form", "called_us", "walk_in", "staff_entered")


def has_verified_lead_consent(lead: Lead | None) -> bool:
    return bool(
        lead is not None
        and lead.consent_source in VERIFIED_CONSENT_SOURCES
        and lead.consent_at is not None
        and lead.consent_proof
        and lead.consent_proof.strip()
    )


def _parse_hhmm(value: str, fallback: tuple[int, int]) -> time:
    try:
        hh, mm = map(int, value.split(":"))
        return time(hh, mm)
    except (ValueError, AttributeError):
        return time(*fallback)


def is_inside_calling_window(cfg: dict, now_utc: datetime | None = None) -> bool:
    now_ist = (now_utc or datetime.now(UTC)).astimezone(IST)
    start_t = _parse_hhmm(cfg.get("calling_window_start", "09:00"), (9, 0))
    end_t = _parse_hhmm(cfg.get("calling_window_end", "20:00"), (20, 0))
    cur_t = now_ist.timetz().replace(tzinfo=None)
    return start_t <= cur_t <= end_t


def next_window_start(cfg: dict, now_utc: datetime | None = None) -> datetime:
    now_ist = (now_utc or datetime.now(UTC)).astimezone(IST)
    start_t = _parse_hhmm(cfg.get("calling_window_start", "09:00"), (9, 0))
    end_t = _parse_hhmm(cfg.get("calling_window_end", "20:00"), (20, 0))
    today_start = datetime.combine(now_ist.date(), start_t, tzinfo=IST)
    today_end = datetime.combine(now_ist.date(), end_t, tzinfo=IST)
    if now_ist < today_start:
        return today_start.astimezone(UTC)
    if now_ist <= today_end:
        return now_ist.astimezone(UTC)
    tomorrow_start = datetime.combine(now_ist.date() + timedelta(days=1), start_t, tzinfo=IST)
    return tomorrow_start.astimezone(UTC)


async def _clinic_cfg(db: AsyncSession, clinic_id: str) -> dict:
    row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic_id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row.settings_json if row else default_clinic_settings()


async def add_to_dnd(
    db: AsyncSession,
    *,
    clinic_id: str,
    phone: str,
    reason: str = "Opt-out / Call mat karo",
) -> DndNumber:
    e164 = normalize_indian_phone(phone)
    p_hash = phone_lookup_hash(clinic_id, e164)
    existing = (
        await db.execute(
            select(DndNumber).where(
                DndNumber.clinic_id == clinic_id, DndNumber.phone_hash == p_hash
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = DndNumber(
            clinic_id=clinic_id,
            phone_hash=p_hash,
            phone_enc=encrypt_text(e164),
            reason=reason[:250],
        )
        db.add(existing)
        await db.flush()

    patient = (
        await db.execute(
            select(Patient).where(Patient.clinic_id == clinic_id, Patient.phone_hash == p_hash)
        )
    ).scalar_one_or_none()
    if patient is not None:
        patient.opted_out = True
        patient.dnd = True
        pending_jobs = (
            await db.execute(
                select(CallJob).where(
                    CallJob.clinic_id == clinic_id,
                    CallJob.patient_id == patient.id,
                    CallJob.status.in_(("pending", "paused")),
                )
            )
        ).scalars()
        for job in pending_jobs:
            job.status = "cancelled"
            job.last_error = "DND / opted out"
    return existing


async def is_dnd(db: AsyncSession, *, clinic_id: str, patient: Patient) -> bool:
    if patient.opted_out or patient.dnd:
        return True
    hit = (
        await db.execute(
            select(DndNumber.id).where(
                DndNumber.clinic_id == clinic_id, DndNumber.phone_hash == patient.phone_hash
            )
        )
    ).scalar_one_or_none()
    return hit is not None


async def check_dial_compliance(
    db: AsyncSession,
    *,
    job: CallJob,
    now_utc: datetime,
    wallet_ok_fn: Callable[[str], bool] | None = None,
) -> tuple[bool, str | None, datetime | None]:
    clinic = await db.get(Clinic, job.clinic_id)
    if clinic is None or not clinic.enabled:
        return False, "clinic_disabled", None
    if wallet_ok_fn is not None and not wallet_ok_fn(job.clinic_id):
        return False, "insufficient_wallet", now_utc + timedelta(minutes=15)
    from app.services.billing import has_sufficient_balance

    if not await has_sufficient_balance(db, job.clinic_id):
        return False, "insufficient_wallet", now_utc + timedelta(minutes=15)
    if job.campaign_id:
        camp = await db.get(Campaign, job.campaign_id)
        if camp is None or camp.status != "running":
            return False, "campaign_not_running", None
    if job.job_type == "test_call":
        payload = job.payload_json or {}
        confirmed_by = payload.get("confirmed_by_user_id")
        confirmed_at = payload.get("confirmed_at")
        phone_enc = payload.get("phone_enc")
        p_hash = str(payload.get("phone_hash") or "")
        if not (payload.get("test_call_confirmed") is True and confirmed_by and confirmed_at and phone_enc):
            return False, "missing_test_confirmation", None
        admin_member = (
            await db.execute(
                select(Membership.id).where(
                    Membership.clinic_id == job.clinic_id,
                    Membership.user_id == str(confirmed_by),
                    Membership.role == "clinic_admin",
                )
            )
        ).scalar_one_or_none()
        if admin_member is None:
            return False, "missing_test_confirmation", None
        if p_hash:
            dnd_hit = (
                await db.execute(
                    select(DndNumber.id).where(
                        DndNumber.clinic_id == job.clinic_id, DndNumber.phone_hash == p_hash
                    )
                )
            ).scalar_one_or_none()
            if dnd_hit is not None:
                return False, "dnd_or_opted_out", None
            patient_hit = (
                await db.execute(
                    select(Patient).where(
                        Patient.clinic_id == job.clinic_id, Patient.phone_hash == p_hash
                    )
                )
            ).scalar_one_or_none()
            if patient_hit is not None and (patient_hit.opted_out or patient_hit.dnd):
                return False, "dnd_or_opted_out", None
    else:
        if not job.lead_id or not job.patient_id:
            return False, "missing_consent", None
        patient = await db.get(Patient, job.patient_id)
        if patient is None or await is_dnd(db, clinic_id=job.clinic_id, patient=patient):
            return False, "dnd_or_opted_out", None
        lead = (
            await db.execute(
                select(Lead).where(
                    Lead.id == job.lead_id,
                    Lead.clinic_id == job.clinic_id,
                    Lead.patient_id == job.patient_id,
                )
            )
        ).scalar_one_or_none()
        if not has_verified_lead_consent(lead):
            return False, "missing_consent", None
    if job.attempts >= job.max_attempts:
        return False, "max_attempts_reached", None

    cfg = await _clinic_cfg(db, job.clinic_id)
    if job.job_type in ("reminder", "delay", "post_care", "review", "recall") and not cfg.get(
        f"{job.job_type}_enabled", True
    ):
        return False, "flow_disabled", None
    if job.job_type == "delay":
        wa_id = (job.payload_json or {}).get("whatsapp_message_id")
        if wa_id:
            wa_msg = await db.get(WhatsAppMessage, wa_id)
            if wa_msg is not None and wa_msg.status == "read":
                return False, "whatsapp_read", None
    if not is_inside_calling_window(cfg, now_utc):
        return False, "outside_window", next_window_start(cfg, now_utc)
    return True, None, None


def schedule_retry(
    job: CallJob,
    *,
    outcome: str,
    now_utc: datetime,
    cfg: dict,
    callback_at: datetime | None = None,
) -> None:
    if outcome == "callback" and callback_at is not None:
        job.status = "pending"
        job.run_after = callback_at
        return
    if job.attempts >= job.max_attempts:
        job.status = "failed"
        job.last_error = f"Max attempts reached ({outcome})"
        return
    if outcome == "busy":
        candidate = now_utc + timedelta(minutes=30)
    elif outcome == "no_answer":
        candidate = now_utc + (timedelta(hours=2) if job.attempts == 1 else timedelta(days=1))
    else:
        job.status = "completed"
        return

    job.status = "pending"
    job.run_after = (
        candidate if is_inside_calling_window(cfg, candidate) else next_window_start(cfg, candidate)
    )


async def claim_due_jobs(
    db: AsyncSession, *, limit: int = 10, now_utc: datetime | None = None
) -> list[CallJob]:
    now = now_utc or datetime.now(UTC)
    jobs = list(
        (
            await db.execute(
                select(CallJob)
                .where(CallJob.status == "pending", CallJob.run_after <= now)
                .order_by(CallJob.run_after)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for job in jobs:
        job.status = "processing"
        job.updated_at = now
    await db.flush()
    return jobs


async def process_queue_batch(
    db: AsyncSession,
    *,
    now_utc: datetime | None = None,
    limit: int = 10,
    wallet_ok_fn: Callable[[str], bool] | None = None,
    dial_fn: Callable[[CallJob, str], Awaitable[str | None]] | None = None,
) -> dict:
    from app.core.config import settings
    from app.voice.voicelink_client import voicelink_client

    now = now_utc or datetime.now(UTC)
    # Phase 1: short DB transaction claims jobs, verifies consent/compliance, prepares dial payloads.
    jobs = await claim_due_jobs(db, limit=limit, now_utc=now)
    dialed = 0
    deferred = 0
    cancelled = 0
    dial_specs: list[dict] = []

    for job in jobs:
        ok, reason, defer_until = await check_dial_compliance(
            db, job=job, now_utc=now, wallet_ok_fn=wallet_ok_fn
        )
        if not ok:
            if reason in (
                "clinic_disabled",
                "dnd_or_opted_out",
                "flow_disabled",
                "whatsapp_read",
                "missing_consent",
                "missing_test_confirmation",
            ):
                job.status = "cancelled"
                job.last_error = reason
                if job.call_id:
                    existing_call = await db.get(Call, job.call_id)
                    if existing_call is not None and existing_call.status not in TERMINAL_CALL_STATUSES:
                        existing_call.status = "cancelled"
                        existing_call.ended_at = now
                cancelled += 1
            elif reason == "campaign_not_running":
                job.status = "paused"
                job.last_error = reason
                deferred += 1
            elif reason == "max_attempts_reached":
                job.status = "failed"
                job.last_error = reason
                cancelled += 1
            else:
                job.status = "pending"
                job.run_after = defer_until or (now + timedelta(minutes=15))
                job.last_error = reason
                deferred += 1
            continue

        call_type = (
            job.job_type
            if job.job_type in ("new_lead", "reminder", "delay", "post_care", "review", "recall")
            else ("new_lead" if job.job_type == "test_call" else "reminder")
        )
        if job.job_type == "campaign":
            camp = await db.get(Campaign, job.campaign_id) if job.campaign_id else None
            call_type = (camp.filter_json or {}).get("call_type", "new_lead") if camp else "new_lead"

        call: Call | None = None
        if job.call_id:
            existing = await db.get(Call, job.call_id)
            if existing is not None and existing.clinic_id == job.clinic_id:
                if existing.status in TERMINAL_CALL_STATUSES:
                    job.status = "completed" if existing.status == "completed" else "cancelled"
                    job.last_error = f"call_{existing.status}"
                    cancelled += 1
                    continue
                call = existing
        if call is None:
            try:
                call = await admit_outbound_call(
                    db,
                    clinic_id=job.clinic_id,
                    lead_id=job.lead_id,
                    patient_id=job.patient_id,
                    call_type=call_type,
                )
            except AdmissionError as exc:
                job.status = "pending"
                job.run_after = now + timedelta(minutes=1)
                job.last_error = str(exc)[:250]
                deferred += 1
                continue

        if dial_fn is None and not voicelink_client.configured():
            call.status = "failed"
            call.ended_at = now
            job.status = "pending"
            job.run_after = now + timedelta(minutes=5)
            job.last_error = "voicelink_not_configured"
            job.call_id = call.id
            deferred += 1
            continue

        payload_phone_enc = (job.payload_json or {}).get("phone_enc")
        if payload_phone_enc:
            customer_phone = decrypt_text(str(payload_phone_enc))
        elif job.patient_id:
            patient = await db.get(Patient, job.patient_id)
            customer_phone = decrypt_text(patient.phone_enc) if patient else ""
        else:
            customer_phone = ""
        phone_num = await db.get(PhoneNumber, call.phone_number_id) if call.phone_number_id else None

        job.attempts += 1
        job.call_id = call.id
        job.status = "processing"
        job.updated_at = now
        dial_specs.append(
            {
                "job_id": job.id,
                "clinic_id": job.clinic_id,
                "call_id": call.id,
                "did_number": phone_num.did if phone_num else "",
                "customer_phone": customer_phone,
                "job_snapshot": job,
            }
        )

    # Commit releases SKIP LOCKED row locks before performing any external HTTP calls.
    await db.commit()

    # Phase 2: Execute external provider requests with no DB locks held.
    outcomes: list[tuple[dict, dict]] = []
    http_base = settings.public_base_url.rstrip("/")
    ws_base = (
        settings.VOICELINK_WEBSOCKET_URL.rstrip("/")
        if settings.VOICELINK_WEBSOCKET_URL
        else http_base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    )
    for spec in dial_specs:
        if dial_fn is not None:
            try:
                outcome = await dial_fn(spec["job_snapshot"], spec["customer_phone"])
                outcomes.append((spec, {"mode": "dial_fn", "outcome": outcome}))
            except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
                outcomes.append((spec, {"mode": "dial_fn", "error": str(exc)[:250]}))
        else:
            call_id = spec["call_id"]
            stream_token = create_stream_token(call_id, kind="outbound")
            try:
                res = await voicelink_client.add_lead(
                    did_number=spec["did_number"],
                    customer_number=spec["customer_phone"],
                    websocket_url=f"{ws_base}/api/voicelink/stream?call_id={call_id}&token={stream_token}",
                    webhook_url=f"{http_base}/api/voicelink/webhook",
                    custom_parameters={
                        "call_id": call_id,
                        "clinic_id": spec["clinic_id"],
                        "stream_token": stream_token,
                    },
                    idempotency_key=f"call:{call_id}",
                )
                outcomes.append((spec, {"mode": "voicelink", "res": res}))
            except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
                outcomes.append(
                    (
                        spec,
                        {
                            "mode": "voicelink",
                            "res": {"success": False, "accepted_unknown": False, "error": str(exc)[:250]},
                        },
                    )
                )

    # Phase 3: Persist provider results in a short DB transaction.
    for spec, result in outcomes:
        job = await db.get(CallJob, spec["job_id"])
        call = await db.get(Call, spec["call_id"])
        if job is None or call is None:
            continue
        if result["mode"] == "dial_fn":
            outcome = result.get("outcome")
            if result.get("error"):
                call.status = "failed"
                call.ended_at = now
                job.status = "pending"
                job.run_after = now + timedelta(minutes=5)
                job.last_error = result["error"]
                deferred += 1
            elif outcome in ("no_answer", "busy"):
                cfg = await _clinic_cfg(db, job.clinic_id)
                schedule_retry(job, outcome=outcome, now_utc=now, cfg=cfg)
                dialed += 1
            elif outcome:
                job.status = "completed"
                dialed += 1
            else:
                dialed += 1
        else:
            res = result["res"]
            if res.get("success"):
                call.status = "ringing"
                call.voicelink_call_sid = (res.get("data") or {}).get("outbound_queue_id")
                job.status = "processing"
                dialed += 1
            elif res.get("accepted_unknown"):
                call.status = "ringing"
                job.status = "processing"
                job.last_error = "voicelink_accepted_unknown"
                dialed += 1
            else:
                call.status = "failed"
                call.ended_at = now
                job.status = "pending"
                job.run_after = now + timedelta(minutes=5)
                job.last_error = str(res.get("error") or "voicelink_rejected")[:250]
                deferred += 1

    await db.commit()
    return {"claimed": len(jobs), "dialed": dialed, "deferred": deferred, "cancelled": cancelled}
