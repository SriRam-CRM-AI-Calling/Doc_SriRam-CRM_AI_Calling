import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from app.core.auth import hash_password
from app.core.crypto import encrypt_text
from app.core.database import get_session
from app.main import app
from app.models.appointments import Appointment
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import Branch, ClinicSettings, Doctor, DoctorSchedule, Service
from app.models.crm import Lead, Patient
from app.models.identity import Clinic, Membership, User
from app.models.platform_api import ApiKey
from app.models.queue import CallJob, Campaign, ClinicTask
from app.models.voice_calls import PhoneNumber
from app.services.automations import (
    broadcast_doctor_delay,
    create_recall_campaign,
    schedule_due_reminders,
    schedule_visit_followups,
)
from app.services.crm import upsert_patient_and_lead
from app.services.inbound import schedule_missed_inbound_callback
from app.services.ingestion import ingest_lead_and_enqueue
from app.services.platform_api import hash_api_key
from app.services.queue_compliance import (
    check_dial_compliance,
    has_verified_lead_consent,
    process_queue_batch,
)
from app.services.templates import default_clinic_settings
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


def _setup_db(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}", poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            ca = Clinic(name="Clinic A", slug="clinic-a")
            cb = Clinic(name="Clinic B", slug="clinic-b")
            ua = User(email="admin-a@testmail.dev", password_hash=hash_password("password-12345"))
            ub = User(email="admin-b@testmail.dev", password_hash=hash_password("password-12345"))
            rec = User(email="rec-a@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([ca, cb, ua, ub, rec])
            await db.flush()
            db.add_all(
                [
                    Membership(user_id=ua.id, clinic_id=ca.id, role="clinic_admin"),
                    Membership(user_id=ub.id, clinic_id=cb.id, role="clinic_admin"),
                    Membership(user_id=rec.id, clinic_id=ca.id, role="receptionist"),
                ]
            )
            cfg = default_clinic_settings()
            cfg["calling_window_start"] = "00:00"
            cfg["calling_window_end"] = "23:59"
            db.add_all(
                [
                    ClinicSettings(clinic_id=ca.id, version=1, settings_json=cfg),
                    ClinicSettings(clinic_id=cb.id, version=1, settings_json=cfg),
                    Wallet(clinic_id=ca.id, balance_paise=100_000),
                    Wallet(clinic_id=cb.id, balance_paise=100_000),
                    PhoneNumber(
                        clinic_id=ca.id, did="+912240009999", channels=5, active=True, outbound_enabled=True
                    ),
                    ApiKey(
                        clinic_id=ca.id,
                        name="PubKey",
                        key_prefix="dc_live_test",
                        key_hash=hash_api_key("dc_live_secret_token_a"),
                        active=True,
                    ),
                ]
            )
            ba = Branch(clinic_id=ca.id, name="Main")
            db.add(ba)
            await db.flush()
            doc = Doctor(clinic_id=ca.id, name="Dr. Rao", specialty="Dental")
            svc = Service(
                clinic_id=ca.id, name="Checkup", specialty="Dental", post_care_after_hours=4
            )
            db.add_all([doc, svc])
            await db.flush()
            db.add(
                DoctorSchedule(
                    clinic_id=ca.id,
                    doctor_id=doc.id,
                    branch_id=ba.id,
                    weekday=datetime.now(UTC).weekday(),
                    start_time="09:00",
                    end_time="17:00",
                    slot_minutes=30,
                )
            )
            await db.commit()
            return ca.id, cb.id, ua.id, rec.id, ba.id, doc.id, svc.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_consent_proof_enforced_across_all_call_and_queue_paths(tmp_path):
    engine, sessions, (ca_id, cb_id, ua_id, rec_id, ba_id, doc_id, svc_id) = _setup_db(
        tmp_path, "consent_all.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        with TestClient(app) as client:
            headers_a = _login(client, "admin-a@testmail.dev")

            # 1. Manual staff_entered lead without consent_proof is stored, but cannot be called or campaigned
            manual = client.post(
                "/api/clinic/leads",
                headers=headers_a,
                json={
                    "name": "Manual Lead",
                    "phone": "9810001111",
                    "specialty": "Dental",
                    "consent_source": "staff_entered",
                },
            )
            assert manual.status_code == 201
            manual_lead = manual.json()
            assert manual_lead["consent_proof"] is None

            # UI Lead Call blocked (409)
            blocked_call = client.post(
                f"/api/clinic/leads/{manual_lead['id']}/call", headers=headers_a
            )
            assert blocked_call.status_code == 409

            # Campaign creation excludes leads missing consent_proof
            camp = client.post(
                "/api/clinic/campaigns",
                headers=headers_a,
                json={"name": "Unconsented Drive", "specialty": "Dental"},
            )
            assert camp.status_code == 201 and camp.json()["total_count"] == 0

            # Public API /api/v1/calls rejects whitespace proof, missing proof, or unconsented existing lead
            assert (
                client.post(
                    "/api/v1/calls",
                    json={"name": "Manual Lead", "phone": "9810001111"},
                    headers={"X-API-Key": "dc_live_secret_token_a"},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/v1/calls",
                    json={
                        "name": "Whitespace",
                        "phone": "9810002222",
                        "consent_source": "form",
                        "consent_proof": "   ",
                        "consent_at": "2026-12-15T10:00:00+00:00",
                    },
                    headers={"X-API-Key": "dc_live_secret_token_a"},
                ).status_code
                == 422
            )

            # Test call requires explicit confirmation AND never creates Patient/Lead consent rows
            assert (
                client.post("/api/calls/test", headers=headers_a, json={"phone": "9899998888"}).status_code
                == 422
            )
            p_count_before = asyncio.run(
                _count_rows(sessions, Patient, Patient.clinic_id == ca_id)
            )
            t_res = client.post(
                "/api/calls/test",
                headers=headers_a,
                json={"phone": "9899998888", "confirmed_own_or_test_number": True},
            )
            assert t_res.status_code == 201
            p_count_after = asyncio.run(
                _count_rows(sessions, Patient, Patient.clinic_id == ca_id)
            )
            assert p_count_before == p_count_after

            # Record explicit consent proof on manual lead -> now UI call succeeds
            rec_res = client.patch(
                f"/api/clinic/leads/{manual_lead['id']}/consent",
                headers=headers_a,
                json={
                    "consent_source": "staff_entered",
                    "consent_proof": "Signed paper intake #42",
                },
            )
            assert rec_res.status_code == 200
            assert rec_res.json()["consent_proof"] == "Signed paper intake #42"
            ok_call = client.post(
                f"/api/clinic/leads/{manual_lead['id']}/call", headers=headers_a
            )
            assert ok_call.status_code == 201

        async def check_compliance_and_automations():
            now = datetime.now(UTC)
            async with sessions() as db:
                # Ingestion rejects missing consent_proof
                with pytest.raises(ValueError, match="consent_proof"):
                    await ingest_lead_and_enqueue(
                        db,
                        clinic_id=ca_id,
                        name="NoProof",
                        phone="9822223333",
                        source="website",
                        consent_source="form",
                        consent_proof=None,
                    )

                # Create unconsented lead in Clinic A and a consented lead in Clinic B
                p_no_proof, l_no_proof, _ = await upsert_patient_and_lead(
                    db,
                    clinic_id=ca_id,
                    actor_user_id=ua_id,
                    name="No Proof Patient",
                    phone="9833334444",
                    source="manual",
                    consent_source="staff_entered",
                    consent_proof=None,
                )
                _p_b, l_b, _ = await upsert_patient_and_lead(
                    db,
                    clinic_id=cb_id,
                    actor_user_id=None,
                    name="Clinic B Patient",
                    phone="9844445555",
                    source="form",
                    consent_source="form",
                    consent_proof="form-b-1",
                )
                await db.flush()

                # Appointments for unconsented patient must NOT queue reminder, delay, review, post_care, or recall
                appt_rem = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    branch_id=ba_id,
                    patient_id=p_no_proof.id,
                    lead_id=l_no_proof.id,
                    service_id=svc_id,
                    slot_start=now + timedelta(hours=1),
                    slot_end=now + timedelta(hours=1, minutes=20),
                    status="booked",
                    source="staff",
                )
                appt_vis = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    branch_id=ba_id,
                    patient_id=p_no_proof.id,
                    lead_id=l_no_proof.id,
                    service_id=svc_id,
                    slot_start=now - timedelta(days=200),
                    slot_end=now - timedelta(days=200) + timedelta(minutes=20),
                    status="visited",
                    visited_at=now - timedelta(hours=3),
                    source="staff",
                )
                db.add_all([appt_rem, appt_vis])
                await db.flush()

                assert await schedule_due_reminders(db, now_utc=now) == 0
                delay_res = await broadcast_doctor_delay(
                    db, clinic_id=ca_id, doctor_id=doc_id, delay_minutes=30, now_utc=now
                )
                assert delay_res["count"] == 0
                assert await schedule_visit_followups(db, now_utc=now) == 0
                await create_recall_campaign(db, clinic_id=ca_id, name="Recall", inactive_days=180, now_utc=now)

                # Staff task created to verify consent instead of calling
                tasks = list(
                    (
                        await db.execute(
                            select(ClinicTask).where(
                                ClinicTask.clinic_id == ca_id,
                                ClinicTask.patient_id == p_no_proof.id,
                            )
                        )
                    ).scalars()
                )
                assert len(tasks) >= 1

                # Missed inbound callback blocked when lead lacks proof
                with pytest.raises(ValueError, match="consent"):
                    await schedule_missed_inbound_callback(
                        db, clinic_id=ca_id, lead_id=l_no_proof.id, patient_id=p_no_proof.id
                    )

                # check_dial_compliance blocks:
                # (a) missing proof
                j_no_proof = CallJob(
                    clinic_id=ca_id,
                    lead_id=l_no_proof.id,
                    patient_id=p_no_proof.id,
                    job_type="new_lead",
                    run_after=now - timedelta(minutes=1),
                )
                # (b) cross-clinic lead_id (Clinic B lead attached to Clinic A job)
                j_cross = CallJob(
                    clinic_id=ca_id,
                    lead_id=l_b.id,
                    patient_id=p_no_proof.id,
                    job_type="new_lead",
                    run_after=now - timedelta(minutes=1),
                )
                # (c) blank whitespace proof
                l_space = Lead(
                    clinic_id=ca_id,
                    patient_id=p_no_proof.id,
                    source="form",
                    consent_source="form",
                    consent_proof="   ",
                    consent_at=now,
                )
                db.add(l_space)
                await db.flush()
                j_space = CallJob(
                    clinic_id=ca_id,
                    lead_id=l_space.id,
                    patient_id=p_no_proof.id,
                    job_type="new_lead",
                    run_after=now - timedelta(minutes=1),
                )
                # (d) test_call confirmed by non-admin receptionist -> blocked
                j_bad_test = CallJob(
                    clinic_id=ca_id,
                    lead_id=None,
                    patient_id=None,
                    job_type="test_call",
                    run_after=now - timedelta(minutes=1),
                    payload_json={
                        "phone_enc": encrypt_text("+919855556666"),
                        "phone_hash": "abc",
                        "test_call_confirmed": True,
                        "confirmed_by_user_id": rec_id,
                        "confirmed_at": now.isoformat(),
                    },
                )
                db.add_all([j_no_proof, j_cross, j_space, j_bad_test])
                await db.flush()

                for j, expected_reason in (
                    (j_no_proof, "missing_consent"),
                    (j_cross, "missing_consent"),
                    (j_space, "missing_consent"),
                    (j_bad_test, "missing_test_confirmation"),
                ):
                    ok, reason, _ = await check_dial_compliance(db, job=j, now_utc=now)
                    assert ok is False and reason == expected_reason

                # (e) missing timestamp (consent_at=None) & invalid consent_source block compliance
                assert has_verified_lead_consent(
                    Lead(
                        clinic_id=ca_id,
                        patient_id=p_no_proof.id,
                        source="form",
                        consent_source="form",
                        consent_proof="form:valid-proof",
                        consent_at=None,
                    )
                ) is False
                assert has_verified_lead_consent(
                    Lead(
                        clinic_id=ca_id,
                        patient_id=p_no_proof.id,
                        source="form",
                        consent_source="unknown",
                        consent_proof="form:valid-proof",
                        consent_at=now,
                    )
                ) is False
                with db.no_autoflush:
                    l_space.consent_proof = "form:temp-proof"
                    l_space.consent_at = None
                    ok_ts, reason_ts, _ = await check_dial_compliance(db, job=j_space, now_utc=now)
                    assert ok_ts is False and reason_ts == "missing_consent"
                    l_space.consent_at = now
                    l_space.consent_source = "unknown"
                    ok_src, reason_src, _ = await check_dial_compliance(db, job=j_space, now_utc=now)
                    assert ok_src is False and reason_src == "missing_consent"
                    l_space.consent_source = "form"
                    l_space.consent_proof = "   "

                # Test job cancellation via campaign start when paused job lacks proof
                bad_camp = Campaign(clinic_id=ca_id, name="Paused Bad", status="draft", total_count=1)
                db.add(bad_camp)
                await db.flush()
                paused_job = CallJob(
                    clinic_id=ca_id,
                    campaign_id=bad_camp.id,
                    lead_id=l_no_proof.id,
                    patient_id=p_no_proof.id,
                    job_type="campaign",
                    status="paused",
                    run_after=now,
                )
                db.add(paused_job)
                await db.commit()

                # Worker batch cancels unconsented jobs & dials only the confirmed admin test_call + consented manual lead
                dialed_calls: list[str] = []

                async def fake_dial(job, _phone):
                    dialed_calls.append(job.job_type)
                    return "completed"

                res = await process_queue_batch(db, now_utc=now, limit=20, dial_fn=fake_dial)
                assert res["cancelled"] >= 4
                assert "test_call" in dialed_calls
                assert "new_lead" in dialed_calls

        asyncio.run(check_compliance_and_automations())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


async def _count_rows(sessions, model, cond) -> int:
    async with sessions() as db:
        return int(await db.scalar(select(func.count()).select_from(model).where(cond)) or 0)
