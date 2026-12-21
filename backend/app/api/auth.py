from datetime import UTC, datetime, timedelta
import re
import secrets
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.auth import (
    DUMMY_HASH,
    REFRESH_COOKIE,
    REFRESH_TTL,
    clear_auth_cookies,
    hash_password,
    issue_token,
    jti_digest,
    login_fingerprint,
    new_jti,
    read_token,
    require_csrf,
    set_auth_cookies,
    verify_password,
)
from app.core.database import get_session
from app.core.config import settings
from app.core.crypto import encrypt_text, normalize_indian_phone
from app.core.tenancy import CurrentIdentity
from app.models.identity import AuditLog, Clinic, Membership, RefreshSession, User
from app.services.templates import seed_clinic_defaults

router = APIRouter(prefix="/auth", tags=["auth"])
Db = Annotated[AsyncSession, Depends(get_session)]


class LoginBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class SelectClinicBody(BaseModel):
    clinic_id: str = Field(min_length=36, max_length=36)


class RegisterBody(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    business_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    mobile: str = Field(min_length=10, max_length=16)


class GoogleAuthBody(BaseModel):
    credential: str = Field(min_length=20, max_length=8192)
    business_name: str | None = Field(default=None, min_length=2, max_length=160)


def clinic_slug(name: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "clinic"
    return f"{stem}-{uuid.uuid4().hex[:8]}"


async def grant_session(db: AsyncSession, response: Response, user: User,
                        clinic_id: str | None) -> None:
    jti = new_jti()
    db.add(RefreshSession(id=jti_digest(jti), user_id=user.id, clinic_id=clinic_id,
                          expires_at=datetime.now(UTC) + REFRESH_TTL))
    set_auth_cookies(response, issue_token(user.id, clinic_id, "access", jti),
                     issue_token(user.id, clinic_id, "refresh", jti))


def public_identity(user: User, clinic: Clinic | None, role: str) -> dict:
    return {"user": {"id": user.id, "email": user.email},
            "clinic": None if clinic is None else {"id": clinic.id, "name": clinic.name,
                                                   "slug": clinic.slug, "enabled": clinic.enabled},
            "role": role}


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response, db: Db) -> dict:
    fingerprint = login_fingerprint(str(body.email))
    recent_failures = await db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "login_failed", AuditLog.target_id == fingerprint,
        AuditLog.created_at >= datetime.now(UTC) - timedelta(minutes=15)))
    if recent_failures >= 5:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Try again later")
    user = (await db.execute(select(User).where(User.email == str(body.email).lower()))).scalar_one_or_none()
    valid_password = await run_in_threadpool(
        verify_password, body.password, user.password_hash if user else DUMMY_HASH
    )
    if user is None or not user.active or not valid_password:
        db.add(AuditLog(action="login_failed", target_id=fingerprint))
        await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    clinic = None
    role = "platform_owner"
    if not user.is_platform_owner:
        row = await db.execute(
            select(Clinic, Membership.role).join(Membership, Membership.clinic_id == Clinic.id)
            .where(Membership.user_id == user.id, Clinic.enabled.is_(True))
            .order_by(Clinic.created_at, Clinic.id).limit(1)
        )
        selected = row.one_or_none()
        if selected is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No active clinic membership")
        clinic, role = selected
    await grant_session(db, response, user, clinic.id if clinic else None)
    db.add(AuditLog(clinic_id=clinic.id if clinic else None, actor_user_id=user.id,
                    action="login", target_id=user.id))
    await db.commit()
    return public_identity(user, clinic, role)


@router.get("/me")
async def me(identity: CurrentIdentity) -> dict:
    return public_identity(identity.user, identity.clinic, identity.role)


@router.get("/config")
async def auth_config() -> dict:
    return {"google_client_id": settings.google_client_id}


async def create_workspace(db: AsyncSession, *, email: str, full_name: str,
                           business_name: str, password_hash: str,
                           phone: str | None = None) -> tuple[User, Clinic]:
    user = User(email=email.lower(), password_hash=password_hash,
                full_name_enc=encrypt_text(full_name),
                phone_enc=encrypt_text(phone) if phone else None)
    clinic = Clinic(name=business_name.strip(), slug=clinic_slug(business_name))
    db.add_all([user, clinic])
    await db.flush()
    db.add(Membership(user_id=user.id, clinic_id=clinic.id, role="clinic_admin"))
    await seed_clinic_defaults(db, clinic.id)
    db.add(AuditLog(clinic_id=clinic.id, actor_user_id=user.id,
                    action="workspace_registered", target_id=clinic.id))
    return user, clinic


