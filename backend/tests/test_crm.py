import asyncio
import json

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.crm import Note, Patient
from app.models.identity import Clinic, Membership, User
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def crm_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'crm.db'}")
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
            doctor_a = User(
                email="doctor-a@testmail.dev",
                password_hash=hash_password("doctor-password-123"),
            )
            admin_b = User(
                email="admin-b@testmail.dev",
                password_hash=hash_password("admin-password-123"),
            )
            db.add_all([clinic_a, clinic_b, reception_a, doctor_a, admin_b])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=reception_a.id, clinic_id=clinic_a.id, role="receptionist"),
                    Membership(user_id=doctor_a.id, clinic_id=clinic_a.id, role="doctor"),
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


def test_encryption_at_rest_and_phone_dedupe(crm_env):
    client, sessions = crm_env
    login(client, "reception-a@testmail.dev", "reception-password-123")

    r1 = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Aarav Sharma",
            "phone": "9876543210",
            "specialty": "Dental",
            "consent_source": "form",
            "notes": "Severe toothache",
        },
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["patient_phone"] == "+919876543210"
    assert r1.json()["deduped"] is False

    r2 = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Aarav S",
            "phone": "+91 98765-43210",
            "specialty": "Ortho",
            "consent_source": "called_us",
        },
    )
    assert r2.status_code == 201
    assert r2.json()["deduped"] is True
    assert r2.json()["patient_id"] == r1.json()["patient_id"]

    async def inspect_raw():
        async with sessions() as db:
            count = await db.scalar(select(func.count()).select_from(Patient))
            p = (await db.execute(select(Patient))).scalar_one()
            n = (await db.execute(select(Note))).scalar_one()
            return count, p.name_enc, p.phone_enc, n.content_enc

    count, name_enc, phone_enc, note_enc = asyncio.run(inspect_raw())
    assert count == 1
    assert "Aarav" not in name_enc
    assert "9876543210" not in phone_enc
    assert "toothache" not in note_enc


def test_lead_stage_timeline_notes_tags_and_roles(crm_env):
    client, _ = crm_env
    login(client, "reception-a@testmail.dev", "reception-password-123")
    lead = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={"name": "Priya Verma", "phone": "9123456789", "consent_source": "walk_in"},
    ).json()
    lid = lead["id"]
    pid = lead["patient_id"]

    assert (
        client.patch(
            f"/api/clinic/leads/{lid}/stage",
            headers=csrf(client),
            json={"stage": "Lost"},
        ).status_code
        == 400
    )
    lost = client.patch(
        f"/api/clinic/leads/{lid}/stage",
        headers=csrf(client),
        json={"stage": "Lost", "lost_reason": "Too far"},
    )
    assert lost.status_code == 200
    assert lost.json()["stage"] == "Lost"

    assert (
        client.post(
            f"/api/clinic/leads/{lid}/notes",
            headers=csrf(client),
            json={"content": "Follow up next month"},
        ).status_code
        == 201
    )
    tag = client.post(
        f"/api/clinic/leads/{lid}/tags",
        headers=csrf(client),
        json={"name": "vip"},
    )
    assert tag.status_code == 201

    detail = client.get(f"/api/clinic/leads/{lid}").json()
    assert len(detail["events"]) >= 4
    assert detail["notes"][0]["content"] == "Follow up next month"
    assert detail["tags"][0]["name"] == "vip"

    flagged = client.patch(
        f"/api/clinic/patients/{pid}",
        headers=csrf(client),
        json={"opted_out": True, "dnd": True},
    )
    assert flagged.status_code == 200
    assert flagged.json()["opted_out"] is True
    assert flagged.json()["dnd"] is True

    login(client, "doctor-a@testmail.dev", "doctor-password-123")
    assert client.get(f"/api/clinic/leads/{lid}").status_code == 200
    assert client.get(f"/api/clinic/patients/{pid}").status_code == 200
    assert (
        client.post(
            "/api/clinic/leads",
            headers=csrf(client),
            json={"name": "Blocked", "phone": "9988776655", "consent_source": "staff_entered"},
        ).status_code
        == 403
    )


