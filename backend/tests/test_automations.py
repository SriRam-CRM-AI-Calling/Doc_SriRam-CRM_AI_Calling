import asyncio
from datetime import UTC, datetime, timedelta

from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.appointments import Appointment
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import ClinicSettings, Doctor, Service
from app.models.identity import Clinic, Membership, User
from app.models.queue import CallJob
from app.models.voice_calls import PhoneNumber
from app.models.whatsapp import WhatsAppConfig, WhatsAppMessage, WhatsAppTemplate
from app.services.automations import schedule_due_reminders, schedule_visit_followups
from app.services.crm import upsert_patient_and_lead
from app.services.queue_compliance import process_queue_batch
from app.services.templates import default_clinic_settings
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
            cfg = default_clinic_settings()
            cfg["calling_window_start"] = "00:00"
            cfg["calling_window_end"] = "23:59"
            cfg["duty_doctor_number"] = "+919800000001"
            cfg["review_link"] = "https://g.page/r/care-clinic/review"
            db.add(ClinicSettings(clinic_id=ca.id, version=1, settings_json=cfg))
            db.add(Wallet(clinic_id=ca.id, balance_paise=100_000))
            db.add(
                PhoneNumber(
                    clinic_id=ca.id,
                    did="+912240002222",
                    channels=4,
                    active=True,
                    outbound_enabled=True,
                )
            )
            doc = Doctor(clinic_id=ca.id, name="Dr. Rao", specialty="Dental")
            svc = Service(
                clinic_id=ca.id,
                name="Root Canal",
                specialty="Dental",
                fee_min=3000,
                fee_max=5000,
                post_care_after_hours=48,
            )
            db.add_all([doc, svc])
            await db.flush()

            p1, l1, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="Asha",
                phone="+919876543210",
                source="form",
                consent_source="form",
                consent_proof="form-asha",
            )
            p2, l2, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="Ravi",
                phone="+919876543211",
                source="form",
                consent_source="form",
                consent_proof="form-ravi",
            )
            db.add(
                WhatsAppConfig(
                    clinic_id=ca.id,
                    phone_number_id="12345",
                    token_enc="enc",
                    app_secret_enc="sec",
                    verify_token_hash="hash",
                    active=True,
                )
            )
            db.add(
                WhatsAppTemplate(
                    clinic_id=ca.id,
                    message_type="delay_notice",
                    meta_name="delay_notice_v1",
                    language="en",
                    variables=[],
                )
            )
            db.add(
                WhatsAppTemplate(
                    clinic_id=ca.id,
                    message_type="review_request",
                    meta_name="review_request_v1",
                    language="en",
                    variables=[],
                )
            )
            await db.commit()
            return ca.id, cb.id, ua.id, ub.id, doc.id, svc.id, p1.id, l1.id, p2.id, l2.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_reminder_and_delay_broadcast(tmp_path):
    engine, sessions, (ca_id, _cb_id, _ua_id, _ub_id, doc_id, svc_id, p1_id, l1_id, p2_id, l2_id) = _setup_db(
        tmp_path, "m13_a.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        now = datetime.now(UTC)

        async def seed_appts():
            async with sessions() as db:
                a1 = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    patient_id=p1_id,
                    lead_id=l1_id,
                    service_id=svc_id,
                    slot_start=now + timedelta(hours=2),
                    slot_end=now + timedelta(hours=2, minutes=20),
                    status="booked",
                )
                a2 = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    patient_id=p2_id,
                    lead_id=l2_id,
                    service_id=svc_id,
                    slot_start=now + timedelta(hours=4),
                    slot_end=now + timedelta(hours=4, minutes=20),
                    status="confirmed",
                )
                db.add_all([a1, a2])
                await db.commit()
                created = await schedule_due_reminders(db, now_utc=now)
                again = await schedule_due_reminders(db, now_utc=now)
                await db.commit()
                assert created == 1
                assert again == 0

                # Ensure at least one appointment sits on today's IST date even after 20:00 IST.
                from app.services.appointments import IST

                ist_now = now.astimezone(IST)
                if (a1.slot_start.astimezone(IST).date() != ist_now.date()):
                    same_day_slot = ist_now.replace(hour=23, minute=55, second=0, microsecond=0).astimezone(UTC)
                    db.add(
                        Appointment(
                            clinic_id=ca_id,
                            doctor_id=doc_id,
                            patient_id=p2_id,
                            lead_id=l2_id,
                            service_id=svc_id,
                            slot_start=same_day_slot,
                            slot_end=same_day_slot + timedelta(minutes=15),
                            status="booked",
                        )
                    )
                    await db.commit()
                return a1.id, a2.id

        asyncio.run(seed_appts())

        with TestClient(app) as client:
            headers = _login(client, "admin-a@testmail.dev")
            res = client.post(
                f"/api/clinic/doctors/{doc_id}/delay-broadcast",
                json={"delay_minutes": 45},
                headers=headers,
            )
        assert res.status_code == 200
        body = res.json()
        assert body["count"] >= 1
        first_wa_id = body["items"][0]["whatsapp_message_id"]
        assert first_wa_id is not None

        async def verify_delay_read_skip():
            async with sessions() as db:
                wa = await db.get(WhatsAppMessage, first_wa_id)
                assert wa is not None
                wa.status = "read"
                await db.commit()
                summary = await process_queue_batch(db, now_utc=now + timedelta(minutes=15), limit=20)
                await db.commit()
                assert summary["cancelled"] >= 1
                jobs = list(
                    (
                        await db.execute(
                            select(CallJob).where(
                                CallJob.clinic_id == ca_id, CallJob.job_type == "delay"
                            )
                        )
                    ).scalars()
                )
                assert any(j.last_error == "whatsapp_read" and j.status == "cancelled" for j in jobs)

        asyncio.run(verify_delay_read_skip())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_post_care_review_recall_and_clinic_isolation(tmp_path):
    engine, sessions, (ca_id, _cb_id, _ua_id, _ub_id, doc_id, svc_id, p1_id, l1_id, p2_id, l2_id) = _setup_db(
        tmp_path, "m13_b.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        now = datetime.now(UTC)

        async def seed_visited():
            async with sessions() as db:
                recent_visit = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    patient_id=p1_id,
                    lead_id=l1_id,
                    service_id=svc_id,
                    slot_start=now - timedelta(hours=2),
                    slot_end=now - timedelta(hours=1),
                    status="visited",
                    visited_at=now - timedelta(hours=1),
                )
                old_visit = Appointment(
                    clinic_id=ca_id,
                    doctor_id=doc_id,
                    patient_id=p2_id,
                    lead_id=l2_id,
                    service_id=svc_id,
                    slot_start=now - timedelta(days=200),
                    slot_end=now - timedelta(days=200) + timedelta(minutes=20),
                    status="visited",
                    visited_at=now - timedelta(days=200),
                )
                db.add_all([recent_visit, old_visit])
                await db.commit()
                created = await schedule_visit_followups(db, now_utc=now)
                await db.commit()
                assert created == 2
                return recent_visit.id

        appt_id = asyncio.run(seed_visited())
        with TestClient(app) as client:
            headers_a = _login(client, "admin-a@testmail.dev")

            # Post-care urgent alert + task
            pc = client.post(
                "/api/clinic/automations/post-care",
                json={
                    "patient_id": p1_id,
                    "appointment_id": appt_id,
                    "pain_score": 8,
                    "fever": True,
                    "bleeding": True,
                    "medicine_taken": False,
                    "notes": "Severe pain and bleeding",
                },
                headers=headers_a,
            )
            assert pc.status_code == 200
            assert pc.json()["urgent"] is True
            task_id = pc.json()["task_id"]
            assert task_id is not None
            assert pc.json()["alert_id"] is not None

            # Review 5 -> WhatsApp review link; Review 2 -> private complaint task
            r_good = client.post(
                "/api/clinic/automations/review",
                json={"patient_id": p1_id, "appointment_id": appt_id, "rating": 5},
                headers=headers_a,
            )
            assert r_good.status_code == 200
            assert r_good.json()["action"] == "whatsapp_review_link"

            r_bad = client.post(
                "/api/clinic/automations/review",
                json={"patient_id": p1_id, "appointment_id": appt_id, "rating": 2, "feedback": "Long wait"},
                headers=headers_a,
            )
            assert r_bad.status_code == 200
            assert r_bad.json()["action"] == "private_complaint_task"
            assert r_bad.json()["task_id"] is not None

            # Recall campaign
            rec = client.post(
                "/api/clinic/automations/recall-campaigns",
                json={"name": "6M Scaling Recall", "inactive_days": 180, "service_id": svc_id},
                headers=headers_a,
            )
            assert rec.status_code == 201
            assert rec.json()["total_count"] == 1

        # Cross-clinic isolation check: Clinic B sees 0 tasks/alerts and gets 404 resolving Clinic A's task
        with TestClient(app) as client_b:
            headers_b = _login(client_b, "admin-b@testmail.dev")
            b_tasks = client_b.get("/api/clinic/tasks", headers=headers_b)
            assert b_tasks.status_code == 200 and b_tasks.json()["items"] == []
            b_alerts = client_b.get("/api/clinic/alerts", headers=headers_b)
            assert b_alerts.status_code == 200 and b_alerts.json()["items"] == []
            b_resolve = client_b.post(f"/api/clinic/tasks/{task_id}/resolve", headers=headers_b)
            assert b_resolve.status_code == 404
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
