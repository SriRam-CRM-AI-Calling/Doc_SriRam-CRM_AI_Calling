"""Idempotent M1 demo seed. Passwords are supplied only through process environment."""

import asyncio
import os

from pydantic import EmailStr, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password
from app.core.database import SessionFactory
from app.models.identity import AuditLog, Clinic, Membership, User
from app.services.templates import seed_clinic_defaults

DEMO_SLUG = "demo-dental-clinic-ranchi"
DEMO_NAME = "Demo Dental Clinic, Ranchi"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required for seed")
    return value


def credentials() -> list[tuple[str, str, str]]:
    entries = []
    for label, role in [("OWNER", "platform_owner"), ("ADMIN", "clinic_admin"),
                        ("RECEPTIONIST", "receptionist")]:
        email = str(TypeAdapter(EmailStr).validate_python(required(f"SEED_{label}_EMAIL"))).lower()
        password = required(f"SEED_{label}_PASSWORD")
        if len(password) < 12 or len(password) > 128:
            raise RuntimeError(f"SEED_{label}_PASSWORD must be 12-128 characters")
        entries.append((email, password, role))
    if len({email for email, _, _ in entries}) != len(entries):
        raise RuntimeError("Seed email addresses must differ")
    return entries


async def seed(db: AsyncSession, entries: list[tuple[str, str, str]]) -> None:
    clinic = (await db.execute(select(Clinic).where(Clinic.slug == DEMO_SLUG))).scalar_one_or_none()
    if clinic is None:
        clinic = Clinic(name=DEMO_NAME, slug=DEMO_SLUG)
        db.add(clinic)
        await db.flush()
    await seed_clinic_defaults(db, clinic.id)
    owner_id = None
    for email, password, role in entries:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        created = user is None
        if user is None:
            user = User(email=email, password_hash=hash_password(password),
                        is_platform_owner=role == "platform_owner")
            db.add(user)
            await db.flush()
        elif user.is_platform_owner != (role == "platform_owner"):
            raise RuntimeError("Seed email already belongs to a different account role")
        if role == "platform_owner":
            owner_id = user.id
            if created:
                db.add(AuditLog(actor_user_id=user.id, action="user_created", target_id=user.id))
            continue
        member = (await db.execute(select(Membership).where(
            Membership.user_id == user.id, Membership.clinic_id == clinic.id))).scalar_one_or_none()
        if member is None:
            other = (await db.execute(select(Membership.id).where(
                Membership.user_id == user.id))).first()
            if other:
                raise RuntimeError("Seed email belongs to another clinic")
            db.add(Membership(user_id=user.id, clinic_id=clinic.id, role=role))
        elif member.role != role:
            raise RuntimeError("Existing seed user has a different role")
        if created:
            db.add(AuditLog(clinic_id=clinic.id, actor_user_id=owner_id,
                            action="user_created", target_id=user.id))
    await db.commit()


async def main() -> None:
    entries = credentials()
    async with SessionFactory() as db:
        await seed(db, entries)
    print("M1 demo seed completed")


if __name__ == "__main__":
    asyncio.run(main())