async def establish_new_session(db: AsyncSession, response: Response,
                                user: User, clinic: Clinic) -> dict:
    await grant_session(db, response, user, clinic.id)
    await db.commit()
    return public_identity(user, clinic, "clinic_admin")


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(body: RegisterBody, response: Response, db: Db) -> dict:
    email = str(body.email).lower()
    if (await db.execute(select(User.id).where(User.email == email))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    try:
        phone = normalize_indian_phone(body.mobile)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Enter a valid 10-digit Indian mobile number") from exc
    password_hash = await run_in_threadpool(hash_password, body.password)
    try:
        user, clinic = await create_workspace(db, email=email, full_name=body.full_name.strip(),
                                              business_name=body.business_name,
                                              password_hash=password_hash, phone=phone)
        return await establish_new_session(db, response, user, clinic)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Could not create this workspace") from exc


@router.post("/google")
async def google_auth(body: GoogleAuthBody, response: Response, db: Db) -> dict:
    if not settings.google_client_id:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Google sign-in is not configured yet")
    try:
        from google.auth.transport.requests import Request as GoogleRequest
        from google.oauth2 import id_token
        claims = await run_in_threadpool(
            id_token.verify_oauth2_token, body.credential, GoogleRequest(), settings.google_client_id
        )
    except Exception as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Google sign-in could not be verified") from exc
    email = str(claims.get("email", "")).lower()
    if not email or claims.get("email_verified") is not True:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Google email must be verified")
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is not None:
        if not user.active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled")
        clinic = None
        role = "platform_owner"
        if not user.is_platform_owner:
            row = await db.execute(select(Clinic, Membership.role).join(
                Membership, Membership.clinic_id == Clinic.id).where(
                Membership.user_id == user.id, Clinic.enabled.is_(True)).limit(1))
            selected = row.one_or_none()
            if selected is None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "No active clinic membership")
            clinic, role = selected
        await grant_session(db, response, user, clinic.id if clinic else None)
        await db.commit()
        return public_identity(user, clinic, role)
    if not body.business_name:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "No account found. Choose Create account and enter your clinic name.")
    name = str(claims.get("name") or email.split("@", 1)[0])[:120]
    user, clinic = await create_workspace(
        db, email=email, full_name=name, business_name=body.business_name,
        password_hash=await run_in_threadpool(hash_password, secrets.token_urlsafe(48)))
    return await establish_new_session(db, response, user, clinic)


@router.post("/refresh", dependencies=[Depends(require_csrf)])
async def refresh(request: Request, response: Response, db: Db) -> dict:
    claims = read_token(request.cookies.get(REFRESH_COOKIE), "refresh")
    row = await db.execute(select(RefreshSession).where(
        RefreshSession.id == jti_digest(claims["jti"])).with_for_update())
    session = row.scalar_one_or_none()
    if session is None or session.revoked_at is not None or session.user_id != claims["sub"]:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    expires_at = session.expires_at.replace(tzinfo=UTC) if session.expires_at.tzinfo is None else session.expires_at
    if expires_at <= datetime.now(UTC) or session.clinic_id != claims.get("clinic_id"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    user = await db.get(User, session.user_id)
    if user is None or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    clinic = await db.get(Clinic, session.clinic_id) if session.clinic_id else None
    if clinic is not None:
        member = (await db.execute(select(Membership).where(
            Membership.user_id == user.id, Membership.clinic_id == clinic.id))).scalar_one_or_none()
        if not clinic.enabled or member is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
        role = member.role
    elif user.is_platform_owner:
        role = "platform_owner"
    else:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    session.revoked_at = datetime.now(UTC)
    await grant_session(db, response, user, session.clinic_id)
    await db.commit()
    return public_identity(user, clinic, role)


@router.post("/logout", status_code=204, dependencies=[Depends(require_csrf)])
async def logout(request: Request, response: Response, db: Db) -> None:
    try:
        claims = read_token(request.cookies.get(REFRESH_COOKIE), "refresh")
    except HTTPException:
        claims = None
    if claims:
        session = await db.get(RefreshSession, jti_digest(claims["jti"]))
        if session and session.user_id == claims["sub"]:
            session.revoked_at = datetime.now(UTC)
            db.add(AuditLog(clinic_id=session.clinic_id, actor_user_id=session.user_id,
                            action="logout", target_id=session.user_id))
            await db.commit()
    clear_auth_cookies(response)


@router.post("/select-clinic", dependencies=[Depends(require_csrf)])
async def select_clinic(body: SelectClinicBody, identity: CurrentIdentity,
                        request: Request, response: Response, db: Db) -> dict:
    row = await db.execute(select(Membership, Clinic).join(Clinic).where(
        Membership.user_id == identity.user.id, Membership.clinic_id == body.clinic_id,
        Clinic.enabled.is_(True)))
    selected = row.one_or_none()
    if selected is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    member, clinic = selected
    try:
        old = read_token(request.cookies.get(REFRESH_COOKIE), "refresh")
    except HTTPException:
        old = None
    if old and old["sub"] == identity.user.id:
        old_session = await db.get(RefreshSession, jti_digest(old["jti"]))
        if old_session:
            old_session.revoked_at = datetime.now(UTC)
    await grant_session(db, response, identity.user, clinic.id)
    db.add(AuditLog(clinic_id=clinic.id, actor_user_id=identity.user.id,
                    action="clinic_selected", target_id=clinic.id))
    await db.commit()
    return public_identity(identity.user, clinic, member.role)
