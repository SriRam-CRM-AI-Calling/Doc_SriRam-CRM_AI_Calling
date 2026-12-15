import asyncio
from datetime import UTC, datetime

from app.core.auth import hash_password
from app.core.config import settings
from app.core.crypto import decrypt_text
from app.core.database import get_session
from app.core.rate_limit import rate_limiter
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.crm import Note, Patient
from app.models.identity import AuditLog, Clinic, Membership, User
from app.models.queue import CallJob
from app.models.voice_calls import Call, PhoneNumber
from app.services.crm import upsert_patient_and_lead
from app.services.voice_calls import admit_outbound_call
from fastapi.testclient import TestClient
from sqlalchemy import select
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
            ua = User(email="admin-a@testmail.dev", password_hash=hash_password("password-12345"))
            ub = User(email="admin-b@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([ca, cb, ua, ub])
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
                    did="+912240005555",
                    channels=5,
                    active=True,
                    outbound_enabled=True,
                )
            )
            db.add(Wallet(clinic_id=ca.id, balance_paise=100_000))
            p1, l1, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="Priya",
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


def test_rate_limit_cors_dpdp_delete_and_cross_clinic_isolation(tmp_path):
    engine, sessions, (ca_id, _cb_id, p1_id, l1_id) = _setup_db(tmp_path, "m16_sec.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    orig_limit = settings.rate_limit_login_per_min
    rate_limiter.reset()
    try:
        # CORS check
        with TestClient(app) as c_cors:
            ok_cors = c_cors.options(
                "/api/health",
                headers={
                    "Origin": "https://clinicapp.bsgdigitalmedia.com",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert ok_cors.headers.get("access-control-allow-origin") == "https://clinicapp.bsgdigitalmedia.com"
            bad_cors = c_cors.options(
                "/api/health",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert bad_cors.headers.get("access-control-allow-origin") is None

        # Seed a note, call, and pending job for Patient p1
        async def seed_pii():
            async with sessions() as db:
                db.add(Note(clinic_id=ca_id, patient_id=p1_id, lead_id=l1_id, content_enc="secret"))
                call = Call(
                    clinic_id=ca_id,
                    patient_id=p1_id,
                    lead_id=l1_id,
                    direction="outbound",
                    call_type="new_lead",
                    status="completed",
                    transcript_enc="enc-transcript",
                    summary_enc="enc-summary",
                )
                job = CallJob(
                    clinic_id=ca_id,
                    patient_id=p1_id,
                    lead_id=l1_id,
                    job_type="new_lead",
                    run_after=datetime.now(UTC),
                )
                db.add_all([call, job])
                await db.commit()
                return call.id, job.id

        call_id, job_id = asyncio.run(seed_pii())

        # Cross-clinic isolation audit: Clinic B gets 404 on Clinic A's patient, lead, call, delete-request
        with TestClient(app) as client_b:
            headers_b = _login(client_b, "admin-b@testmail.dev")
            assert client_b.get(f"/api/clinic/leads/{l1_id}").status_code == 404
            assert client_b.get(f"/api/clinic/patients/{p1_id}").status_code == 404
            assert client_b.get(f"/api/clinic/calls/{call_id}").status_code == 404
            assert (
                client_b.post(
                    f"/api/clinic/patients/{p1_id}/delete-request", headers=headers_b
                ).status_code
                == 404
            )

        # DPDP delete-request by Clinic A admin
        with TestClient(app) as client_a:
            headers_a = _login(client_a, "admin-a@testmail.dev")
            del_res = client_a.post(
                f"/api/clinic/patients/{p1_id}/delete-request", headers=headers_a
            )
            assert del_res.status_code == 200
            assert del_res.json()["status"] == "anonymized"

        async def verify_anonymized():
            async with sessions() as db:
                p = await db.get(Patient, p1_id)
                assert p is not None and decrypt_text(p.name_enc) == "Deleted Patient"
                assert p.opted_out is True and p.dnd is True
                c = await db.get(Call, call_id)
                assert c is not None and c.transcript_enc is None and c.summary_enc is None
                j = await db.get(CallJob, job_id)
                assert j is not None and j.status == "cancelled"
                audit = (
                    await db.execute(
                        select(AuditLog).where(
                            AuditLog.clinic_id == ca_id,
                            AuditLog.action == "patient_delete_request",
                            AuditLog.target_id == p1_id,
                        )
                    )
                ).scalar_one_or_none()
                assert audit is not None

        asyncio.run(verify_anonymized())

        # Login rate limiter check (429 after threshold)
        settings.rate_limit_login_per_min = 3
        rate_limiter.reset()
        with TestClient(app) as c_rl:
            for _ in range(3):
                r = c_rl.post(
                    "/api/auth/login",
                    json={"email": "nobody@testmail.dev", "password": "wrong-password-123"},
                )
                assert r.status_code == 401
            blocked = c_rl.post(
                "/api/auth/login",
                json={"email": "nobody@testmail.dev", "password": "wrong-password-123"},
            )
            assert blocked.status_code == 429
    finally:
        settings.rate_limit_login_per_min = orig_limit
        rate_limiter.reset()
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_load_five_parallel_calls_on_five_channels(tmp_path):
    engine, sessions, (ca_id, _cb_id, p1_id, l1_id) = _setup_db(tmp_path, "m16_load.db")

    async def run_parallel():
        async def admit_one():
            async with sessions() as db:
                call = await admit_outbound_call(
                    db, clinic_id=ca_id, lead_id=l1_id, patient_id=p1_id, call_type="new_lead"
                )
                await db.commit()
                return call.id

        results = await asyncio.gather(*(admit_one() for _ in range(5)))
        assert len(set(results)) == 5

    try:
        asyncio.run(run_parallel())
    finally:
        asyncio.run(engine.dispose())
