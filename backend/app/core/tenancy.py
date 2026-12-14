from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ACCESS_COOKIE, jti_digest, read_token
from app.core.database import get_session
from app.models.identity import Clinic, Membership, RefreshSession, User


@dataclass(frozen=True)
class Identity:
    user: User
    clinic: Clinic | None
    role: str


async def current_identity(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> Identity:
    claims = read_token(request.cookies.get(ACCESS_COOKIE), "access")
    session = await db.get(RefreshSession, jti_digest(claims["jti"]))
    if (session is None or session.revoked_at is not None or
            session.user_id != claims["sub"] or session.clinic_id != claims.get("clinic_id")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    user = await db.get(User, claims["sub"])
    if user is None or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    clinic_id = claims.get("clinic_id")
    if clinic_id is None and user.is_platform_owner:
        return Identity(user, None, "platform_owner")
    if not isinstance(clinic_id, str):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    row = await db.execute(
        select(Membership, Clinic).join(Clinic, Membership.clinic_id == Clinic.id)
        .where(Membership.user_id == user.id, Membership.clinic_id == clinic_id)
    )
    membership_clinic = row.one_or_none()
    if membership_clinic is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    membership, clinic = membership_clinic
    if not clinic.enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Clinic is disabled")
    return Identity(user, clinic, membership.role)


CurrentIdentity = Annotated[Identity, Depends(current_identity)]


def require_role(identity: Identity, *roles: str) -> None:
    if identity.role not in roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not permitted")


def require_clinic(identity: Identity) -> Clinic:
    if identity.clinic is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Clinic context required")
    return identity.clinic
