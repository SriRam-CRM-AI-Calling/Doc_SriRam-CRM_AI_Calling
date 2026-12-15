import asyncio
from datetime import UTC, datetime

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import ClinicSettings
from app.models.identity import Clinic, Membership, User
from app.models.queue import CallJob
from app.models.voice_calls import PhoneNumber
from app.services.crm import upsert_patient_and_lead
from app.services.queue_compliance import process_queue_batch
from app.services.templates import default_clinic_settings
from app.services.voice_calls import AdmissionError, admit_outbound_call, hook_signature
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
            cfg = default_clinic_settings()
            cfg["calling_window_start"] = "00:00"
            cfg["calling_window_end"] = "23:59"
            db.add(ClinicSettings(clinic_id=ca.id, version=1, settings_json=cfg))
            db.add(
                PhoneNumber(
                    clinic_id=ca.id,
                    did="+912240003333",
                    channels=2,
                    active=True,
                    outbound_enabled=True,
                )
            )
            p1, l1, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="Asha",
                phone="+919876543210",
                source="form",
                consent_source="form",
            )
            await db.commit()
            return ca.id, cb.id, p1.id, l1.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_wallet_credit_call_billing_idempotent_and_cost_report(tmp_path):
    engine, sessions, (ca_id, _cb_id, p1_id, l1_id) = _setup_db(tmp_path, "billing.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        # Clinic admin cannot access owner billing routes
        with TestClient(app) as client_a:
            headers_a = _login(client_a, "admin-a@testmail.dev")
            assert client_a.get("/api/owner/wallets").status_code == 403
            assert (
                client_a.post(
                    f"/api/owner/clinics/{ca_id}/wallet/credit",
                    json={"amount_paise": 1000, "note": "Hack"},
                    headers=headers_a,
                ).status_code
                == 403
            )

        # Owner credits Clinic A idempotently
        with TestClient(app) as client_o:
            headers_o = _login(client_o, "owner@testmail.dev")
            c1 = client_o.post(
                f"/api/owner/clinics/{ca_id}/wallet/credit",
                json={"amount_paise": 10000, "note": "Initial topup", "idempotency_key": "topup-1"},
                headers=headers_o,
            )
            assert c1.status_code == 200 and c1.json()["balance_paise"] == 10000
            c2 = client_o.post(
                f"/api/owner/clinics/{ca_id}/wallet/credit",
                json={"amount_paise": 10000, "note": "Initial topup", "idempotency_key": "topup-1"},
                headers=headers_o,
            )
            assert c2.status_code == 200
            assert c2.json()["created"] is False
            assert c2.json()["balance_paise"] == 10000

        # Admit an outbound call and complete it via webhook (40s -> 600p billed, 240p cost)
        async def create_call():
            async with sessions() as db:
                call = await admit_outbound_call(
                    db, clinic_id=ca_id, lead_id=l1_id, patient_id=p1_id, call_type="new_lead"
                )
                await db.commit()
                return call.id

        call_id = asyncio.run(create_call())
        sig = hook_signature(call_id)
        with TestClient(app) as client_wh:
            wh1 = client_wh.post(
                f"/api/voicelink/webhook?hook_key={sig}",
                json={"call_id": call_id, "status": "completed", "duration_sec": 40},
            )
            assert wh1.status_code == 200
            wh2 = client_wh.post(
                f"/api/voicelink/webhook?hook_key={sig}",
                json={"call_id": call_id, "status": "completed", "duration_sec": 40},
            )
            assert wh2.status_code == 200

        # Clinic A sees 9400p balance, ledger, and usage; Clinic B sees 0 and empty ledger
        with TestClient(app) as client_a:
            _login(client_a, "admin-a@testmail.dev")
            w_a = client_a.get("/api/clinic/wallet")
            assert w_a.status_code == 200
            body_a = w_a.json()
            assert body_a["balance_paise"] == 9400
            assert body_a["low_balance"] is True
            assert len(body_a["ledger"]) == 2
            assert body_a["usage_by_day"][0]["billed_paise"] == 600

        with TestClient(app) as client_b:
            _login(client_b, "admin-b@testmail.dev")
            w_b = client_b.get("/api/clinic/wallet")
            assert w_b.status_code == 200
            assert w_b.json()["balance_paise"] == 0
            assert w_b.json()["ledger"] == []

        with TestClient(app) as client_o:
            _login(client_o, "owner@testmail.dev")
            rep = client_o.get("/api/owner/cost-report")
            assert rep.status_code == 200
            totals = rep.json()["totals"]
            assert totals["clinic_billed_paise"] == 600
            assert totals["provider_cost_paise"] == 240
            assert totals["margin_paise"] == 360
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_zero_balance_stops_new_calls(tmp_path):
    engine, sessions, (ca_id, _cb_id, p1_id, l1_id) = _setup_db(tmp_path, "billing_zero.db")

    async def check_zero():
        async with sessions() as db:
            db.add(Wallet(clinic_id=ca_id, balance_paise=0))
            job = CallJob(
                clinic_id=ca_id,
                lead_id=l1_id,
                patient_id=p1_id,
                job_type="new_lead",
                run_after=datetime.now(UTC),
            )
            db.add(job)
            await db.commit()

            with pytest.raises(AdmissionError, match="wallet"):
                await admit_outbound_call(
                    db, clinic_id=ca_id, lead_id=l1_id, patient_id=p1_id, call_type="new_lead"
                )

            summary = await process_queue_batch(db, now_utc=datetime.now(UTC), limit=5)
            await db.commit()
            assert summary["deferred"] == 1
            await db.refresh(job)
            assert job.last_error == "insufficient_wallet"

    try:
        asyncio.run(check_zero())
    finally:
        asyncio.run(engine.dispose())
