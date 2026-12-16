import asyncio
import base64
import hashlib
import hmac
import json
import time as _time
from datetime import UTC, datetime, timedelta

from app.core.auth import hash_password
from app.core.config import settings
from app.core.crypto import encrypt_text
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import Branch, ClinicSettings, Doctor, DoctorSchedule
from app.models.identity import Clinic, Membership, User
from app.models.ingestion import Integration
from app.models.queue import CallJob
from app.models.voice_calls import Call, Callback, PhoneNumber
from app.models.whatsapp import WhatsAppConfig
from app.services.appointments import (
    ConflictError,
    NotFoundError,
    book_appointment,
    cancel_appointment,
)
from app.services.billing import has_sufficient_balance
from app.services.crm import upsert_patient_and_lead
from app.services.inbound import schedule_missed_inbound_callback
from app.services.queue_compliance import process_queue_batch
from app.services.templates import default_clinic_settings
from app.services.voice_calls import VoicePipelineSession, verify_voicelink_raw_signature
from app.voice.media_bridge import CallMediaBridge
from app.voice.voicelink_client import VoiceLinkClient
from fastapi.testclient import TestClient
from sqlalchemy import func, select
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
            db.add(ClinicSettings(clinic_id=ca.id, version=1, settings_json=cfg))
            db.add(ClinicSettings(clinic_id=cb.id, version=1, settings_json=cfg))
            db.add(
                PhoneNumber(
                    clinic_id=ca.id, did="+912240007777", channels=2, active=True, outbound_enabled=True
                )
            )
            ba = Branch(clinic_id=ca.id, name="Branch A")
            bb = Branch(clinic_id=cb.id, name="Branch B")
            db.add_all([ba, bb])
            await db.flush()
            doc_a = Doctor(clinic_id=ca.id, name="Dr. A", specialty="Dental")
            db.add(doc_a)
            await db.flush()
            for wd in range(7):
                db.add(
                    DoctorSchedule(
                        clinic_id=ca.id,
                        doctor_id=doc_a.id,
                        branch_id=ba.id,
                        weekday=wd,
                        start_time="09:00",
                        end_time="17:00",
                        slot_minutes=30,
                    )
                )
            p1, l1, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="P1",
                phone="9876543210",
                source="form",
                consent_source="form",
                consent_proof="form-p1",
            )
            p2, l2, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="P2",
                phone="9876543211",
                source="form",
                consent_source="form",
                consent_proof="form-p2",
            )
            db.add(
                Integration(
                    clinic_id=ca.id,
                    provider="meta",
                    external_id="page-a",
                    token_enc=encrypt_text("tok-a"),
                    active=True,
                )
            )
            db.add(
                Integration(
                    clinic_id=cb.id,
                    provider="meta",
                    external_id="page-b",
                    token_enc=encrypt_text("tok-b"),
                    active=True,
                )
            )
            db.add(
                WhatsAppConfig(
                    clinic_id=ca.id,
                    phone_number_id="111",
                    token_enc=encrypt_text("t-a"),
                    app_secret_enc=encrypt_text("secret-clinic-a-1234"),
                    verify_token_hash="ha",
                    active=True,
                )
            )
            db.add(
                WhatsAppConfig(
                    clinic_id=cb.id,
                    phone_number_id="222",
                    token_enc=encrypt_text("t-b"),
                    app_secret_enc=encrypt_text("secret-clinic-b-1234"),
                    verify_token_hash="hb",
                    active=True,
                )
            )
            await db.commit()
            return ca.id, cb.id, ba.id, bb.id, doc_a.id, p1.id, l1.id, p2.id, l2.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_voicelink_settings_absolute_urls_and_two_way_audio(tmp_path):
    engine, sessions, (ca_id, _cb_id, _ba_id, _bb_id, _doc_id, p1_id, l1_id, _p2, _l2) = _setup_db(
        tmp_path, "audit_vl.db"
    )
    orig_tok = settings.VOICELINK_API_TOKEN
    orig_cid = settings.VOICELINK_CLIENT_ID
    orig_base = settings.public_base_url
    try:
        settings.VOICELINK_API_TOKEN = ""
        settings.VOICELINK_CLIENT_ID = ""
        assert VoiceLinkClient(settings).configured() is False

        settings.VOICELINK_API_TOKEN = "vl-token"
        settings.VOICELINK_CLIENT_ID = "42"
        settings.public_base_url = "https://clinicapp.bsgdigitalmedia.com"
        assert VoiceLinkClient(settings).configured() is True

        captured_urls = {}

        async def test_dial_urls():
            async with sessions() as db:
                assert await has_sufficient_balance(db, ca_id) is False
                db.add(Wallet(clinic_id=ca_id, balance_paise=100_000))
                job = CallJob(
                    clinic_id=ca_id,
                    lead_id=l1_id,
                    patient_id=p1_id,
                    job_type="new_lead",
                    run_after=datetime.now(UTC),
                )
                db.add(job)
                await db.commit()

                from app.voice.voicelink_client import voicelink_client

                orig_add_lead = voicelink_client.add_lead

                async def fake_add_lead(**kwargs):
                    captured_urls.update(kwargs)
                    return {"success": True, "status": 200, "data": {"outbound_queue_id": "q-1"}}

                voicelink_client.add_lead = fake_add_lead
                try:
                    await process_queue_batch(db, now_utc=datetime.now(UTC), limit=5)
                finally:
                    voicelink_client.add_lead = orig_add_lead

        asyncio.run(test_dial_urls())
        assert captured_urls["websocket_url"].startswith("wss://clinicapp.bsgdigitalmedia.com/api/voicelink/stream?")
        assert "hook_key=" not in captured_urls["websocket_url"]
        assert "token=" in captured_urls["websocket_url"]
        assert captured_urls["webhook_url"] == "https://clinicapp.bsgdigitalmedia.com/api/voicelink/webhook"

        # Two-way audio simulation through CallMediaBridge + VoicePipelineSession
        async def two_way_audio():
            sent_frames = []

            class FakeWS:
                async def send_text(self, text: str):
                    sent_frames.append(json.loads(text))

                async def receive(self):
                    await asyncio.sleep(0.05)
                    return {"type": "websocket.disconnect"}

            bridge = CallMediaBridge(FakeWS(), dialect="voicelink")
            bridge.stream_id = "stream-1"
            bridge.ready.set()

            async def echo_ulaw(audio: bytes) -> bytes:
                return b"\x7f" * len(audio)

            session = VoicePipelineSession(
                system_prompt="hi",
                tool_definitions=[],
                tool_executor=lambda _n, _a: asyncio.sleep(0),  # type: ignore[arg-type]
                on_caller_audio=echo_ulaw,
            )
            session.attach_bridge(bridge)
            await bridge.input_queue.put((_time.monotonic(), b"\xff" * 160, False))
            in_t = asyncio.create_task(bridge.input_worker())
            out_t = asyncio.create_task(bridge.output_worker())
            await asyncio.sleep(0.08)
            await bridge.close()
            await session.close()
            for t in (in_t, out_t):
                t.cancel()
            assert session.caller_audio_bytes == 160
            assert session.agent_audio_bytes == 160
            assert any(f.get("event") == "media" and base64.b64decode(f["media"]["payload"]) == b"\x7f" * 160 for f in sent_frames)

        asyncio.run(two_way_audio())
    finally:
        settings.VOICELINK_API_TOKEN = orig_tok
        settings.VOICELINK_CLIENT_ID = orig_cid
        settings.public_base_url = orig_base
        asyncio.run(engine.dispose())


