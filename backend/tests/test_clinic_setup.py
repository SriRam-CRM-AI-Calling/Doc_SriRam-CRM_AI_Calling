import asyncio
import io

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.identity import AuditLog, Clinic, Membership, User
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def setup_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm2.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def init_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic_a = Clinic(name="Clinic A", slug="clinic-a")
            clinic_b = Clinic(name="Clinic B", slug="clinic-b")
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
            reception_a = User(
                email="reception-a@testmail.dev",
                password_hash=hash_password("reception-password-123"),
            )
            db.add_all([clinic_a, clinic_b, owner, admin_a, admin_b, reception_a])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=admin_a.id, clinic_id=clinic_a.id, role="clinic_admin"),
                    Membership(user_id=admin_b.id, clinic_id=clinic_b.id, role="clinic_admin"),
                    Membership(user_id=reception_a.id, clinic_id=clinic_a.id, role="receptionist"),
                ]
            )
            await db.commit()
            return {"a": clinic_a.id, "b": clinic_b.id}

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


def test_owner_create_clinic_copies_7_templates_and_only_owner_edits(setup_env):
    client, sessions, _ = setup_env
    login(client, "owner@testmail.dev", "owner-password-123")
    created = client.post(
        "/api/owner/clinics",
        headers=csrf(client),
        json={"name": "Care Dental", "slug": "care-dental"},
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    templates = client.get(f"/api/owner/clinics/{cid}/templates")
    assert templates.status_code == 200
    items = templates.json()["items"]
    assert len(items) == 7
    assert {t["call_type"] for t in items} == {
        "new_lead",
        "inbound",
        "reminder",
        "delay",
        "post_care",
        "review",
        "recall",
    }

    updated = client.put(
        f"/api/owner/clinics/{cid}/templates/new_lead",
        headers=csrf(client),
        json={
            "prompt_text": "GOAL: Updated healthcare new_lead prompt for clinic.",
            "tools": ["find_slots", "book_appointment"],
            "outcomes": ["booked"],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 2

    login(client, "admin-a@testmail.dev", "admin-password-123")
    forbidden = client.put(
        f"/api/owner/clinics/{cid}/templates/new_lead",
        headers=csrf(client),
        json={"prompt_text": "Attempted clinic override", "tools": [], "outcomes": []},
    )
    assert forbidden.status_code == 403

    async def has_audit():
        async with sessions() as db:
            return (
                await db.execute(
                    select(AuditLog.action).where(AuditLog.action == "template_updated")
                )
            ).scalar_one_or_none()

    assert asyncio.run(has_audit()) == "template_updated"


def test_clinic_settings_versioned_and_preview_merges_layers(setup_env):
    client, _, _ = setup_env
    login(client, "admin-a@testmail.dev", "admin-password-123")
    payload = {
        "agent_name": "Meera",
        "agent_gender": "female",
        "languages": ["hi", "en"],
        "greeting_override": "Namaste!",
        "calling_window_start": "09:30",
        "calling_window_end": "19:30",
        "emergency_number": "112",
        "transfer_number": "+919876543210",
        "duty_doctor_number": "",
        "do_not_say": ["guaranteed cure"],
        "offers": ["Free dental checkup"],
        "review_link": "",
        "map_link": "",
        "whatsapp_enabled": True,
    }
    r1 = client.put("/api/clinic/settings", headers=csrf(client), json=payload)
    assert r1.status_code == 200
    assert r1.json()["version"] == 1

    payload["agent_name"] = "Kavya"
    r2 = client.put("/api/clinic/settings", headers=csrf(client), json=payload)
    assert r2.status_code == 200
    assert r2.json()["version"] == 2

    preview = client.get("/api/clinic/agent-preview?call_type=new_lead")
    assert preview.status_code == 200
    merged = preview.json()["merged_prompt"]
    assert "Layer 1" in merged
    assert "Layer 2" in merged
    assert "Layer 3" in merged
    assert "Kavya" in merged
    assert "112" in merged

    login(client, "reception-a@testmail.dev", "reception-password-123")
    assert client.get("/api/clinic/settings").status_code == 200
    assert client.get("/api/clinic/agent-preview?call_type=new_lead").status_code == 200
    assert client.put("/api/clinic/settings", headers=csrf(client), json=payload).status_code == 403


def test_clinic_setup_crud_and_cross_clinic_isolation(setup_env):
    client, _, _ = setup_env
    login(client, "admin-a@testmail.dev", "admin-password-123")

    branch = client.post(
        "/api/clinic/branches",
        headers=csrf(client),
        json={"name": "Main Branch", "address": "Ranchi", "phone": "0651-220000"},
    )
    assert branch.status_code == 201
    bid = branch.json()["id"]

    doc = client.post(
        "/api/clinic/doctors",
        headers=csrf(client),
        json={"name": "Dr. Verma", "specialty": "Dental", "qualification": "BDS"},
    )
    assert doc.status_code == 201
    did = doc.json()["id"]

    svc = client.post(
        "/api/clinic/services",
        headers=csrf(client),
        json={"name": "Root Canal", "specialty": "Dental", "fee_min": 250000, "fee_max": 450000},
    )
    assert svc.status_code == 201
    sid = svc.json()["id"]

    sched = client.post(
        "/api/clinic/schedules",
        headers=csrf(client),
        json={
            "doctor_id": did,
            "branch_id": bid,
            "weekday": 1,
            "start_time": "10:00",
            "end_time": "14:00",
            "slot_minutes": 15,
        },
    )
    assert sched.status_code == 201
    scid = sched.json()["id"]

    exc = client.post(
        "/api/clinic/schedule-exceptions",
        headers=csrf(client),
        json={"doctor_id": did, "exception_date": "2026-12-25", "is_off": True, "reason": "Holiday"},
    )
    assert exc.status_code == 201
    exid = exc.json()["id"]

    faq = client.post(
        "/api/clinic/faqs",
        headers=csrf(client),
        json={"question": "Parking available?", "answer": "Yes, free parking."},
    )
    assert faq.status_code == 201
    fid = faq.json()["id"]

    # Clinic B admin cannot see or delete Clinic A's records
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.get("/api/clinic/doctors").json()["items"] == []
    assert client.delete(f"/api/clinic/branches/{bid}", headers=csrf(client)).status_code == 404
    assert client.delete(f"/api/clinic/doctors/{did}", headers=csrf(client)).status_code == 404
    assert client.delete(f"/api/clinic/services/{sid}", headers=csrf(client)).status_code == 404
    assert client.delete(f"/api/clinic/schedules/{scid}", headers=csrf(client)).status_code == 404
    assert (
        client.delete(f"/api/clinic/schedule-exceptions/{exid}", headers=csrf(client)).status_code
        == 404
    )
    assert client.delete(f"/api/clinic/faqs/{fid}", headers=csrf(client)).status_code == 404
    assert (
        client.post(
            "/api/clinic/schedules",
            headers=csrf(client),
            json={
                "doctor_id": did,
                "weekday": 2,
                "start_time": "10:00",
                "end_time": "12:00",
                "slot_minutes": 15,
            },
        ).status_code
        == 404
    )


def test_csv_and_xlsx_imports(setup_env):
    client, _, _ = setup_env
    login(client, "admin-a@testmail.dev", "admin-password-123")

    csv_doctors = b"name,specialty,qualification\nDr. Rao,Ortho,MS\nDr. Sen,ENT,MBBS\n"
    res_doc = client.post(
        "/api/clinic/import/doctors",
        headers=csrf(client),
        files={"file": ("doctors.csv", csv_doctors, "text/csv")},
    )
    assert res_doc.status_code == 200
    assert res_doc.json()["created"] == 2
    assert len(client.get("/api/clinic/doctors").json()["items"]) == 2

    wb = Workbook()
    ws = wb.active
    ws.append(["name", "specialty", "fee_min", "fee_max"])
    ws.append(["Consultation", "Ortho", 50000, 80000])
    buf = io.BytesIO()
    wb.save(buf)
    res_svc = client.post(
        "/api/clinic/import/services",
        headers=csrf(client),
        files={
            "file": (
                "services.xlsx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert res_svc.status_code == 200
    assert res_svc.json()["created"] == 1
    assert len(client.get("/api/clinic/services").json()["items"]) == 1

    csv_faqs = b"question,answer\nTimings?,9 AM to 8 PM\n"
    res_faq = client.post(
        "/api/clinic/import/faqs",
        headers=csrf(client),
        files={"file": ("faqs.csv", csv_faqs, "text/csv")},
    )
    assert res_faq.status_code == 200
    assert res_faq.json()["created"] == 1

    bad = client.post(
        "/api/clinic/import/faqs",
        headers=csrf(client),
        files={"file": ("faqs.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 400
