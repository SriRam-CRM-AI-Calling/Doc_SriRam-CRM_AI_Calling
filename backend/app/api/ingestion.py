import json
import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.config import settings
from app.core.crypto import decrypt_text, encrypt_text
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.ingestion import Integration, WebhookEndpoint
from app.services.ingestion import (
    extract_meta_fields,
    fetch_meta_lead_graph,
    ingest_lead_and_enqueue,
    secret_digest,
    source_report,
    verify_secret,
)

router = APIRouter(tags=["ingestion"])
Db = Annotated[AsyncSession, Depends(get_session)]
MetaFetcher = Callable[[str, str], Awaitable[dict]]


class MetaIntegrationBody(BaseModel):
    page_id: str = Field(min_length=2, max_length=128)
    page_name: str = Field(min_length=2, max_length=160)
    page_token: str = Field(min_length=8, max_length=512)
    verify_token: str = Field(min_length=4, max_length=128)
    form_mappings: dict = Field(default_factory=dict)


class GoogleIntegrationBody(BaseModel):
    display_name: str = Field(default="Google Ads", min_length=2, max_length=160)
    google_key: str = Field(min_length=8, max_length=256)
    form_mappings: dict = Field(default_factory=dict)


class WebhookEndpointBody(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    secret: str = Field(min_length=8, max_length=256)
    field_mapping: dict[str, str] = Field(default_factory=dict)
    default_specialty: str | None = Field(default=None, max_length=120)


@router.get("/clinic/integrations")
async def list_integrations(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    ints = (
        await db.execute(
            select(Integration).where(Integration.clinic_id == clinic.id).order_by(Integration.created_at)
        )
    ).scalars()
    hooks = (
        await db.execute(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.clinic_id == clinic.id)
            .order_by(WebhookEndpoint.created_at)
        )
    ).scalars()
    return {
        "integrations": [
            {
                "id": i.id,
                "provider": i.provider,
                "external_id": i.external_id,
                "display_name": i.display_name,
                "connected": bool(i.token_enc),
                "form_mappings": i.form_mappings,
                "active": i.active,
            }
            for i in ints
        ],
        "webhooks": [
            {
                "id": h.id,
                "clinic_key": h.clinic_key,
                "name": h.name,
                "field_mapping": h.field_mapping,
                "default_specialty": h.default_specialty,
                "active": h.active,
            }
            for h in hooks
        ],
    }


@router.post("/clinic/integrations/meta", status_code=201, dependencies=[Depends(require_csrf)])
async def save_meta_integration(body: MetaIntegrationBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Integration).where(
                Integration.clinic_id == clinic.id,
                Integration.provider == "meta",
                Integration.external_id == body.page_id.strip(),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = Integration(
            clinic_id=clinic.id,
            provider="meta",
            external_id=body.page_id.strip(),
        )
        db.add(row)
    row.display_name = body.page_name.strip()
    row.token_enc = encrypt_text(body.page_token.strip())
    row.verify_token_hash = secret_digest(body.verify_token.strip())
    row.form_mappings = body.form_mappings
    row.active = True
    await db.commit()
    return {
        "id": row.id,
        "provider": row.provider,
        "external_id": row.external_id,
        "display_name": row.display_name,
        "connected": True,
    }


@router.post("/clinic/integrations/google", status_code=201, dependencies=[Depends(require_csrf)])
async def save_google_integration(
    body: GoogleIntegrationBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Integration).where(
                Integration.clinic_id == clinic.id, Integration.provider == "google"
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = Integration(clinic_id=clinic.id, provider="google")
        db.add(row)
    row.display_name = body.display_name.strip()
    row.token_enc = encrypt_text(body.google_key.strip())
    row.verify_token_hash = secret_digest(body.google_key.strip())
    row.form_mappings = body.form_mappings
    row.active = True
    await db.commit()
    return {
        "id": row.id,
        "provider": row.provider,
        "display_name": row.display_name,
        "connected": True,
    }


@router.post("/clinic/integrations/webhooks", status_code=201, dependencies=[Depends(require_csrf)])
async def create_webhook_endpoint(
    body: WebhookEndpointBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    hook = WebhookEndpoint(
        clinic_id=clinic.id,
        clinic_key=f"wh_{secrets.token_urlsafe(12)}",
        name=body.name.strip(),
        secret_hash=secret_digest(body.secret),
        field_mapping=body.field_mapping,
        default_specialty=body.default_specialty,
    )
    db.add(hook)
    await db.commit()
    return {
        "id": hook.id,
        "clinic_key": hook.clinic_key,
        "name": hook.name,
        "field_mapping": hook.field_mapping,
        "default_specialty": hook.default_specialty,
    }


@router.get("/clinic/reports/sources")
async def get_source_report(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    return {"items": await source_report(db, clinic_id=clinic.id)}


@router.get("/hooks/meta/webhook")
async def verify_meta_webhook(
    db: Db,
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    if hub_mode != "subscribe" or not hub_verify_token or not hub_challenge:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")
    match = (
        await db.execute(
            select(Integration.id).where(
                Integration.provider == "meta",
                Integration.active.is_(True),
                Integration.verify_token_hash == secret_digest(hub_verify_token),
            )
        )
    ).scalar_one_or_none()
    if match is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")
    return PlainTextResponse(hub_challenge)


async def process_meta_webhook_payload(
    db: AsyncSession, payload: dict, *, fetcher: MetaFetcher = fetch_meta_lead_graph
) -> int:
    ingested = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            val = change.get("value") or {}
            page_id = str(val.get("page_id") or entry.get("id") or "").strip()
            leadgen_id = str(val.get("leadgen_id") or "").strip()
            form_id = str(val.get("form_id") or "").strip() or None
            ad_id = str(val.get("ad_id") or "").strip() or None
            if not page_id or not leadgen_id:
                continue
            integ = (
                await db.execute(
                    select(Integration).where(
                        Integration.provider == "meta",
                        Integration.external_id == page_id,
                        Integration.active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if integ is None or not integ.token_enc:
                continue
            graph = await fetcher(decrypt_text(integ.token_enc), leadgen_id)
            fields = extract_meta_fields(graph)
            name = fields.get("full_name") or fields.get("name") or "Meta Lead"
            phone = fields.get("phone_number") or fields.get("phone") or ""
            if not phone:
                continue
            await ingest_lead_and_enqueue(
                db,
                clinic_id=integ.clinic_id,
                name=name,
                phone=phone,
                source="meta",
                consent_source="form",
                consent_proof=f"meta:leadgen:{leadgen_id}",
                city=fields.get("city"),
                campaign=str(graph.get("campaign_name") or "") or None,
                ad_id=ad_id,
                form_id=form_id,
                form_mappings=integ.form_mappings,
                event_id=leadgen_id,
            )
            ingested += 1
    return ingested


@router.post("/hooks/meta/webhook")
async def receive_meta_webhook(request: Request, db: Db) -> dict:
    import hashlib
    import hmac
    import json

    from app.core.config import settings
    from app.core.crypto import decrypt_text
    from app.models.whatsapp import WhatsAppConfig

    raw_body = await request.body()
    if len(raw_body) > 262_144:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large")

    sig_header = request.headers.get("X-Hub-Signature-256", "")
    if not sig_header.startswith("sha256="):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing X-Hub-Signature-256")
    provided_sig = sig_header[7:].strip().lower()

    try:
        payload = json.loads(raw_body)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON") from exc

    global_secret = (
        settings.meta_app_secret.get_secret_value()
        if settings.meta_app_secret and settings.meta_app_secret.get_secret_value()
        else None
    )
    global_match = bool(
        global_secret
        and hmac.compare_digest(
            hmac.new(global_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest(),
            provided_sig,
        )
    )

    entries = list(payload.get("entry") or [])
    if global_match:
        authorized_entries = entries
    else:
        authorized_entries = []
        page_ids = {str(entry.get("id") or "") for entry in entries if entry.get("id")}
        matching_pages: set[str] = set()
        if page_ids:
            integs = (
                await db.execute(
                    select(Integration).where(
                        Integration.provider == "meta",
                        Integration.active.is_(True),
                        Integration.external_id.in_(page_ids),
                    )
                )
            ).scalars()
            for integ in integs:
                wa_cfg = (
                    await db.execute(
                        select(WhatsAppConfig).where(WhatsAppConfig.clinic_id == integ.clinic_id)
                    )
                ).scalar_one_or_none()
                if wa_cfg is not None and wa_cfg.app_secret_enc:
                    sec = decrypt_text(wa_cfg.app_secret_enc)
                    if hmac.compare_digest(
                        hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest(),
                        provided_sig,
                    ) and integ.external_id:
                        matching_pages.add(integ.external_id)
        authorized_entries = [
            entry for entry in entries if str(entry.get("id") or "") in matching_pages
        ]
        if not authorized_entries:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid Meta webhook signature")

    count = await process_meta_webhook_payload(db, {**payload, "entry": authorized_entries})
    await db.commit()
    return {"ok": True, "ingested": count}


class _GoogleColItem(BaseModel):
    column_id: str = Field(max_length=64)
    string_value: str | None = Field(default="", max_length=256)


class GoogleLeadWebhookBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    google_key: str = Field(min_length=8, max_length=256)
    user_column_data: list[_GoogleColItem] = Field(default_factory=list, max_length=50)
    name: str | None = Field(default=None, max_length=160)
    phone: str | None = Field(default=None, max_length=24)
    campaign_id: str | None = Field(default=None, max_length=120)
    form_id: str | None = Field(default=None, max_length=120)


async def _read_bounded_json(request: Request, max_bytes: int | None = None) -> dict:
    limit = max_bytes or settings.max_webhook_body_bytes
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > limit:
            raise HTTPException(
                status.HTTP_413_CONTENT_ENTITY_TOO_LARGE
                if hasattr(status, "HTTP_413_CONTENT_ENTITY_TOO_LARGE")
                else 413,
                "Webhook payload too large",
            )
    try:
        parsed = json.loads(chunks.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON payload") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Expected JSON object")
    if len(parsed) > 64:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Too many payload fields")
    return parsed


@router.post("/hooks/google/lead", status_code=201)
async def receive_google_lead(request: Request, db: Db) -> dict:
    raw_payload = await _read_bounded_json(request)
    try:
        body = GoogleLeadWebhookBody.model_validate(raw_payload)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid google_key") from exc
    google_key = body.google_key.strip()
    integ = (
        await db.execute(
            select(Integration).where(
                Integration.provider == "google",
                Integration.active.is_(True),
                Integration.verify_token_hash == secret_digest(google_key),
            )
        )
    ).scalar_one_or_none()
    if integ is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid google_key")

    col_map: dict[str, str] = {}
    for col in body.user_column_data:
        cid = col.column_id.upper()
        val = (col.string_value or "").strip()
        if cid and val:
            col_map[cid] = val
    name = col_map.get("FULL_NAME") or (body.name or "Google Lead")
    phone = col_map.get("PHONE_NUMBER") or (body.phone or "")
    campaign = body.campaign_id or None
    form_id = body.form_id or None
    try:
        res = await ingest_lead_and_enqueue(
            db,
            clinic_id=integ.clinic_id,
            name=name,
            phone=phone,
            source="google",
            consent_source="form",
            consent_proof=f"google:form:{form_id or campaign or 'lead'}",
            campaign=campaign,
            form_id=form_id,
            form_mappings=integ.form_mappings,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return res


@router.post("/hooks/{clinic_key}/lead", status_code=201)
async def website_lead_hook(
    clinic_key: str,
    request: Request,
    db: Db,
    x_webhook_secret: Annotated[str | None, Header()] = None,
) -> dict:
    hook = (
        await db.execute(
            select(WebhookEndpoint).where(
                WebhookEndpoint.clinic_key == clinic_key, WebhookEndpoint.active.is_(True)
            )
        )
    ).scalar_one_or_none()
    if hook is None or not verify_secret(x_webhook_secret, hook.secret_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook credentials")

    payload = await _read_bounded_json(request)
    for k, v in payload.items():
        if isinstance(v, str) and len(v) > 500:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, f"Field '{k[:40]}' exceeds max length"
            )

    mapping = hook.field_mapping or {}
    name = str(payload.get(mapping.get("name", "name")) or "").strip()[:160]
    phone = str(payload.get(mapping.get("phone", "phone")) or "").strip()[:24]
    city = payload.get(mapping.get("city", "city"))
    specialty = payload.get(mapping.get("specialty", "specialty"))
    campaign = payload.get(mapping.get("campaign", "campaign"))
    notes = payload.get(mapping.get("notes", "notes"))
    raw_proof = payload.get(mapping.get("consent_proof", "consent_proof"))
    consent_proof = str(raw_proof).strip()[:250] if raw_proof else f"website:{hook.clinic_key}"
    try:
        res = await ingest_lead_and_enqueue(
            db,
            clinic_id=hook.clinic_id,
            name=name,
            phone=phone,
            source="website",
            consent_source="form",
            consent_proof=consent_proof,
            city=str(city)[:120] if city else None,
            specialty=str(specialty)[:120] if specialty else None,
            campaign=str(campaign)[:160] if campaign else None,
            notes=str(notes)[:500] if notes else None,
            default_specialty=hook.default_specialty,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return res