def test_meta_mixed_page_isolation_ssrf_appointments_crm_dates_and_replay(tmp_path):
    engine, sessions, (ca_id, _cb_id, ba_id, bb_id, doc_a_id, p1_id, _l1_id, p2_id, l2_id) = _setup_db(
        tmp_path, "audit_sec.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        with TestClient(app) as client:
            # Cross-clinic mixed-page Meta webhook: Clinic A's secret must NOT authorize page-b
            mixed_payload = {
                "entry": [
                    {"id": "page-a", "changes": []},
                    {"id": "page-b", "changes": [{"value": {"leadgen_id": "lg-b"}}]},
                ]
            }
            raw = json.dumps(mixed_payload).encode("utf-8")
            sig_a = hmac.new(b"secret-clinic-a-1234", raw, hashlib.sha256).hexdigest()
            res = client.post(
                "/api/hooks/meta/webhook",
                content=raw,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig_a}"},
            )
            assert res.status_code == 200 and res.json()["ingested"] == 0

            headers_a = _login(client, "admin-a@testmail.dev")
            # Invalid date filter returns 422, not 500
            assert client.get("/api/clinic/leads?date_from=not-a-date").status_code == 422

            # Outbound webhook SSRF rejection
            assert (
                client.post(
                    "/api/clinic/outbound-webhooks",
                    json={"url": "http://169.254.169.254/latest/meta-data", "secret": "secret-12345"},
                    headers=headers_a,
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/api/clinic/outbound-webhooks",
                    json={"url": "https://127.0.0.1/hook", "secret": "secret-12345"},
                    headers=headers_a,
                ).status_code
                == 400
            )

            # WhatsApp review_link & delay_minutes template vars accepted
            tpl = client.put(
                "/api/clinic/whatsapp/templates",
                json={
                    "message_type": "review_request",
                    "meta_name": "review_tpl",
                    "language": "en_US",
                    "variables": ["review_link"],
                },
                headers=headers_a,
            )
            assert tpl.status_code == 200

        # Appointments integrity & VoiceLink replay checks
        async def check_appts_and_replay():
            async with sessions() as db:
                slot = datetime.now(UTC).replace(hour=4, minute=30, second=0, microsecond=0) + timedelta(days=1)
                # Mismatched lead_id (belongs to P2, booking for P1) -> NotFoundError
                try:
                    await book_appointment(
                        db,
                        clinic_id=ca_id,
                        actor_user_id=None,
                        doctor_id=doc_a_id,
                        patient_id=p1_id,
                        lead_id=l2_id,
                        branch_id=ba_id,
                        slot_start=slot,
                    )
                    raise AssertionError("Expected NotFoundError for mismatched lead")
                except NotFoundError:
                    pass

                # Foreign branch_id (belongs to Clinic B) -> NotFoundError
                try:
                    await book_appointment(
                        db,
                        clinic_id=ca_id,
                        actor_user_id=None,
                        doctor_id=doc_a_id,
                        patient_id=p2_id,
                        lead_id=l2_id,
                        branch_id=bb_id,
                        slot_start=slot,
                    )
                    raise AssertionError("Expected NotFoundError for foreign branch")
                except NotFoundError:
                    pass

                appt = await book_appointment(
                    db,
                    clinic_id=ca_id,
                    actor_user_id=None,
                    doctor_id=doc_a_id,
                    patient_id=p2_id,
                    lead_id=l2_id,
                    branch_id=ba_id,
                    slot_start=slot,
                )
                await cancel_appointment(db, clinic_id=ca_id, appointment_id=appt.id)
                try:
                    await cancel_appointment(db, clinic_id=ca_id, appointment_id=appt.id)
                    raise AssertionError("Expected ConflictError on closed appointment")
                except ConflictError:
                    pass

                # Idempotent missed inbound callback
                call = Call(
                    clinic_id=ca_id,
                    lead_id=l2_id,
                    patient_id=p2_id,
                    direction="inbound",
                    call_type="inbound",
                    status="no_answer",
                )
                db.add(call)
                await db.flush()
                await schedule_missed_inbound_callback(
                    db, clinic_id=ca_id, lead_id=l2_id, patient_id=p2_id, call_id=call.id
                )
                await schedule_missed_inbound_callback(
                    db, clinic_id=ca_id, lead_id=l2_id, patient_id=p2_id, call_id=call.id
                )
                cb_count = await db.scalar(
                    select(func.count()).select_from(Callback).where(Callback.call_id == call.id)
                )
                assert cb_count == 1

                # VoiceLink raw body + replay guard
                now_ts = str(int(_time.time()))
                body_bytes = b'{"call_id":"c1","status":"completed"}'
                raw_sig = hmac.new(
                    settings.jwt_secret.get_secret_value().encode() if settings.jwt_secret else b"dev-only-jwt-secret-change-me-32-chars",
                    f"{now_ts}.".encode() + body_bytes,
                    hashlib.sha256,
                ).hexdigest()
                # Note: signing_key() fallback is used when VOICELINK_API_TOKEN is empty
                from app.core.auth import signing_key

                raw_sig = hmac.new(
                    signing_key().encode("utf-8"),
                    f"{now_ts}.".encode() + body_bytes,
                    hashlib.sha256,
                ).hexdigest()
                assert (
                    verify_voicelink_raw_signature(
                        raw_body=body_bytes, signature=raw_sig, timestamp=now_ts, event_id="ev-1"
                    )
                    is True
                )
                # Replay of same event_id must fail
                assert (
                    verify_voicelink_raw_signature(
                        raw_body=body_bytes, signature=raw_sig, timestamp=now_ts, event_id="ev-1"
                    )
                    is False
                )

        asyncio.run(check_appts_and_replay())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())
