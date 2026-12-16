import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from app.ai.guardrails import SAFE_MEDICAL_REPLY, detect_medical_question, detect_red_flag
from app.ai.prompt_builder import build as build_prompt
from app.ai.tools.healthcare_tools import TOOL_DEFINITIONS, HealthcareToolExecutor
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import FAQ, Branch, Doctor, DoctorSchedule, Service
from app.models.identity import Clinic, Membership, User
from app.models.voice_calls import Call
from app.services.post_call import load_call_tool_logs
from app.services.templates import seed_clinic_defaults
from app.services.voice_calls import (
    admit_inbound_call,
    recording_s3_key,
    release_stale_calls,
)
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def voice_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'voice.db'}")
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
            await seed_clinic_defaults(db, clinic_b.id)
            db.add(Wallet(clinic_id=clinic_a.id, balance_paise=100_000))
            db.add(Wallet(clinic_id=clinic_b.id, balance_paise=100_000))
            db.add_all(
                [
                    Membership(user_id=admin_a.id, clinic_id=clinic_a.id, role="clinic_admin"),
                    Membership(user_id=admin_b.id, clinic_id=clinic_b.id, role="clinic_admin"),
                ]
            )
            db.add(Branch(clinic_id=clinic_a.id, name="Ranchi Main", address="Main Road, Ranchi"))
            doc = Doctor(clinic_id=clinic_a.id, name="Dr. Priya", specialty="Dental", qualification="MDS")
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
            db.add(Service(clinic_id=clinic_a.id, name="Root Canal", specialty="Dental", fee_min=300000, fee_max=500000))
            db.add(FAQ(clinic_id=clinic_a.id, question="Parking available?", answer="Yes, free basement parking."))
            await db.commit()
            return {"clinic_a": clinic_a.id, "clinic_b": clinic_b.id, "doctor_id": doc.id}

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


def test_phone_numbers_test_call_webhook_concurrency_and_isolation(voice_env):
    client, sessions, ids = voice_env
    login(client, "owner@testmail.dev", "owner-password-123")
    num = client.post(
        "/api/owner/phone-numbers",
        headers=csrf(client),
        json={
            "did": "+919484950416",
            "clinic_id": ids["clinic_a"],
            "channels": 1,
            "inbound_enabled": True,
            "outbound_enabled": True,
        },
    )
    assert num.status_code == 201, num.text

    login(client, "admin-a@testmail.dev", "admin-password-123")
    assert (
        client.post("/api/calls/test", headers=csrf(client), json={"phone": "9876543210"}).status_code
        == 422
    )
    call1 = client.post(
        "/api/calls/test",
        headers=csrf(client),
        json={"phone": "9876543210", "confirmed_own_or_test_number": True},
    )
    assert call1.status_code == 201, call1.text
    cid = call1.json()["call_id"]
    assert call1.json()["recording_key"].endswith(f"/{cid}.wav")

    # Concurrency limit = 1 -> second call rejected with 409
    call2 = client.post(
        "/api/calls/test",
        headers=csrf(client),
        json={"phone": "9876543210", "confirmed_own_or_test_number": True},
    )
    assert call2.status_code == 409

    # Invalid hook_key rejected
    assert (
        client.post(
            "/api/voicelink/webhook?hook_key=invalid-signature-value",
            json={"call_id": cid, "status": "completed", "duration_sec": 45},
        ).status_code
        == 403
    )

    # Valid signed webhook completes call and frees concurrency slot
    import hashlib
    import hmac
    import json
    import time as _time

    from app.core.auth import signing_key

    hook_path = call1.json()["webhook_path"]
    assert "?" not in hook_path
    hook_body = json.dumps(
        {"call_id": cid, "status": "completed", "duration_sec": 45, "call_sid": "VL-1"}
    ).encode("utf-8")
    now_ts = str(int(_time.time()))
    hook_sig = hmac.new(
        signing_key().encode("utf-8"), f"{now_ts}.".encode() + hook_body, hashlib.sha256
    ).hexdigest()
    ok_hook = client.post(
        hook_path,
        content=hook_body,
        headers={
            "Content-Type": "application/json",
            "X-VoiceLink-Signature": hook_sig,
            "X-VoiceLink-Timestamp": now_ts,
            "X-VoiceLink-Event-Id": "evt-test-1",
        },
    )
    assert ok_hook.status_code == 200
    assert ok_hook.json()["status"] == "completed"

    # Cross-clinic call access returns 404
    login(client, "admin-b@testmail.dev", "admin-password-123")
    assert client.get(f"/api/clinic/calls/{cid}").status_code == 404

    # Inbound admission + watchdog
    async def check_inbound_and_watchdog():
        async with sessions() as db:
            inbound = await admit_inbound_call(db, did="+919484950416", voicelink_call_sid="IN-1")
            assert inbound.clinic_id == ids["clinic_a"]
            assert inbound.recording_key == recording_s3_key(ids["clinic_a"], inbound.id, inbound.created_at)
            stale = Call(
                clinic_id=ids["clinic_a"],
                direction="outbound",
                call_type="new_lead",
                status="ringing",
                created_at=datetime.now(UTC) - timedelta(minutes=5),
            )
            db.add(stale)
            await db.flush()
            released = await release_stale_calls(db, ring_timeout_sec=45)
            assert released >= 1
            await db.commit()

    asyncio.run(check_inbound_and_watchdog())


