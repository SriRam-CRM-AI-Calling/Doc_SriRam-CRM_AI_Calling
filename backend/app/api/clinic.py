from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password, require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.identity import AuditLog, Membership, User

router = APIRouter(prefix="/clinic", tags=["clinic"])
Db = Annotated[AsyncSession, Depends(get_session)]
ClinicRole = Literal["clinic_admin", "receptionist", "doctor"]


class UserBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    role: ClinicRole


class RoleBody(BaseModel):
    role: ClinicRole


def member_json(user: User, member: Membership) -> dict:
    return {"id": user.id, "email": user.email, "role": member.role}


@router.get("/users")
async def list_users(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    rows = await db.execute(select(User, Membership).join(Membership).where(
        Membership.clinic_id == clinic.id).order_by(User.email).limit(200))
    return {"items": [member_json(user, member) for user, member in rows]}


@router.get("/users/{user_id}")
async def get_user(user_id: str, identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    if identity.role != "clinic_admin" and identity.user.id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    row = await db.execute(select(User, Membership).join(Membership).where(
        User.id == user_id, Membership.clinic_id == clinic.id))
    selected = row.one_or_none()
    if selected is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return member_json(*selected)


@router.post("/users", status_code=201, dependencies=[Depends(require_csrf)])
async def create_user(body: UserBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    user = User(email=str(body.email).lower(),
                password_hash=await run_in_threadpool(hash_password, body.password))
    try:
        db.add(user)
        await db.flush()
        member = Membership(user_id=user.id, clinic_id=clinic.id, role=body.role)
        db.add(member)
        db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                        action="user_created", target_id=user.id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "User could not be created") from exc
    return member_json(user, member)


@router.patch("/users/{user_id}", dependencies=[Depends(require_csrf)])
async def change_role(user_id: str, body: RoleBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    row = await db.execute(select(User, Membership).join(Membership).where(
        User.id == user_id, Membership.clinic_id == clinic.id))
    selected = row.one_or_none()
    if selected is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    user, member = selected
    if member.role == "clinic_admin" and body.role != "clinic_admin":
        count = await db.scalar(select(func.count()).select_from(Membership).where(
            Membership.clinic_id == clinic.id, Membership.role == "clinic_admin"))
        if count <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "Clinic needs an admin")
    member.role = body.role
    db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                    action="role_changed", target_id=user.id))
    await db.commit()
    return member_json(user, member)
