import asyncio
from datetime import date

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.clinic_setup import Doctor, DoctorSchedule
from app.models.identity import Clinic, Membership, User
from app.models.voice_calls import Call
from app.services.templates import seed_clinic_defaults
from app.services.voice_calls import save_call_transcript
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def m8_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm8.db'}")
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
            doc = Doctor(clinic_id=clinic_a.id, name="Dr. Priya", specialty="Dental")
            db.add(doc)
            await db.flush()
            for wd in range(7):
                db.add(
                    DoctorSchedule(
                        clinic_id=clinic_a.id,
                        doctor_id=doc.id,
                        weekday=wd,
                        start_time="10:00",
                        end_time="12:00",
                        slot_minutes=30,
                    )
                )
            await db.commit()
            return {"clinic_a": clinic_a.id, "doctor_id": doc.id}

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


def test_post_call_analysis_updates_lead_callbacks_dashboard_and_filters(m8_env):
    client, sessions, ids = m8_env
    login(client, "owner@testmail.dev", "owner-password-123")
    client.post(
        "/api/owner/phone-numbers",
        headers=csrf(client),
        json={"did": "+919484950416", "clinic_id": ids["clinic_a"], "channels": 5},
    )

    login(client, "admin-a@testmail.dev", "admin-password-123")
    lead1 = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Ramesh Kumar",
            "phone": "9876543210",
            "campaign": "Meta-Jan",
            "consent_source": "form",
            "consent_proof": "meta-form-1",
        },
    ).json()
    lead2 = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Sita Verma",
            "phone": "9811122233",
            "campaign": "Google-Feb",
            "consent_source": "form",
            "consent_proof": "google-form-2",
        },
    ).json()

    # Book an AI appointment for lead1
    slots = client.get(
        f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={date.today().isoformat()}&date_to={date.today().isoformat()}"
    ).json()["items"]
    client.post(
        "/api/clinic/appointments",
        headers=csrf(client),
        json={
            "doctor_id": ids["doctor_id"],
            "patient_id": lead1["patient_id"],
            "lead_id": lead1["id"],
            "slot_start": slots[0]["slot_start"],
            "source": "ai_call",
        },
    )

    c1_id = client.post(f"/api/clinic/leads/{lead1['id']}/call", headers=csrf(client)).json()["call_id"]
    c2_id = client.post(f"/api/clinic/leads/{lead2['id']}/call", headers=csrf(client)).json()["call_id"]

    async def seed_transcripts():
        async with sessions() as db:
            c1 = await db.get(Call, c1_id)
            save_call_transcript(
                c1,
                [
                    {"speaker": "ai", "text": "Namaste Ramesh ji, main Smile Dental se Asha bol rahi hoon."},
                    {"speaker": "patient", "text": "Meri mother ke daant mein dard hai, kal ka slot book kar do."},
                ],
            )
            c1.tool_logs = [
                {
                    "tool": "save_patient_details",
                    "args": {"problem": "tooth pain", "for_whom": "family", "relation": "mother", "patient_age": 60},
                    "result": {"found": True},
                    "ms": 5,
                },
                {"tool": "book_appointment", "args": {}, "result": {"found": True}, "ms": 12},
            ]
            c1.status = "completed"

            c2 = await db.get(Call, c2_id)
            save_call_transcript(
                c2,
                [
                    {"speaker": "ai", "text": "Namaste Sita ji"},
                    {"speaker": "patient", "text": "Abhi office mein hoon, shaam ko baad mein call karna."},
                ],
            )
            c2.tool_logs = [
                {"tool": "schedule_callback", "args": {"when": "18:00", "reason": "In office"}, "result": {"found": True}, "ms": 4},
            ]
            c2.status = "completed"
            await db.commit()

    asyncio.run(seed_transcripts())

    res1 = client.post(f"/api/clinic/calls/{c1_id}/analyze", headers=csrf(client))
    assert res1.status_code == 200, res1.text
    assert res1.json()["outcome"] == "booked"
    assert res1.json()["extracted"]["problem"] == "tooth pain"
    assert "Call outcome: booked" in res1.json()["summary"]

    res2 = client.post(f"/api/clinic/calls/{c2_id}/analyze", headers=csrf(client))
    assert res2.status_code == 200
    assert res2.json()["outcome"] == "callback"

    # Lead1 is hot, Lead2 has pending callback
    assert client.get(f"/api/clinic/leads/{lead1['id']}").json()["lead"]["score"] == "hot"
    cbs = client.get("/api/clinic/callbacks").json()["items"]
    assert len(cbs) == 1
    assert cbs[0]["lead_id"] == lead2["id"]
    assert (
        client.patch(
            f"/api/clinic/callbacks/{cbs[0]['id']}",
            headers=csrf(client),
            json={"status": "completed"},
        ).json()["status"]
        == "completed"
    )

    # Filtered calls list
    filtered = client.get("/api/clinic/calls?outcome=booked&score=hot&campaign=Meta-Jan").json()["items"]
    assert len(filtered) == 1
    assert filtered[0]["id"] == c1_id

    # Patient profile includes real calls
    prof = client.get(f"/api/clinic/patients/{lead1['patient_id']}").json()
    assert len(prof["calls"]) == 1

    # Dashboard stats
    dash = client.get("/api/clinic/dashboard").json()
    assert dash["calls_today"] == 2
    assert dash["connected_pct"] == 100
    assert dash["appointments_booked_by_ai"] == 1
    assert dash["hot_leads"] == 1

    # Cross-clinic 404
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.post(f"/api/clinic/calls/{c1_id}/analyze", headers=csrf(client)).status_code == 404
    assert client.get("/api/clinic/callbacks").json()["items"] == []