def test_cross_clinic_crm_isolation(crm_env):
    client, _ = crm_env
    login(client, "reception-a@testmail.dev", "reception-password-123")
    lead = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={"name": "Clinic A Patient", "phone": "9811122233", "consent_source": "form"},
    ).json()

    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.get("/api/clinic/leads").json()["items"] == []
    assert client.get(f"/api/clinic/leads/{lead['id']}").status_code == 404
    assert (
        client.patch(
            f"/api/clinic/leads/{lead['id']}/stage",
            headers=csrf(client),
            json={"stage": "Contacted"},
        ).status_code
        == 404
    )
    assert client.get(f"/api/clinic/patients/{lead['patient_id']}").status_code == 404
    assert (
        client.patch(
            f"/api/clinic/patients/{lead['patient_id']}",
            headers=csrf(client),
            json={"dnd": True},
        ).status_code
        == 404
    )


def test_mapped_csv_import_and_queue_flag(crm_env):
    client, _ = crm_env
    login(client, "reception-a@testmail.dev", "reception-password-123")
    csv_data = (
        b"full_name,mobile,city,treatment,campaign,notes,extra_col\n"
        b"Rohan Das,9876501234,Ranchi,Dental,Meta-Jan,Needs implant,VIP\n"
        b"Bad Phone,12345,Ranchi,Dental,Meta-Jan,,\n"
        b"Dup Phone,9876501234,Ranchi,Dental,Meta-Jan,,\n"
    )
    preview = client.post(
        "/api/clinic/leads/import/preview",
        headers=csrf(client),
        files={"file": ("leads.csv", csv_data, "text/csv")},
    )
    assert preview.status_code == 200
    assert len(preview.json()["preview_rows"]) == 3

    mapping = {
        "name": "full_name",
        "phone": "mobile",
        "city": "city",
        "specialty": "treatment",
        "campaign": "campaign",
        "notes": "notes",
    }
    run_res = client.post(
        "/api/clinic/leads/import/run",
        headers=csrf(client),
        files={"file": ("leads.csv", csv_data, "text/csv")},
        data={
            "mapping_json": json.dumps(mapping),
            "save_mapping": "true",
            "add_to_calling_queue": "true",
        },
    )
    assert run_res.status_code == 200, run_res.text
    body = run_res.json()
    assert body["created_count"] == 1
    assert body["rejected_count"] == 2

    leads = client.get("/api/clinic/leads").json()["items"]
    assert len(leads) == 1
    assert leads[0]["queued_for_call"] is False
    assert leads[0]["custom_fields"] == {}
    detail = client.get(f"/api/clinic/leads/{leads[0]['id']}").json()
    assert any("extra_col: VIP" in n["content"] for n in detail["notes"])

    preview2 = client.post(
        "/api/clinic/leads/import/preview",
        headers=csrf(client),
        files={"file": ("leads.csv", csv_data, "text/csv")},
    )
    assert preview2.json()["saved_mapping"] == mapping

    consented_csv = (
        b"full_name,mobile,city,treatment,campaign,notes,proof_ref\n"
        b"Meera Jain,9876509999,Ranchi,Dental,Meta-Jan,Call back,csv_form:meera_01\n"
    )
    consented_mapping = {**mapping, "consent_proof": "proof_ref"}
    run_res2 = client.post(
        "/api/clinic/leads/import/run",
        headers=csrf(client),
        files={"file": ("leads2.csv", consented_csv, "text/csv")},
        data={
            "mapping_json": json.dumps(consented_mapping),
            "save_mapping": "false",
            "add_to_calling_queue": "true",
        },
    )
    assert run_res2.status_code == 200, run_res2.text
    assert run_res2.json()["created_count"] == 1
    all_leads = client.get("/api/clinic/leads").json()["items"]
    meera = next(x for x in all_leads if x["consent_proof"] == "csv_form:meera_01")
    assert meera["queued_for_call"] is True
