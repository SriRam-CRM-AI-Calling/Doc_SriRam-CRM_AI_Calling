import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password, require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_role
from app.models.clinic_setup import AgentTemplate
from app.models.identity import AuditLog, Clinic, Membership, User
from app.models.voice_calls import PhoneNumber
from app.services.templates import CALL_TYPES, seed_clinic_defaults

router = APIRouter(prefix="/owner", tags=["owner"])
Db = Annotated[AsyncSession, Depends(get_session)]


class ClinicBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str = Field(min_length=3, max_length=80)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 2:
            raise ValueError("Clinic name is too short")
        return stripped

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value: str) -> str:
        if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) is None:
            raise ValueError("Use lowercase letters, digits and hyphens")
        return value


class ClinicUpdate(BaseModel):
    enabled: bool


class AdminBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class TemplateUpdateBody(BaseModel):
    prompt_text: str = Field(min_length=10, max_length=8000)
    tools: list[str] = Field(default_factory=list, max_length=30)
    outcomes: list[str] = Field(default_factory=list, max_length=30)


class PhoneNumberBody(BaseModel):
    did: str = Field(min_length=8, max_length=32)
    clinic_id: str | None = Field(default=None, min_length=36, max_length=36)
    channels: int = Field(default=1, ge=1, le=100)
    inbound_enabled: bool = True
    outbound_enabled: bool = True


class PhoneNumberUpdateBody(BaseModel):
    clinic_id: str | None = Field(default=None, min_length=36, max_length=36)
    channels: int | None = Field(default=None, ge=1, le=100)
    inbound_enabled: bool | None = None
    outbound_enabled: bool | None = None
    active: bool | None = None


def clinic_json(clinic: Clinic) -> dict:
    return {"id": clinic.id, "name": clinic.name, "slug": clinic.slug,
            "enabled": clinic.enabled}


@router.get("/clinics")
async def list_clinics(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    rows = await db.execute(select(Clinic).order_by(Clinic.name).limit(200))
    return {"items": [clinic_json(item) for item in rows.scalars()]}


@router.post("/clinics", status_code=201, dependencies=[Depends(require_csrf)])
async def create_clinic(body: ClinicBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinic = Clinic(name=body.name, slug=body.slug)
    try:
        db.add(clinic)
        await db.flush()
        await seed_clinic_defaults(db, clinic.id)
        db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                        action="clinic_created", target_id=clinic.id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Clinic slug unavailable") from exc
    return clinic_json(clinic)


@router.patch("/clinics/{clinic_id}", dependencies=[Depends(require_csrf)])
async def set_clinic_enabled(clinic_id: str, body: ClinicUpdate,
                             identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    clinic.enabled = body.enabled
    db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                    action="clinic_enabled" if body.enabled else "clinic_disabled",
                    target_id=clinic.id))
    await db.commit()
    return clinic_json(clinic)


@router.post("/clinics/{clinic_id}/admins", status_code=201,
             dependencies=[Depends(require_csrf)])
async def create_admin(clinic_id: str, body: AdminBody,
                       identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    user = User(email=str(body.email).lower(),
                password_hash=await run_in_threadpool(hash_password, body.password))
    try:
        db.add(user)
        await db.flush()
        db.add(Membership(user_id=user.id, clinic_id=clinic.id, role="clinic_admin"))
        db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                        action="user_created", target_id=user.id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "User could not be created") from exc
    return {"id": user.id, "email": user.email, "role": "clinic_admin"}


@router.get("/clinics/{clinic_id}/templates")
async def list_clinic_templates(clinic_id: str, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    rows = (
        await db.execute(
            select(AgentTemplate)
            .where(AgentTemplate.clinic_id == clinic.id)
            .order_by(AgentTemplate.call_type, AgentTemplate.version.desc())
        )
    ).scalars()
    latest: dict[str, AgentTemplate] = {}
    for tpl in rows:
        if tpl.call_type not in latest:
            latest[tpl.call_type] = tpl
    return {
        "items": [
            {
                "id": latest[ct].id,
                "call_type": latest[ct].call_type,
                "version": latest[ct].version,
                "prompt_text": latest[ct].prompt_text,
                "tools": latest[ct].tools,
                "outcomes": latest[ct].outcomes,
            }
            for ct in CALL_TYPES
            if ct in latest
        ]
    }


@router.put("/clinics/{clinic_id}/templates/{call_type}", dependencies=[Depends(require_csrf)])
async def update_clinic_template(
    clinic_id: str,
    call_type: str,
    body: TemplateUpdateBody,
    identity: CurrentIdentity,
    db: Db,
) -> dict:
    require_role(identity, "platform_owner")
    if call_type not in CALL_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unsupported call_type")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    latest_version = await db.scalar(
        select(func.max(AgentTemplate.version)).where(
            AgentTemplate.clinic_id == clinic.id, AgentTemplate.call_type == call_type
        )
    )
    tpl = AgentTemplate(
        clinic_id=clinic.id,
        call_type=call_type,
        version=(latest_version or 0) + 1,
        prompt_text=body.prompt_text.strip(),
        tools=body.tools,
        outcomes=body.outcomes,
    )
    db.add(tpl)
    await db.flush()
    db.add(
        AuditLog(
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            action="template_updated",
            target_id=tpl.id,
        )
    )
    await db.commit()
    return {
        "id": tpl.id,
        "call_type": tpl.call_type,
        "version": tpl.version,
        "prompt_text": tpl.prompt_text,
        "tools": tpl.tools,
        "outcomes": tpl.outcomes,
    }


def _phone_json(num: PhoneNumber) -> dict:
    return {
        "id": num.id,
        "did": num.did,
        "clinic_id": num.clinic_id,
        "channels": num.channels,
        "inbound_enabled": num.inbound_enabled,
        "outbound_enabled": num.outbound_enabled,
        "active": num.active,
    }


@router.get("/phone-numbers")
async def list_phone_numbers(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    rows = (await db.execute(select(PhoneNumber).order_by(PhoneNumber.did))).scalars()
    return {"items": [_phone_json(n) for n in rows]}


@router.post("/phone-numbers", status_code=201, dependencies=[Depends(require_csrf)])
async def create_phone_number(body: PhoneNumberBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    if body.clinic_id is not None and await db.get(Clinic, body.clinic_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    num = PhoneNumber(
        did=body.did.strip(),
        clinic_id=body.clinic_id,
        channels=body.channels,
        inbound_enabled=body.inbound_enabled,
        outbound_enabled=body.outbound_enabled,
    )
    try:
        db.add(num)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "DID already exists") from exc
    return _phone_json(num)


@router.patch("/phone-numbers/{number_id}", dependencies=[Depends(require_csrf)])
async def update_phone_number(
    number_id: str, body: PhoneNumberUpdateBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "platform_owner")
    num = await db.get(PhoneNumber, number_id)
    if num is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Phone number not found")
    if body.clinic_id is not None:
        if await db.get(Clinic, body.clinic_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
        num.clinic_id = body.clinic_id
    if body.channels is not None:
        num.channels = body.channels
    if body.inbound_enabled is not None:
        num.inbound_enabled = body.inbound_enabled
    if body.outbound_enabled is not None:
        num.outbound_enabled = body.outbound_enabled
    if body.active is not None:
        num.active = body.active
    await db.commit()
    return _phone_json(num)