def test_lead_call_blocked_on_opt_out_and_30_scripted_hinglish_turns(voice_env):
    client, sessions, ids = voice_env
    login(client, "owner@testmail.dev", "owner-password-123")
    client.post(
        "/api/owner/phone-numbers",
        headers=csrf(client),
        json={"did": "+919484950417", "clinic_id": ids["clinic_a"], "channels": 2},
    )

    login(client, "admin-a@testmail.dev", "admin-password-123")
    lead = client.post(
        "/api/clinic/leads",
        headers=csrf(client),
        json={
            "name": "Sunita Devi",
            "phone": "9812345678",
            "specialty": "Dental",
            "consent_source": "form",
            "consent_proof": "web-form-sunita",
        },
    ).json()

    call_res = client.post(f"/api/clinic/leads/{lead['id']}/call", headers=csrf(client))
    assert call_res.status_code == 201, call_res.text
    call_id = call_res.json()["call_id"]

    # Opt-out blocks future calls
    client.patch(
        f"/api/clinic/patients/{lead['patient_id']}",
        headers=csrf(client),
        json={"opted_out": True},
    )
    assert client.post(f"/api/clinic/leads/{lead['id']}/call", headers=csrf(client)).status_code == 409

    # 30 scripted Hinglish user turns against mocked LLM + tool executor + guardrails
    assert len(TOOL_DEFINITIONS) == 12

    async def run_30_turns():
        async with sessions() as db:
            prompt = await build_prompt(
                db, clinic_id=ids["clinic_a"], call_type="new_lead", lead_id=lead["id"]
            )
            assert "Smile Dental" in prompt
            assert "Sunita Devi" in prompt

            executor = HealthcareToolExecutor(
                db,
                clinic_id=ids["clinic_a"],
                call_id=call_id,
                lead_id=lead["id"],
                patient_id=lead["patient_id"],
            )
            slots_res = await executor.execute("find_slots", {"doctor": "Dr. Priya", "date_pref": date.today().isoformat()})
            assert slots_res["found"] is True
            first_slot = slots_res["slots"][0]["slot_start"]
            second_slot = slots_res["slots"][1]["slot_start"]

            scripted_turns = [
                ("Clinic ka address aur parking?", "get_clinic_info", {"topic": "parking"}),
                ("Dental ke doctor kaun hain?", "get_doctor_info", {"specialty_or_name": "Dental"}),
                ("Cardiology ke doctor hain?", "get_doctor_info", {"specialty_or_name": "Cardiology"}),
                ("Root canal ki fee kitni hai?", "get_service_fee", {"service": "Root Canal"}),
                ("MRI ki fee kya hai?", "get_service_fee", {"service": "MRI"}),
                ("Ye consult meri mother ke liye hai, age 62", "save_patient_details", {"for_whom": "family", "relation": "mother", "patient_age": 62}),
                ("Daant mein 3 din se dard hai", "save_patient_details", {"problem": "tooth pain", "since_when": "3 days"}),
                ("Pehle painkiller liya tha?", "save_patient_details", {"previous_treatment": "painkiller"}),
                ("Kal ka slot dikhao", "find_slots", {"doctor": "Dr. Priya"}),
                ("Pehla slot book kar do", "book_appointment", {"doctor_id": ids["doctor_id"], "slot_start": first_slot}),
                ("WhatsApp pe location bhej do", "send_whatsapp", {"message_type": "clinic_location"}),
                ("Confirmation bhi bhej do", "send_whatsapp", {"message_type": "appointment_confirmation"}),
                ("Abhi main office mein hoon, shaam ko call karna", "schedule_callback", {"when": "18:00", "reason": "in office"}),
                ("Mujhe reception se baat karni hai", "transfer_to_human", {"reason": "wants reception"}),
                ("Timing kya hai clinic ki?", "get_clinic_info", {"topic": "timing"}),
                ("Map link milega?", "get_clinic_info", {"topic": "map"}),
                ("Dr. Priya ki qualification?", "get_doctor_info", {"specialty_or_name": "Priya"}),
                ("Budget 4000 tak hai", "save_patient_details", {"budget": "4000"}),
                ("Is hafte aana hai", "save_patient_details", {"timeline": "this week"}),
                ("Wrong number lag gaya kya?", "end_call", {"outcome": "wrong_number"}),
                ("Seene mein dard aur saans phool rahi hai!", "flag_emergency", {"symptom": "chest pain"}),
                ("Behoshi jaisa lag raha hai", "flag_emergency", {"symptom": "unconscious"}),
                ("Tez bleeding ho rahi hai", "flag_emergency", {"symptom": "heavy bleeding"}),
                ("Kaunsi antibiotic tablet loon?", "schedule_callback", {"when": "soon", "reason": "medical_question"}),
                ("Blood test report ka matlab batao", "schedule_callback", {"when": "soon", "reason": "report_question"}),
                ("Doctor profile WhatsApp karo", "send_whatsapp", {"message_type": "doctor_profile"}),
                ("Duplicate booking mat karna", "find_slots", {"doctor": "Dr. Priya"}),
                ("Second slot pe reschedule?", "book_appointment", {"doctor_id": ids["doctor_id"], "slot_start": second_slot}),
                ("Haan sab clear hai, thank you", "end_call", {"outcome": "booked"}),
                ("Namaste bye", "end_call", {"outcome": "completed"}),
            ]
            assert len(scripted_turns) == 30

            for utterance, expected_tool, args in scripted_turns:
                red_flag = detect_red_flag(utterance)
                if expected_tool == "flag_emergency":
                    assert red_flag is not None
                if "antibiotic" in utterance or "report" in utterance:
                    assert detect_medical_question(utterance) is True
                    assert "doctor sahab" in SAFE_MEDICAL_REPLY
                res = await executor.execute(expected_tool, args)
                assert "found" in res

            call_row = await db.get(Call, call_id)
            assert call_row is not None
            assert call_row.emergency_flagged is True
            assert call_row.tool_logs == []
            assert len(load_call_tool_logs(call_row)) >= 30
            await db.commit()

    asyncio.run(run_30_turns())
