import hashlib
import hmac
import json
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import aiohttp
from app.core.crypto import decrypt_text
from app.models.identity import Clinic
from app.models.platform_api import (
    ApiKey,
    OutboundWebhook,
    OutboundWebhookDelivery,
    SheetConfig,
)
from app.models.voice_calls import Call
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

FEATURE_KEYS = (
    "crm_ui",
    "ads_ingestion",
    "sheets_export",
    "public_api",
    "inbound_ai",
    "reminder",
    "delay",
    "post_care",
    "review",
    "recall",
)

TIER_PRESETS: dict[str, dict[str, bool]] = {
    "api_only": {
        "crm_ui": False,
        "ads_ingestion": False,
        "sheets_export": False,
        "public_api": True,
        "inbound_ai": True,
        "reminder": False,
        "delay": False,
        "post_care": False,
        "review": False,
        "recall": False,
    },
    "ads_sheet": {
        "crm_ui": False,
        "ads_ingestion": True,
        "sheets_export": True,
        "public_api": True,
        "inbound_ai": True,
        "reminder": True,
        "delay": False,
        "post_care": False,
        "review": True,
        "recall": False,
    },
    "full_crm": {k: True for k in FEATURE_KEYS},
}


def effective_flags(clinic: Clinic) -> dict[str, bool]:
    base = dict(TIER_PRESETS.get(clinic.tier_preset, TIER_PRESETS["full_crm"]))
    for key, val in (clinic.feature_flags or {}).items():
        if key in FEATURE_KEYS:
            base[key] = bool(val)
    return base


async def apply_tier_and_flags(
    db: AsyncSession,
    *,
    clinic_id: str,
    tier_preset: str | None = None,
    feature_flags: dict[str, bool] | None = None,
) -> Clinic:
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise LookupError("Clinic not found")
    if tier_preset is not None:
        if tier_preset not in TIER_PRESETS:
            raise ValueError("Invalid tier_preset")
        clinic.tier_preset = tier_preset
        clinic.feature_flags = dict(TIER_PRESETS[tier_preset])
    if feature_flags is not None:
        merged = effective_flags(clinic)
        for k, v in feature_flags.items():
            if k in FEATURE_KEYS:
                merged[k] = bool(v)
        clinic.feature_flags = merged
    await db.flush()
    return clinic


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def create_api_key(db: AsyncSession, *, clinic_id: str, name: str) -> tuple[ApiKey, str]:
    raw_key = f"dcrm_live_{secrets.token_urlsafe(24)}"
    row = ApiKey(
        clinic_id=clinic_id,
        name=name.strip(),
        key_prefix=raw_key[:14],
        key_hash=hash_api_key(raw_key),
        active=True,
    )
    db.add(row)
    await db.flush()
    return row, raw_key


async def authenticate_api_key(db: AsyncSession, raw_key: str) -> Clinic | None:
    if not raw_key:
        return None
    digest = hash_api_key(raw_key.strip())
    row = (
        await db.execute(
            select(ApiKey).where(ApiKey.key_hash == digest, ApiKey.active.is_(True))
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    clinic = await db.get(Clinic, row.clinic_id)
    if clinic is None or not clinic.enabled:
        return None
    if not effective_flags(clinic).get("public_api", True):
        return None
    row.last_used_at = datetime.now(UTC)
    return clinic


def sign_webhook_payload(secret: str, body_bytes: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


async def enqueue_outbound_event(
    db: AsyncSession,
    *,
    clinic_id: str,
    event_type: str,
    payload: dict,
) -> int:
    hooks = list(
        (
            await db.execute(
                select(OutboundWebhook).where(
                    OutboundWebhook.clinic_id == clinic_id, OutboundWebhook.active.is_(True)
                )
            )
        ).scalars()
    )
    queued = 0
    now = datetime.now(UTC)
    for hook in hooks:
        events = hook.events or []
        if events and event_type not in events:
            continue
        db.add(
            OutboundWebhookDelivery(
                clinic_id=clinic_id,
                webhook_id=hook.id,
                event_type=event_type,
                payload_json={"event": event_type, "data": payload},
                status="pending",
                next_retry_at=now,
            )
        )
        queued += 1
    if queued:
        await db.flush()
    return queued


async def _default_http_post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session, session.post(
        url, data=body, headers=headers
    ) as resp:
        text = await resp.text()
        return resp.status, text[:200]


async def process_outbound_webhooks(
    db: AsyncSession,
    *,
    now_utc: datetime | None = None,
    limit: int = 10,
    post_fn: Callable[[str, bytes, dict[str, str]], Awaitable[tuple[int, str]]] | None = None,
) -> dict:
    now = now_utc or datetime.now(UTC)
    sender = post_fn or _default_http_post
    deliveries = list(
        (
            await db.execute(
                select(OutboundWebhookDelivery)
                .where(
                    OutboundWebhookDelivery.status == "pending",
                    OutboundWebhookDelivery.next_retry_at <= now,
                )
                .order_by(OutboundWebhookDelivery.next_retry_at)
                .limit(limit)
            )
        ).scalars()
    )
    delivered = 0
    retried = 0
    failed = 0
    for d in deliveries:
        hook = await db.get(OutboundWebhook, d.webhook_id)
        if hook is None or not hook.active:
            d.status = "failed"
            d.last_error = "webhook_inactive"
            failed += 1
            continue
        body = json.dumps(d.payload_json, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = sign_webhook_payload(decrypt_text(hook.secret_enc), body)
        headers = {
            "Content-Type": "application/json",
            "X-DocCRM-Event": d.event_type,
            "X-DocCRM-Signature": sig,
        }
        d.attempts += 1
        try:
            code, err = await sender(hook.url, body, headers)
            ok = 200 <= code < 300
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            ok = False
            err = str(exc)[:200]
            code = 0

        if ok:
            d.status = "delivered"
            d.last_error = None
            delivered += 1
        elif d.attempts >= d.max_attempts:
            d.status = "failed"
            d.last_error = f"HTTP {code}: {err}"[:250]
            failed += 1
        else:
            backoff_sec = 30 * (2 ** (d.attempts - 1))
            d.next_retry_at = now + timedelta(seconds=backoff_sec)
            d.last_error = f"HTTP {code}: {err}"[:250]
            retried += 1
    return {"claimed": len(deliveries), "delivered": delivered, "retried": retried, "failed": failed}


async def export_call_to_sheet(
    db: AsyncSession,
    *,
    call: Call,
    summary_text: str,
    append_fn: Callable[[str, str, dict, list[str]], Awaitable[bool]] | None = None,
) -> bool:
    clinic = await db.get(Clinic, call.clinic_id)
    if clinic is None or not effective_flags(clinic).get("sheets_export", False):
        return False
    cfg = (
        await db.execute(
            select(SheetConfig).where(
                SheetConfig.clinic_id == call.clinic_id, SheetConfig.active.is_(True)
            )
        )
    ).scalar_one_or_none()
    if cfg is None:
        return False

    row_values = [
        call.id,
        call.created_at.isoformat() if call.created_at else "",
        call.direction,
        call.call_type,
        call.status,
        str(call.duration_sec or 0),
        call.outcome or "",
        summary_text,
    ]
    if append_fn is not None:
        creds = json.loads(decrypt_text(cfg.service_account_enc))
        return await append_fn(cfg.spreadsheet_id, cfg.sheet_name, creds, row_values)
    # In local/offline environments without google-auth/Sheets credentials, return False cleanly.
    return False
