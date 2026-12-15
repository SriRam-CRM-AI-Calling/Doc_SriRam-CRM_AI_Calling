import asyncio

import pytest
from app.api.ingestion import process_meta_webhook_payload
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.identity import Clinic, Membership, User
from app.models.queue import CallJob
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def m10_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm10.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def init_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic_a = Clinic(name="Smile Dental", slug="smile-dental")
            clinic_b = Clinic(name="Other Clinic", slug="other-clinic")
            admin_a = User(
                email="admin-a@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            admin_b = User(
                email="admin-b@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            db.add_all([clinic_a, clinic_b, admin_a, admin_b])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=admin_a.id, clinic_id=clinic_a.id, role="clinic_admin"),
                    Membership(user_id=admin_b.id, clinic_id=clinic_b.id, role="clinic_admin"),
                ]
            )
            await db.commit()

    asyncio.run(init_db())

    async def override_session():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        yield client, sessions
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def login(client: TestClient, email: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_website_webhook_auth_mapping_and_speed_to_lead(m10_env):
    client, sessions = m10_env
    login(client, "admin-a@testmail.dev", "admin-password-123")

    wh = client.post(
        "/api/clinic/integrations/webhooks",
        headers=csrf(client),
        json={
            "name": "Landing Page",
            "secret": "web-secret-1234",
            "field_mapping": {"name": "full_name", "phone": "mobile"},
            "default_specialty": "Dental",
        },
    )
    assert wh.status_code == 201, wh.text
    clinic_key = wh.json()["clinic_key"]

    listed = client.get("/api/clinic/integrations").json()
    assert "web-secret-1234" not in str(listed)

    # Wrong secret rejected
    assert (
        client.post(
            f"/api/hooks/{clinic_key}/lead",
            headers={"X-Webhook-Secret": "wrong-secret"},
            json={"full_name": "Ananya", "mobile": "9876543210"},
        ).status_code
        == 401
    )

    # Valid secret creates lead + enqueues CallJob
    ok = client.post(
        f"/api/hooks/{clinic_key}/lead",
        headers={"X-Webhook-Secret": "web-secret-1234"},
        json={"full_name": "Ananya", "mobile": "9876543210", "campaign": "LP-1"},
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["specialty"] == "Dental"

    async def job_count():
        async with sessions() as db:
            return await db.scalar(select(func.count()).select_from(CallJob))

    assert asyncio.run(job_count()) == 1


def test_meta_webhook_verify_and_leadgen_fetch(m10_env):
    client, _ = m10_env
    login(client, "admin-a@testmail.dev", "admin-password-123")

    meta = client.post(
        "/api/clinic/integrations/meta",
        headers=csrf(client),
        json={
            "page_id": "PAGE-123",
            "page_name": "Smile FB",
            "page_token": "EAA-secret-page-token-xyz",
            "verify_token": "meta-verify-ok",
            "form_mappings": {"FORM-9": {"specialty": "Implants"}},
        },
    )
    assert meta.status_code == 201
    assert "EAA-secret" not in str(client.get("/api/clinic/integrations").json())

    assert (
        client.get(
            "/api/hooks/meta/webhook?hub.mode=subscribe&hub.verify_token=bad&hub.challenge=123"
        ).status_code
        == 403
    )
    ok_verify = client.get(
        "/api/hooks/meta/webhook?hub.mode=subscribe&hub.verify_token=meta-verify-ok&hub.challenge=CHALLENGE_OK"
    )
    assert ok_verify.status_code == 200
    assert ok_verify.text == "CHALLENGE_OK"

    async def run_meta_fetch():
        async def fake_fetcher(token: str, leadgen_id: str) -> dict:
            assert token == "EAA-secret-page-token-xyz"
            assert leadgen_id == "LG-1"
            return {
                "campaign_name": "Implant-Dec",
                "field_data": [
                    {"name": "full_name", "values": ["Vikram Singh"]},
                    {"name": "phone_number", "values": ["9812345678"]},
                    {"name": "city", "values": ["Ranchi"]},
                ],
            }

        async with m10_env[1]() as db:
            cnt = await process_meta_webhook_payload(
                db,
                {
                    "entry": [
                        {
                            "id": "PAGE-123",
                            "changes": [
                                {
                                    "value": {
                                        "page_id": "PAGE-123",
                                        "leadgen_id": "LG-1",
                                        "form_id": "FORM-9",
                                        "ad_id": "AD-77",
                                    }
                                }
                            ],
                        }
                    ]
                },
                fetcher=fake_fetcher,
            )
            await db.commit()
            return cnt

    assert asyncio.run(run_meta_fetch()) == 1
    leads = client.get("/api/clinic/leads").json()["items"]
    assert leads[0]["source"] == "meta"
    assert leads[0]["specialty"] == "Implants"


def test_google_ads_webhook_and_source_report_isolation(m10_env):
    client, _ = m10_env
    login(client, "admin-a@testmail.dev", "admin-password-123")

    client.post(
        "/api/clinic/integrations/google",
        headers=csrf(client),
        json={
            "google_key": "google-secret-key-123",
            "form_mappings": {"CAMP-G1": {"specialty": "Ortho"}},
        },
    )

    assert (
        client.post(
            "/api/hooks/google/lead",
            json={"google_key": "wrong", "name": "X", "phone": "9876501234"},
        ).status_code
        == 401
    )

    res = client.post(
        "/api/hooks/google/lead",
        json={
            "google_key": "google-secret-key-123",
            "campaign_id": "CAMP-G1",
            "user_column_data": [
                {"column_id": "FULL_NAME", "string_value": "Meera Nair"},
                {"column_id": "PHONE_NUMBER", "string_value": "9876501234"},
            ],
        },
    )
    assert res.status_code == 201, res.text
    assert res.json()["specialty"] == "Ortho"

    rep = client.get("/api/clinic/reports/sources").json()["items"]
    assert len(rep) == 1
    assert rep[0]["source"] == "google"
    assert rep[0]["leads"] == 1

    # Clinic B sees empty report and integrations
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.get("/api/clinic/reports/sources").json()["items"] == []
    assert client.get("/api/clinic/integrations").json()["integrations"] == []
