import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password, require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_role
from app.models.identity import AuditLog, Clinic, Membership, User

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
