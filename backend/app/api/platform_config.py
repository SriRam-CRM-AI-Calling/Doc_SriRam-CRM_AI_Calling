from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.crypto import encrypt_text
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.identity import AuditLog, Clinic
from app.models.platform_api import ApiKey, OutboundWebhook, SheetConfig
from app.services.platform_api import (
    TIER_PRESETS,
    apply_tier_and_flags,
    create_api_key,
    effective_flags,
    validate_outbound_webhook_url,
)

router = APIRouter(tags=["platform-config"])
Db = Annotated[AsyncSession, Depends(get_session)]


class TierUpdateBody(BaseModel):
    tier_preset: Literal["api_only", "ads_sheet", "full_crm"] | None = None
    feature_flags: dict[str, bool] | None = None


class ApiKeyBody(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class OutboundWebhookBody(BaseModel):
    url: str = Field(min_length=8, max_length=500)
    secret: str = Field(min_length=8, max_length=200)
    events: list[str] = Field(default_factory=lambda: ["call.completed", "appointment.booked"])


class SheetConfigBody(BaseModel):
    spreadsheet_id: str = Field(min_length=4, max_length=160)
    sheet_name: str = Field(default="Calls", min_length=1, max_length=80)
    service_account_json: str = Field(min_length=10, max_length=16000)
    active: bool = True


@router.get("/owner/clinics/{clinic_id}/features")
async def owner_get_features(clinic_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    return {
        "clinic_id": clinic.id,
        "tier_preset": clinic.tier_preset,
        "feature_flags": effective_flags(clinic),
        "presets": list(TIER_PRESETS.keys()),
    }


@router.put("/owner/clinics/{clinic_id}/tier", dependencies=[Depends(require_csrf)])
async def owner_set_tier(
    clinic_id: str, body: TierUpdateBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "platform_owner")
    try:
        clinic = await apply_tier_and_flags(
            db,
            clinic_id=clinic_id,
            tier_preset=body.tier_preset,
            feature_flags=body.feature_flags,
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    db.add(
        AuditLog(
            actor_user_id=identity.user.id,
            clinic_id=clinic.id,
            action="tier_updated",
            target_id=clinic.id,
        )
    )
    await db.commit()
    return {
        "clinic_id": clinic.id,
        "tier_preset": clinic.tier_preset,
        "feature_flags": effective_flags(clinic),
    }


@router.get("/clinic/features")
async def clinic_features(identity: CurrentIdentity) -> dict:
    clinic = require_clinic(identity)
    return {"tier_preset": clinic.tier_preset, "feature_flags": effective_flags(clinic)}


@router.get("/clinic/api-keys")
async def list_api_keys(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(ApiKey).where(ApiKey.clinic_id == clinic.id).order_by(ApiKey.created_at.desc())
        )
    ).scalars()
    return {
        "items": [
            {
                "id": k.id,
                "name": k.name,
                "key_prefix": k.key_prefix,
                "active": k.active,
                "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            }
            for k in rows
        ]
    }


@router.post("/clinic/api-keys", status_code=201, dependencies=[Depends(require_csrf)])
async def create_clinic_api_key(body: ApiKeyBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row, raw_key = await create_api_key(db, clinic_id=clinic.id, name=body.name)
    await db.commit()
    return {"id": row.id, "name": row.name, "key_prefix": row.key_prefix, "api_key": raw_key}


@router.delete("/clinic/api-keys/{key_id}", status_code=204, dependencies=[Depends(require_csrf)])
async def revoke_api_key(key_id: str, identity: CurrentIdentity, db: Db) -> None:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row = (
        await db.execute(select(ApiKey).where(ApiKey.id == key_id, ApiKey.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    row.active = False
    await db.commit()


@router.get("/clinic/outbound-webhooks")
async def list_outbound_webhooks(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(OutboundWebhook)
            .where(OutboundWebhook.clinic_id == clinic.id)
            .order_by(OutboundWebhook.created_at.desc())
        )
    ).scalars()
    return {
        "items": [
            {"id": w.id, "url": w.url, "events": w.events, "active": w.active}
            for w in rows
        ]
    }


@router.post("/clinic/outbound-webhooks", status_code=201, dependencies=[Depends(require_csrf)])
async def create_outbound_webhook(
    body: OutboundWebhookBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    try:
        clean_url = validate_outbound_webhook_url(body.url)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    row = OutboundWebhook(
        clinic_id=clinic.id,
        url=clean_url,
        secret_enc=encrypt_text(body.secret),
        events=body.events,
        active=True,
    )
    db.add(row)
    await db.commit()
    return {"id": row.id, "url": row.url, "events": row.events, "active": row.active}


@router.get("/clinic/sheets")
async def get_sheet_config(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    cfg = (
        await db.execute(select(SheetConfig).where(SheetConfig.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if cfg is None:
        return {"configured": False}
    return {
        "configured": True,
        "spreadsheet_id": cfg.spreadsheet_id,
        "sheet_name": cfg.sheet_name,
        "active": cfg.active,
    }


@router.put("/clinic/sheets", dependencies=[Depends(require_csrf)])
async def save_sheet_config(body: SheetConfigBody, identity: CurrentIdentity, db: Db) -> dict:
    import json

    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    try:
        creds = json.loads(body.service_account_json)
        if (
            not isinstance(creds, dict)
            or not creds.get("client_email")
            or not creds.get("private_key")
        ):
            raise ValueError("Missing client_email or private_key")
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Invalid service_account_json: {exc}"
        ) from exc
    cfg = (
        await db.execute(select(SheetConfig).where(SheetConfig.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if cfg is None:
        cfg = SheetConfig(
            clinic_id=clinic.id,
            spreadsheet_id=body.spreadsheet_id.strip(),
            sheet_name=body.sheet_name.strip(),
            service_account_enc=encrypt_text(body.service_account_json),
            active=body.active,
        )
        db.add(cfg)
    else:
        cfg.spreadsheet_id = body.spreadsheet_id.strip()
        cfg.sheet_name = body.sheet_name.strip()
        cfg.service_account_enc = encrypt_text(body.service_account_json)
        cfg.active = body.active
    await db.commit()
    return {
        "configured": True,
        "spreadsheet_id": cfg.spreadsheet_id,
        "sheet_name": cfg.sheet_name,
        "active": cfg.active,
    }
