import asyncio
from datetime import date, timedelta

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.clinic_setup import Doctor, DoctorSchedule, ScheduleException
from app.models.identity import Clinic, Membership, User
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def next_monday(after: date | None = None) -> date:
    base = after or date(2026, 12, 14)
    days_ahead = (0 - base.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return base + timedelta(days=days_ahead)


@pytest.fixture
def appt_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'appt.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def init_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic_a = Clinic(name="Clinic A", slug="clinic-a")
            clinic_b = Clinic(name="Clinic B", slug="clinic-b")
            reception_a = User(
                email="reception-a@testmail.dev",
                password_hash=hash_password("reception-password-123"),
            )
            doctor_user = User(
                email="doctor-a@testmail.dev",
                password_hash=hash_password("doctor-password-123"),
            )
            admin_b = User(
                email="admin-b@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            db.add_all([clinic_a, clinic_b, reception_a, doctor_user, admin_b])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=reception_a.id, clinic_id=clinic_a.id, role="receptionist"),
                    Membership(user_id=doctor_user.id, clinic_id=clinic_a.id, role="doctor"),
                    Membership(user_id=admin_b.id, clinic_id=clinic_b.id, role="clinic_admin"),
                ]
            )
            doc = Doctor(clinic_id=clinic_a.id, name="Dr. Mehta", specialty="Dental")
            db.add(doc)
            await db.flush()
            db.add(
                DoctorSchedule(
                    clinic_id=clinic_a.id,
                    doctor_id=doc.id,
                    weekday=0,
                    start_time="10:00",
                    end_time="11:00",
                    slot_minutes=30,
                )
            )
            mon_off = next_monday(next_monday())
            db.add(
                ScheduleException(
                    clinic_id=clinic_a.id,
                    doctor_id=doc.id,
                    exception_date=mon_off,
                    is_off=True,
                    reason="Leave",
                )
            )
            await db.commit()
            return {"doctor_id": doc.id, "mon": next_monday().isoformat(), "mon_off": mon_off.isoformat()}

    ids = asyncio.run(init_db())

    async def override_session():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        yield client, ids
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def login(client: TestClient, email: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_slot_engine_double_booking_and_cancel_rebook(appt_env):
    client, ids = appt_env
    login(client, "reception-a@testmail.dev", "reception-password-123")

    slots = client.get(
        f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={ids['mon']}&date_to={ids['mon']}"
    )
    assert slots.status_code == 200
    assert len(slots.json()["items"]) == 2
    slot1, slot2 = slots.json()["items"]

    off_slots = client.get(
        f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={ids['mon_off']}&date_to={ids['mon_off']}"
    )
    assert off_slots.json()["items"] == []

    lead = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={"name": "Kiran", "phone": "9876543210", "consent_source": "form"},
    ).json()

    booked = client.post(
        "/api/clinic/appointments",
        headers=csrf(client),
        json={
            "doctor_id": ids["doctor_id"],
            "patient_id": lead["patient_id"],
            "lead_id": lead["id"],
            "slot_start": slot1["slot_start"],
        },
    )
    assert booked.status_code == 201, booked.text
    appt_id = booked.json()["id"]

    # Double booking rejected with 409
    dup = client.post(
        "/api/clinic/appointments",
        headers=csrf(client),
        json={
            "doctor_id": ids["doctor_id"],
            "patient_id": lead["patient_id"],
            "slot_start": slot1["slot_start"],
        },
    )
    assert dup.status_code == 409

    # Lead auto-updated to Appointment booked
    assert client.get(f"/api/clinic/leads/{lead['id']}").json()["lead"]["stage"] == "Appointment booked"

    # Reschedule to slot2 frees slot1
    resched = client.patch(
        f"/api/clinic/appointments/{appt_id}/reschedule",
        headers=csrf(client),
        json={"slot_start": slot2["slot_start"]},
    )
    assert resched.status_code == 200
    assert resched.json()["status"] == "rescheduled"

    # Cancel frees slot2
    assert (
        client.post(f"/api/clinic/appointments/{appt_id}/cancel", headers=csrf(client)).status_code
        == 200
    )
    after_cancel = client.get(
        f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={ids['mon']}&date_to={ids['mon']}"
    )
    assert len(after_cancel.json()["items"]) == 2


def test_visited_no_show_walkin_and_cross_clinic_404(appt_env):
    client, ids = appt_env
    login(client, "reception-a@testmail.dev", "reception-password-123")

    slots = client.get(
        f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={ids['mon']}&date_to={ids['mon']}"
    ).json()["items"]

    lead = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Neha",
            "phone": "9988776655",
            "campaign": "Meta-Dental",
            "consent_source": "form",
        },
    ).json()

    walk = client.post(
        "/api/clinic/walk-in",
        headers=csrf(client),
        json={
            "name": "Neha",
            "phone": "9988776655",
            "doctor_id": ids["doctor_id"],
            "slot_start": slots[0]["slot_start"],
        },
    )
    assert walk.status_code == 201, walk.text
    assert walk.json()["matched_existing_lead"] is True
    assert walk.json()["campaign"] == "Meta-Dental"
    assert client.get(f"/api/clinic/leads/{lead['id']}").json()["lead"]["stage"] == "Visited"

    profile = client.get(f"/api/clinic/patients/{lead['patient_id']}").json()
    assert len(profile["appointments"]) == 1

    # Book second slot and mark no-show
    b2 = client.post(
        "/api/clinic/appointments",
        headers=csrf(client),
        json={
            "doctor_id": ids["doctor_id"],
            "patient_id": lead["patient_id"],
            "slot_start": slots[1]["slot_start"],
        },
    ).json()
    assert (
        client.post(f"/api/clinic/appointments/{b2['id']}/no-show", headers=csrf(client)).json()[
            "status"
        ]
        == "no_show"
    )

    # Doctor cannot mutate
    login(client, "doctor-a@testmail.dev", "doctor-password-123")
    assert (
        client.post(f"/api/clinic/appointments/{b2['id']}/visited", headers=csrf(client)).status_code
        == 403
    )

    # Clinic B gets 404
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert (
        client.get(
            f"/api/clinic/slots?doctor_id={ids['doctor_id']}&date_from={ids['mon']}&date_to={ids['mon']}"
        ).status_code
        == 404
    )
    assert (
        client.post(f"/api/clinic/appointments/{b2['id']}/cancel", headers=csrf(client)).status_code
        == 404
    )
