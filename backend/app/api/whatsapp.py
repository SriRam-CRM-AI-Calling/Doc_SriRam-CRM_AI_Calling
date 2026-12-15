"""Clinic WhatsApp setup and signed Meta status callbacks."""

import hashlib
import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.crypto import decrypt_text, encrypt_text
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.crm import LeadEvent
from app.models.whatsapp import WhatsAppConfig, WhatsAppMessage, WhatsAppTemplate
from app.services.ingestion import secret_digest

router = APIRouter(tags=["whatsapp"])
Db = Annotated[AsyncSession, Depends(get_session)]


class ConfigBody(BaseModel):
    phone_number_id: str = Field(pattern=r"^[0-9]{5,30}$")
    access_token: str = Field(min_length=8, max_length=2048)
    app_secret: str = Field(min_length=16, max_length=512)
    verify_token: str = Field(min_length=16, max_length=256)
    active: bool = False


class TemplateBody(BaseModel):
    message_type: Literal["appointment_confirmation", "clinic_location", "reminder", "delay_notice", "review_request", "doctor_profile"]
    meta_name: str = Field(pattern=r"^[a-z0-9_]{1,512}$")
    language: str = Field(pattern=r"^[a-z]{2}_[A-Z]{2}$")
    variables: list[Literal["slot_start", "map_link", "review_link", "delay_minutes", "new_suggested_time", "doctor_name"]] = Field(default_factory=list, max_length=10)


@router.get("/clinic/whatsapp")
async def get_config(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    cfg = (await db.execute(select(WhatsAppConfig).where(WhatsAppConfig.clinic_id == clinic.id))).scalar_one_or_none()
    templates = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.clinic_id == clinic.id))).scalars().all()
    return {"configured": cfg is not None, "phone_number_id": cfg.phone_number_id if cfg else None,
            "active": cfg.active if cfg else False,
            "templates": [{"message_type": t.message_type, "meta_name": t.meta_name,
                           "language": t.language, "variables": t.variables} for t in templates]}


@router.put("/clinic/whatsapp", dependencies=[Depends(require_csrf)])
async def put_config(body: ConfigBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    conflict = (await db.execute(select(WhatsAppConfig).where(
        WhatsAppConfig.phone_number_id == body.phone_number_id, WhatsAppConfig.clinic_id != clinic.id
    ))).scalar_one_or_none()
    if conflict:
        raise HTTPException(status.HTTP_409_CONFLICT, "Sender already belongs to another clinic")
    cfg = (await db.execute(select(WhatsAppConfig).where(WhatsAppConfig.clinic_id == clinic.id))).scalar_one_or_none()
    if cfg is None:
        cfg = WhatsAppConfig(clinic_id=clinic.id)
        db.add(cfg)
    cfg.phone_number_id = body.phone_number_id
    cfg.token_enc = encrypt_text(body.access_token)
    cfg.app_secret_enc = encrypt_text(body.app_secret)
    cfg.verify_token_hash = secret_digest(body.verify_token)
    cfg.active = body.active
    await db.commit()
    return {"configured": True, "phone_number_id": cfg.phone_number_id, "active": cfg.active}


@router.put("/clinic/whatsapp/templates", dependencies=[Depends(require_csrf)])
async def put_template(body: TemplateBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row = (await db.execute(select(WhatsAppTemplate).where(
        WhatsAppTemplate.clinic_id == clinic.id, WhatsAppTemplate.message_type == body.message_type
    ))).scalar_one_or_none()
    if row is None:
        row = WhatsAppTemplate(clinic_id=clinic.id, message_type=body.message_type)
        db.add(row)
    row.meta_name, row.language, row.variables = body.meta_name, body.language, list(body.variables)
    await db.commit()
    return {"message_type": row.message_type, "meta_name": row.meta_name, "language": row.language, "variables": row.variables}


@router.get("/hooks/whatsapp")
async def verify_webhook(
    db: Db,
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    if hub_mode != "subscribe" or not hub_verify_token or not hub_challenge:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")
    cfg = (await db.execute(select(WhatsAppConfig).where(
        WhatsAppConfig.active.is_(True), WhatsAppConfig.verify_token_hash == secret_digest(hub_verify_token)
    ))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")
    return PlainTextResponse(hub_challenge)


@router.post("/hooks/whatsapp")
async def status_webhook(request: Request, db: Db) -> dict:
    raw = await request.body()
    if len(raw) > 256_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large")
    # Parse only enough untrusted data to select the candidate secret. No mutation before HMAC.
    try:
        import json
        payload = json.loads(raw)
        changes = [change for entry in payload.get("entry", []) for change in entry.get("changes", [])]
        phone_ids = {str(change.get("value", {}).get("metadata", {}).get("phone_number_id", "")) for change in changes}
        if len(phone_ids) != 1 or "" in phone_ids:
            raise ValueError("Missing sender")
        phone_id = next(iter(phone_ids))
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid payload") from exc
    cfg = (await db.execute(select(WhatsAppConfig).where(
        WhatsAppConfig.phone_number_id == phone_id, WhatsAppConfig.active.is_(True)
    ))).scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown sender")
    signature = request.headers.get("x-hub-signature-256", "")
    digest = hmac.new(decrypt_text(cfg.app_secret_enc).encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, f"sha256={digest}"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")
    rank = {"sent": 1, "delivered": 2, "read": 3}
    changed = 0
    for change in changes:
        for item in change.get("value", {}).get("statuses", []):
            status_value = item.get("status")
            if status_value not in (*rank, "failed"):
                continue
            msg = (await db.execute(select(WhatsAppMessage).where(
                WhatsAppMessage.clinic_id == cfg.clinic_id, WhatsAppMessage.meta_message_id == item.get("id")
            ))).scalar_one_or_none()
            if msg is None:
                continue
            if msg.status in ("read", "failed") or (msg.status == "delivered" and status_value in ("sent", "failed")):
                continue
            if status_value in rank and rank.get(msg.status, 0) >= rank[status_value]:
                continue
            msg.status = status_value
            if status_value == "failed":
                msg.error_code = "meta_delivery_failed"
            if msg.lead_id:
                db.add(LeadEvent(clinic_id=cfg.clinic_id, lead_id=msg.lead_id, event_type=f"whatsapp_{status_value}", detail=msg.message_type))
            changed += 1
    await db.commit()
    return {"ok": True, "updated": changed}

