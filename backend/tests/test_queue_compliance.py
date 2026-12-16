import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.identity import Clinic, Membership, User
from app.models.queue import CallJob
from app.models.voice_calls import Call
from app.services.post_call import process_call_end
from app.services.queue_compliance import (
    is_inside_calling_window,
    next_window_start,
    process_queue_batch,
)
from app.services.templates import default_clinic_settings, seed_clinic_defaults
from app.services.voice_calls import save_call_transcript
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def m9_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm9.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def init_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic_a = Clinic(name="Smile Dental", slug="smile-dental")
            clinic_b = Clinic(name="Other Clinic", slug="other-clinic")
            owner = User(
                email="owner@testmail.dev",
                password_hash=hash_password("owner-password-123"),
                is_platform_owner=True,
            )
            admin_a = User(
                email="admin-a@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            admin_b = User(
                email="admin-b@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            db.add_all([clinic_a, clinic_b, owner, admin_a, admin_b])
            await db.flush()
            await seed_clinic_defaults(db, clinic_a.id)
            from app.models.billing import Wallet

            db.add(Wallet(clinic_id=clinic_a.id, balance_paise=100_000))
            db.add_all(
                [
                    Membership(user_id=admin_a.id, clinic_id=clinic_a.id, role="clinic_admin"),
                    Membership(user_id=admin_b.id, clinic_id=clinic_b.id, role="clinic_admin"),
                ]
            )
            await db.commit()
            return {"clinic_a": clinic_a.id}

    ids = asyncio.run(init_db())

    async def override_session():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        yield client, sessions, ids
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def login(client: TestClient, email: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_calling_window_calculation():
    cfg = default_clinic_settings()  # 09:00 - 20:00 IST (03:30 - 14:30 UTC)
    inside = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)  # 11:30 IST
    outside_night = datetime(2026, 12, 15, 16, 0, tzinfo=UTC)  # 21:30 IST
    assert is_inside_calling_window(cfg, inside) is True
    assert is_inside_calling_window(cfg, outside_night) is False
    nxt = next_window_start(cfg, outside_night)
    assert nxt == datetime(2026, 12, 16, 3, 30, tzinfo=UTC)  # Next day 09:00 IST


def test_campaign_lifecycle_window_deferral_retries_and_auto_dnd(m9_env):
    client, sessions, ids = m9_env
    login(client, "owner@testmail.dev", "owner-password-123")
    client.post(
        "/api/owner/phone-numbers",
        headers=csrf(client),
        json={"did": "+919484950416", "clinic_id": ids["clinic_a"], "channels": 5},
    )

    login(client, "admin-a@testmail.dev", "admin-password-123")
    l1 = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Lead One",
            "phone": "9876543210",
            "specialty": "Dental",
            "consent_source": "form",
            "consent_proof": "form-lead-1",
        },
    ).json()
    client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Lead Two",
            "phone": "9811122233",
            "specialty": "Dental",
            "consent_source": "form",
            "consent_proof": "form-lead-2",
        },
    )

    # Add Lead Two to DND
    assert (
        client.post(
            "/api/clinic/dnd",
            headers=csrf(client),
            json={"phone": "9811122233", "reason": "User opted out"},
        ).status_code
        == 201
    )

    camp = client.post(
        "/api/clinic/campaigns",
        headers=csrf(client),
        json={"name": "Dental Drive", "specialty": "Dental"},
    )
    assert camp.status_code == 201
    cid = camp.json()["id"]
    assert camp.json()["total_count"] == 2

    started = client.post(f"/api/clinic/campaigns/{cid}/start", headers=csrf(client))
    assert started.status_code == 200
    assert started.json()["status"] == "running"

    # Outside window (21:30 IST = 16:00 UTC) defers Lead One, cancels Lead Two (DND)
    now_utc = datetime.now(UTC)
    outside_now = now_utc.replace(hour=16, minute=0, second=0, microsecond=0)
    if outside_now <= now_utc:
        outside_now += timedelta(days=1)

    async def run_outside_then_inside():
        async with sessions() as db:
            res_out = await process_queue_batch(db, now_utc=outside_now)
            assert res_out["dialed"] == 0
            assert res_out["cancelled"] == 1
            assert res_out["deferred"] == 1
            await db.commit()

        # Next day 10:00 IST (04:30 UTC), run with busy -> retries +30m
        inside_now = outside_now + timedelta(hours=12, minutes=30)

        async def dial_busy(_job, _phone):
            return "busy"

        async with sessions() as db:
            res_in = await process_queue_batch(db, now_utc=inside_now, dial_fn=dial_busy)
            assert res_in["dialed"] == 1
            job = (
                await db.execute(select(CallJob).where(CallJob.lead_id == l1["id"]))
            ).scalar_one()
            assert job.status == "pending"
            assert job.attempts == 1
            assert job.run_after.replace(tzinfo=UTC) == inside_now + timedelta(minutes=30)

            # Call mat karo auto-adds to DND
            c = Call(
                clinic_id=ids["clinic_a"],
                lead_id=l1["id"],
                patient_id=l1["patient_id"],
                direction="outbound",
                call_type="new_lead",
                status="completed",
            )
            db.add(c)
            await db.flush()
            save_call_transcript(c, [{"speaker": "patient", "text": "Mujhe dobara call mat karo"}])
            await process_call_end(db, call_id=c.id)
            await db.commit()

    asyncio.run(run_outside_then_inside())

    # Lead One should now be in DND list
    dnd_phones = {d["phone"] for d in client.get("/api/clinic/dnd").json()["items"]}
    assert "+919876543210" in dnd_phones

    # Cross-clinic 404
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.post(f"/api/clinic/campaigns/{cid}/pause", headers=csrf(client)).status_code == 404
