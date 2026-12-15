import asyncio
from datetime import UTC, datetime, timedelta

from app.core.database import get_session
from app.main import app
from app.models.appointments import Appointment
from app.models.base import Base
from app.models.clinic_setup import ClinicSettings, Doctor
from app.models.crm import Lead, Patient
from app.models.identity import Clinic
from app.models.queue import CallJob
from app.models.voice_calls import Callback, PhoneNumber
from app.services.inbound import handle_inbound_call, should_ai_answer_inbound
from app.services.templates import default_clinic_settings
from app.services.voice_calls import hook_signature, inbound_hook_signature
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
            clinic = Clinic(name="Care Clinic", slug="care-clinic")
            db.add(clinic)
            await db.flush()
            cfg = default_clinic_settings()
            cfg["inbound_mode"] = "always_ai"
            db.add(ClinicSettings(clinic_id=clinic.id, version=1, settings_json=cfg))
            db.add(
                PhoneNumber(
                    clinic_id=clinic.id,
                    did="+912240001111",
                    channels=2,
                    active=True,
                    inbound_enabled=True,
                )
            )
            doc = Doctor(clinic_id=clinic.id, name="Dr. Mehta", specialty="Dental")
            db.add(doc)
            await db.commit()
            return clinic.id, doc.id

    clinic_id, doctor_id = asyncio.run(seed())
    return engine, sessions, clinic_id, doctor_id


def test_inbound_new_and_existing_caller_api(tmp_path):
    engine, sessions, clinic_id, doctor_id = _setup_db(tmp_path, "inbound_api.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        client = TestClient(app)
        did = "+912240001111"

        bad = client.post(
            "/api/voicelink/inbound?hook_key=invalid-signature-1234",
            json={"did": did, "caller_phone": "9876543210"},
        )
        assert bad.status_code == 403

        sig = inbound_hook_signature(did)
        first = client.post(
            f"/api/voicelink/inbound?hook_key={sig}",
            json={"did": did, "caller_phone": "9876543210", "call_sid": "vl-in-1"},
        )
        assert first.status_code == 200
        body1 = first.json()
        assert body1["handled_by"] == "ai_receptionist"
        assert body1["is_new_caller"] is True
        assert body1["upcoming_appointment_ids"] == []
        patient_id = body1["patient_id"]
        lead_id = body1["lead_id"]

        async def check_and_add_appt():
            async with sessions() as db:
                lead = await db.get(Lead, lead_id)
                patient = await db.get(Patient, patient_id)
                assert patient is not None
                assert lead is not None
                assert lead.source == "inbound_call"
                assert lead.consent_source == "called_us"
                slot_start = datetime.now(UTC) + timedelta(days=1)
                appt = Appointment(
                    clinic_id=clinic_id,
                    patient_id=patient.id,
                    lead_id=lead.id,
                    doctor_id=doctor_id,
                    slot_start=slot_start,
                    slot_end=slot_start + timedelta(minutes=20),
                    status="booked",
                )
                db.add(appt)
                await db.commit()
                return appt.id

        appt_id = asyncio.run(check_and_add_appt())

        second = client.post(
            f"/api/voicelink/inbound?hook_key={sig}",
            json={"did": did, "caller_phone": "+919876543210", "call_sid": "vl-in-2"},
        )
        assert second.status_code == 200
        body2 = second.json()
        assert body2["is_new_caller"] is False
        assert appt_id in body2["upcoming_appointment_ids"]
        assert "# Upcoming Appointments" in body2["prompt"]
        assert appt_id in body2["prompt"]

        # Missed / dropped inbound status via webhook schedules a 5-min callback
        call_id = body2["call_id"]
        wh_sig = hook_signature(call_id)
        wh = client.post(
            f"/api/voicelink/webhook?hook_key={wh_sig}",
            json={"call_id": call_id, "status": "no_answer", "duration_sec": 0},
        )
        assert wh.status_code == 200

        async def check_callback():
            async with sessions() as db:
                jobs = list(
                    (
                        await db.execute(
                            select(CallJob).where(
                                CallJob.clinic_id == clinic_id, CallJob.job_type == "callback"
                            )
                        )
                    ).scalars()
                )
                cbs = list(
                    (
                        await db.execute(select(Callback).where(Callback.clinic_id == clinic_id))
                    ).scalars()
                )
                assert len(jobs) == 1
                assert len(cbs) == 1
                assert jobs[0].lead_id == lead_id
                assert cbs[0].call_id == call_id

        asyncio.run(check_callback())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_inbound_modes_and_direct_missed_callback(tmp_path):
    engine, sessions, _clinic_id, _ = _setup_db(tmp_path, "inbound_modes.db")

    cfg = default_clinic_settings()
    cfg["calling_window"] = {"days": [0, 1, 2, 3, 4, 5, 6], "start_hour": 9, "end_hour": 20}

    # 10:00 IST = 04:30 UTC (inside 09:00-20:00 IST), 22:00 IST = 16:30 UTC (outside)
    inside_utc = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)
    outside_utc = datetime(2026, 12, 15, 16, 30, tzinfo=UTC)

    cfg["inbound_mode"] = "always_ai"
    assert should_ai_answer_inbound(cfg, now_utc=inside_utc, staff_busy=False) == (True, "always_ai")

    cfg["inbound_mode"] = "after_hours_only"
    assert should_ai_answer_inbound(cfg, now_utc=inside_utc) == (False, "within_clinic_hours_staff")
    assert should_ai_answer_inbound(cfg, now_utc=outside_utc) == (True, "after_hours_only")

    cfg["inbound_mode"] = "when_staff_busy"
    assert should_ai_answer_inbound(cfg, staff_busy=False) == (False, "staff_available")
    assert should_ai_answer_inbound(cfg, staff_busy=True) == (True, "staff_busy")

    async def run_missed():
        async with sessions() as db:
            now = datetime(2026, 12, 15, 5, 0, tzinfo=UTC)
            res = await handle_inbound_call(
                db,
                did="+912240001111",
                caller_phone="9988776655",
                missed=True,
                now_utc=now,
            )
            await db.commit()
            assert res["handled_by"] == "missed_callback"
            job = await db.get(CallJob, res["callback_job_id"])
            cb = await db.get(Callback, res["callback_id"])
            assert job is not None and job.job_type == "callback"
            assert cb is not None and cb.status == "pending"
            run_after = job.run_after.replace(tzinfo=UTC) if job.run_after.tzinfo is None else job.run_after
            assert int((run_after - now).total_seconds()) == 300

    try:
        asyncio.run(run_missed())
    finally:
        asyncio.run(engine.dispose())
