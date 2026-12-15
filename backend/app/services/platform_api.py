import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import aiohttp
from app.core.crypto import decrypt_text, encrypt_text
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
        full_payload = {"event": event_type, "data": payload}
        minimal_refs = {
            k: payload[k]
            for k in ("patient_id", "call_id", "appointment_id")
            if isinstance(payload, dict) and k in payload and payload[k] is not None
        }
        db.add(
            OutboundWebhookDelivery(
                clinic_id=clinic_id,
                webhook_id=hook.id,
                event_type=event_type,
                payload_json={"event": event_type, "data": minimal_refs},
                payload_enc=encrypt_text(json.dumps(full_payload, separators=(",", ":"), sort_keys=True)),
                status="pending",
                next_retry_at=now,
            )
        )
        queued += 1
    if queued:
        await db.flush()
    return queued


def validate_outbound_webhook_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Outbound webhook URL must use https:// with a valid hostname")
    host = parsed.hostname
    try:
        ip_objs = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError("Webhook hostname could not be resolved") from exc
        ip_objs = [ipaddress.ip_address(info[4][0]) for info in infos]
    for ip in ip_objs:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError("Webhook destination resolves to a disallowed private or local IP")
    return url.strip()


async def _default_http_post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    validate_outbound_webhook_url(url)
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session, session.post(
        url, data=body, headers=headers, allow_redirects=False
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
        if d.payload_enc:
            decoded_payload = json.loads(decrypt_text(d.payload_enc))
        else:
            decoded_payload = d.payload_json
        body = json.dumps(decoded_payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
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


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
ALLOWED_GOOGLE_TOKEN_URIS = {
    "https://oauth2.googleapis.com/token",
    "https://accounts.google.com/o/oauth2/token",
}


async def _append_google_sheet_row(
    spreadsheet_id: str, sheet_name: str, creds: dict, row_values: list[str]
) -> bool:
    import base64
    import time as _time
    from urllib.parse import quote

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    client_email = creds.get("client_email")
    private_key_pem = creds.get("private_key")
    supplied_token_uri = str(creds.get("token_uri") or "").strip()
    if supplied_token_uri and supplied_token_uri not in ALLOWED_GOOGLE_TOKEN_URIS:
        return False
    if not client_email or not private_key_pem:
        return False

    now = int(_time.time())
    b64 = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
    header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
    claims = b64(
        json.dumps(
            {
                "iss": client_email,
                "scope": "https://www.googleapis.com/auth/spreadsheets",
                "aud": GOOGLE_TOKEN_URL,
                "exp": now + 3600,
                "iat": now,
            }
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr]
    assertion = f"{header}.{claims}.{b64(sig)}"

    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            GOOGLE_TOKEN_URL,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            allow_redirects=False,
        ) as tok_resp:
            if tok_resp.status != 200:
                return False
            token_data = await tok_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                return False
        encoded_id = quote(spreadsheet_id, safe="")
        encoded_sheet = quote(sheet_name, safe="")
        sheets_url = (
            f"https://sheets.googleapis.com/v4/spreadsheets/{encoded_id}"
            f"/values/{encoded_sheet}!A:H:append?valueInputOption=USER_ENTERED"
        )
        async with session.post(
            sheets_url,
            json={"values": [row_values]},
            headers={"Authorization": f"Bearer {access_token}"},
            allow_redirects=False,
        ) as resp:
            return 200 <= resp.status < 300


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
    creds = json.loads(decrypt_text(cfg.service_account_enc))
    sender = append_fn or _append_google_sheet_row
    try:
        return await sender(cfg.spreadsheet_id, cfg.sheet_name, creds, row_values)
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
        return False
