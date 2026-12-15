import asyncio
from datetime import UTC, datetime, timedelta

from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.identity import Clinic, Membership, User
from app.models.voice_calls import Call, PhoneNumber
from app.services.platform_api import (
    apply_tier_and_flags,
    enqueue_outbound_event,
    export_call_to_sheet,
    process_outbound_webhooks,
    sign_webhook_payload,
)
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def _setup_db(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            ca = Clinic(name="Clinic A", slug="clinic-a")
            cb = Clinic(name="Clinic B", slug="clinic-b")
            owner = User(
                email="owner@testmail.dev",
                password_hash=hash_password("password-12345"),
                is_platform_owner=True,
            )
            ua = User(email="admin-a@testmail.dev", password_hash=hash_password("password-12345"))
            ub = User(email="admin-b@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([ca, cb, owner, ua, ub])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=ua.id, clinic_id=ca.id, role="clinic_admin"),
                    Membership(user_id=ub.id, clinic_id=cb.id, role="clinic_admin"),
                ]
            )
            db.add(
                PhoneNumber(
                    clinic_id=ca.id,
                    did="+912240004444",
                    channels=2,
                    active=True,
                    outbound_enabled=True,
                )
            )
            db.add(Wallet(clinic_id=ca.id, balance_paise=100_000))
            await db.commit()
            return ca.id, cb.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_tier_presets_api_keys_public_v1_and_isolation(tmp_path):
    engine, sessions, (ca_id, _cb_id) = _setup_db(tmp_path, "m15_api.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        # Owner sets Clinic A to api_only tier
        with TestClient(app) as client_o:
            headers_o = _login(client_o, "owner@testmail.dev")
            tier = client_o.put(
                f"/api/owner/clinics/{ca_id}/tier",
                json={"tier_preset": "api_only"},
                headers=headers_o,
            )
            assert tier.status_code == 200
            flags = tier.json()["feature_flags"]
            assert flags["public_api"] is True
            assert flags["crm_ui"] is False

        # Clinic A & Clinic B create API keys
        with TestClient(app) as client_a:
            headers_a = _login(client_a, "admin-a@testmail.dev")
            k_a = client_a.post(
                "/api/clinic/api-keys", json={"name": "ERP Key"}, headers=headers_a
            )
            assert k_a.status_code == 201
            key_a_id = k_a.json()["id"]
            raw_key_a = k_a.json()["api_key"]
            listed = client_a.get("/api/clinic/api-keys")
            assert raw_key_a not in str(listed.json())

        with TestClient(app) as client_b:
            headers_b = _login(client_b, "admin-b@testmail.dev")
            k_b = client_b.post(
                "/api/clinic/api-keys", json={"name": "B Key"}, headers=headers_b
            )
            raw_key_b = k_b.json()["api_key"]

        # Public API v1 calls
        with TestClient(app) as pub:
            assert pub.post("/api/v1/leads", json={"name": "Asha", "phone": "9876543210"}).status_code == 401
            l_res = pub.post(
                "/api/v1/leads",
                json={"name": "Asha", "phone": "9876543210", "specialty": "Dental"},
                headers={"X-API-Key": raw_key_a},
            )
            assert l_res.status_code == 201
            # Missing explicit consent proof & no stored consent -> 422
            no_consent = pub.post(
                "/api/v1/calls",
                json={"name": "NoConsent", "phone": "9876543299"},
                headers={"Authorization": f"Bearer {raw_key_a}"},
            )
            assert no_consent.status_code == 422

            c_res = pub.post(
                "/api/v1/calls",
                json={
                    "name": "Asha",
                    "phone": "9876543210",
                    "consent_source": "form",
                    "consent_proof": "erp-consent-ref-001",
                    "consent_at": "2026-12-15T10:00:00+00:00",
                },
                headers={"Authorization": f"Bearer {raw_key_a}"},
            )
            assert c_res.status_code == 201
            assert c_res.json()["queued"] is True and c_res.json()["dialed"] is False
            call_id = c_res.json()["call_id"]

            g_a = pub.get(f"/api/v1/calls/{call_id}", headers={"X-API-Key": raw_key_a})
            assert g_a.status_code == 200 and g_a.json()["call_id"] == call_id
            # Cross-clinic isolation: Clinic B key gets 404 on Clinic A's call
            g_b = pub.get(f"/api/v1/calls/{call_id}", headers={"X-API-Key": raw_key_b})
            assert g_b.status_code == 404

        # Revoke key_a -> 401
        with TestClient(app) as client_a:
            headers_a = _login(client_a, "admin-a@testmail.dev")
            assert client_a.delete(f"/api/clinic/api-keys/{key_a_id}", headers=headers_a).status_code == 204
            assert (
                client_a.post(
                    "/api/v1/leads",
                    json={"name": "Asha", "phone": "9876543210"},
                    headers={"X-API-Key": raw_key_a},
                ).status_code
                == 401
            )
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_outbound_webhooks_hmac_retries_and_sheets_export(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    engine, sessions, (ca_id, _cb_id) = _setup_db(tmp_path, "m15_hooks.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        with TestClient(app) as client_a:
            headers_a = _login(client_a, "admin-a@testmail.dev")
            wh = client_a.post(
                "/api/clinic/outbound-webhooks",
                json={
                    "url": "https://webhook.example.com/events",
                    "secret": "wh-secret-12345",
                    "events": ["call.completed"],
                },
                headers=headers_a,
            )
            assert wh.status_code == 201
            assert "wh-secret-12345" not in str(client_a.get("/api/clinic/outbound-webhooks").json())

            sh = client_a.put(
                "/api/clinic/sheets",
                json={
                    "spreadsheet_id": "sheet-123",
                    "sheet_name": "Calls",
                    "service_account_json": '{"client_email":"svc@example.com","private_key":"test-key"}',
                    "active": True,
                },
                headers=headers_a,
            )
            assert sh.status_code == 200
            assert "svc@example.com" not in str(client_a.get("/api/clinic/sheets").json())

        async def verify_hooks_and_sheets():
            async with sessions() as db:
                await apply_tier_and_flags(db, clinic_id=ca_id, tier_preset="ads_sheet")
                queued = await enqueue_outbound_event(
                    db,
                    clinic_id=ca_id,
                    event_type="call.completed",
                    payload={"call_id": "c-1", "outcome": "booked"},
                )
                assert queued == 1
                await db.commit()

                async def fail_post(_url, _body, _headers):
                    return 500, "err"

                now = datetime.now(UTC)
                r1 = await process_outbound_webhooks(db, now_utc=now, post_fn=fail_post)
                assert r1["retried"] == 1
                await db.commit()

                captured = {}

                async def ok_post(url, body, headers):
                    captured["url"] = url
                    captured["body"] = body
                    captured["headers"] = headers
                    return 200, "ok"

                r2 = await process_outbound_webhooks(
                    db, now_utc=now + timedelta(seconds=60), post_fn=ok_post
                )
                assert r2["delivered"] == 1
                assert captured["headers"]["X-DocCRM-Signature"] == sign_webhook_payload(
                    "wh-secret-12345", captured["body"]
                )

                # Sheets export
                call = Call(
                    clinic_id=ca_id,
                    direction="outbound",
                    call_type="new_lead",
                    status="completed",
                    duration_sec=30,
                    outcome="booked",
                )
                db.add(call)
                await db.flush()
                appended_rows = []

                async def fake_append(spreadsheet_id, sheet_name, creds, row):
                    appended_rows.append((spreadsheet_id, sheet_name, creds["client_email"], row))
                    return True

                ok = await export_call_to_sheet(
                    db, call=call, summary_text="Booked 10 AM", append_fn=fake_append
                )
                assert ok is True
                assert appended_rows[0][0] == "sheet-123"
                assert appended_rows[0][3][0] == call.id

        asyncio.run(verify_hooks_and_sheets())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
