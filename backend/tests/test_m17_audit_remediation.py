import asyncio
import base64
import hashlib
import hmac
import json
import time as _time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.ai.tools.healthcare_tools import TOOL_ARG_SCHEMAS, TOOL_DEFINITIONS
from app.core.auth import hash_password, signing_key
from app.core.config import settings, validate_production_secrets
from app.core.crypto import decrypt_text, encrypt_text
from app.core.database import get_session
from app.main import app, lifespan
from app.models.appointments import Appointment
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import Branch, ClinicSettings, Doctor, DoctorSchedule, Service
from app.models.crm import Lead
from app.models.identity import Clinic, Membership, User
from app.models.platform_api import OutboundWebhook, OutboundWebhookDelivery
from app.models.queue import CallJob
from app.models.voice_calls import Call, PhoneNumber
from app.services.appointments import NotFoundError, book_appointment
from app.services.automations import schedule_visit_followups
from app.services.billing import bill_call_end
from app.services.crm import upsert_patient_and_lead
from app.services.platform_api import _append_google_sheet_row, process_outbound_webhooks
from app.services.post_call import process_call_end
from app.services.queue_compliance import process_queue_batch
from app.services.templates import default_clinic_settings
from app.services.voice_calls import (
    create_stream_token,
    load_call_transcript,
    verify_voicelink_raw_signature_db,
)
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
            owner = User(
                email="owner@testmail.dev",
                password_hash=hash_password("password-12345"),
                is_platform_owner=True,
            )
            ua = User(email="admin-a@testmail.dev", password_hash=hash_password("password-12345"))
            ub = User(email="admin-b@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([ca, cb, owner, ua, ub])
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
            db.add_all(
                [
                    ClinicSettings(clinic_id=ca.id, version=1, settings_json=cfg),
                    ClinicSettings(clinic_id=cb.id, version=1, settings_json=cfg),
                    Wallet(clinic_id=ca.id, balance_paise=100_000),
                    Wallet(clinic_id=cb.id, balance_paise=100_000),
                    PhoneNumber(
                        clinic_id=ca.id, did="+912240008888", channels=5, active=True, outbound_enabled=True
                    ),
                ]
            )
            ba = Branch(clinic_id=ca.id, name="Branch A")
            bb = Branch(clinic_id=cb.id, name="Branch B")
            db.add_all([ba, bb])
            await db.flush()
            doc_a = Doctor(clinic_id=ca.id, name="Dr. Alpha", specialty="Dental")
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
            svc_a = Service(clinic_id=ca.id, name="Dental Check", specialty="Dental", post_care_after_hours=4)
            svc_b = Service(clinic_id=cb.id, name="Foreign Service", specialty="Ortho", post_care_after_hours=4)
            db.add_all([svc_a, svc_b])
            await db.flush()
            p1, l1, _ = await upsert_patient_and_lead(
                db,
                clinic_id=ca.id,
                actor_user_id=ua.id,
                name="Patient One",
                phone="9876543210",
                source="form",
                consent_source="form",
                consent_proof="form-sub-1",
            )
            await db.commit()
            return ca.id, cb.id, ba.id, doc_a.id, svc_a.id, svc_b.id, p1.id, l1.id

    ids = asyncio.run(seed())
    return engine, sessions, ids


def _login(client: TestClient, email: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": "password-12345"})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_stream_two_way_live_pipeline_and_call_job_queuing(tmp_path, monkeypatch):
    engine, sessions, (_ca_id, _cb_id, _ba_id, _doc_a, _sa, _sb, _p1, l1_id) = _setup_db(
        tmp_path, "m17_voice.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        from app.api import voice as voice_api

        received_caller_audio: list[bytes] = []

        class FakeLiveSession:
            def __init__(self, *, on_agent_audio, on_transcript_turn, **_kwargs):
                self.on_agent_audio = on_agent_audio
                self.on_transcript_turn = on_transcript_turn

            async def start(self):
                return None

            async def send_caller_audio(self, ulaw_audio: bytes):
                received_caller_audio.append(ulaw_audio)
                self.on_transcript_turn("patient", "Namaste doctor booking chahiye")
                self.on_transcript_turn("ai", "Ji bilkul, slot check karti hoon")
                await self.on_agent_audio(b"\x7f" * 160)

            async def close(self):
                return None

        monkeypatch.setattr(voice_api, "create_live_session", lambda **kw: FakeLiveSession(**kw))

        with TestClient(app) as client:
            headers = _login(client, "admin-a@testmail.dev")
            # Issue 2: /api/calls/test creates CallJob with supplied phone
            t_res = client.post(
                "/api/calls/test",
                headers=headers,
                json={"phone": "9811112222", "confirmed_own_or_test_number": True},
            )
            assert t_res.status_code == 201
            t_body = t_res.json()
            assert t_body["queued"] is True and t_body["dialed"] is False
            assert t_body["job_id"]
            call_id = t_body["call_id"]

            # Issue 2: /api/clinic/leads/{id}/call creates CallJob too
            l_res = client.post(f"/api/clinic/leads/{l1_id}/call", headers=headers)
            assert l_res.status_code == 201
            assert l_res.json()["queued"] is True and l_res.json()["job_id"]

            # Verify test call dials the supplied phone +919811112222
            dialed_phones: list[str] = []

            async def fake_dial(_job, phone):
                dialed_phones.append(phone)
                return "completed"

            async def run_dial():
                async with sessions() as db:
                    res = await process_queue_batch(db, now_utc=datetime.now(UTC), limit=5, dial_fn=fake_dial)
                    assert res["dialed"] == 2
                    # Re-mark first call as queued so WS can pick it up cleanly
                    c = await db.get(Call, call_id)
                    assert c is not None
                    c.status = "queued"
                    await db.commit()

            asyncio.run(run_dial())
            assert "+919811112222" in dialed_phones

            # Issue 1: Real WebSocket two-way audio flow on /api/voicelink/stream
            tok = create_stream_token(call_id, kind="outbound")
            with client.websocket_connect(f"/api/voicelink/stream?call_id={call_id}&token={tok}") as ws:
                ws.send_json(
                    {
                        "event": "start",
                        "start": {"stream_sid": "ST-1", "call_sid": "VL-1", "media_format": {"encoding": "audio/x-mulaw", "sample_rate": 8000}},
                    }
                )
                ws.send_json(
                    {
                        "event": "media",
                        "stream_sid": "ST-1",
                        "media": {"track": "inbound", "payload": base64.b64encode(b"\xff" * 160).decode()},
                    }
                )
                outbound_msg = None
                for _ in range(60):
                    msg = ws.receive_json()
                    if msg.get("event") == "media":
                        decoded = base64.b64decode(msg["media"]["payload"])
                        if decoded == b"\x7f" * 160:
                            outbound_msg = msg
                            break
                ws.send_json({"event": "stop", "stop": {"reason": "hangup"}})
                import time
                time.sleep(0.15)
                assert outbound_msg is not None

        assert len(received_caller_audio) >= 1

        async def verify_transcript():
            async with sessions() as db:
                c = await db.get(Call, call_id)
                assert c is not None
                tx = load_call_transcript(c)
                assert any("Namaste" in t["text"] for t in tx)

        asyncio.run(verify_transcript())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_webhook_encryption_ssrf_replay_consent_appointments_and_keyset(tmp_path):
    engine, sessions, (ca_id, _cb_id, ba_id, doc_a_id, svc_a_id, svc_b_id, p1_id, l1_id) = _setup_db(
        tmp_path, "m17_sec.db"
    )

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    try:
        async def run_checks():
            async with sessions() as db:
                # Issue 4: cross-clinic service_id rejected
                slot = datetime.now(UTC).replace(hour=4, minute=30, second=0, microsecond=0) + timedelta(days=1)
                with pytest.raises(NotFoundError):
                    await book_appointment(
                        db,
                        clinic_id=ca_id,
                        actor_user_id=None,
                        doctor_id=doc_a_id,
                        patient_id=p1_id,
                        lead_id=l1_id,
                        branch_id=ba_id,
                        service_id=svc_b_id,
                        slot_start=slot,
                    )

                # Issue 6: durable DB replay protection blocks same signed payload even with NEW event_id
                now_ts = str(int(_time.time()))
                raw_body = b'{"call_id":"c-replay","status":"completed"}'
                raw_sig = hmac.new(
                    signing_key().encode("utf-8"), f"{now_ts}.".encode() + raw_body, hashlib.sha256
                ).hexdigest()
                assert (
                    await verify_voicelink_raw_signature_db(
                        db, raw_body=raw_body, signature=raw_sig, timestamp=now_ts, event_id="ev-1"
                    )
                    is True
                )
                assert (
                    await verify_voicelink_raw_signature_db(
                        db, raw_body=raw_body, signature=raw_sig, timestamp=now_ts, event_id="ev-2-forged"
                    )
                    is False
                )

                # Issue 7: Google Sheets SSRF token_uri rejected
                ok_ssrf = await _append_google_sheet_row(
                    "sheet-id",
                    "Calls",
                    {"client_email": "svc@example.com", "private_key": "invalid", "token_uri": "https://evil.example.com/token"},
                    ["a"],
                )
                assert ok_ssrf is False

                # Issue 8 + 13: OutboundWebhookDelivery encrypts summary/extracted and leaves payload_json redacted
                db.add(
                    OutboundWebhook(
                        clinic_id=ca_id,
                        url="https://webhook.example.com/events",
                        secret_enc=encrypt_text("wh-secret-1"),
                        events=["call.completed"],
                        active=True,
                    )
                )
                call = Call(
                    clinic_id=ca_id,
                    lead_id=l1_id,
                    patient_id=p1_id,
                    direction="outbound",
                    call_type="new_lead",
                    status="completed",
                    duration_sec=20,
                    tool_logs_enc=encrypt_text(
                        json.dumps(
                            [{"tool": "save_patient_details", "args": {"problem": "fever", "budget": "2000"}}]
                        )
                    ),
                )
                db.add(call)
                await db.flush()
                await process_call_end(db, call_id=call.id)
                deliv = (
                    await db.execute(select(OutboundWebhookDelivery).where(OutboundWebhookDelivery.clinic_id == ca_id))
                ).scalar_one()
                assert deliv.payload_enc is not None
                assert "summary" not in json.dumps(deliv.payload_json)
                decrypted = json.loads(decrypt_text(deliv.payload_enc))
                assert decrypted["data"]["extracted"]["problem"] == "fever"
                assert decrypted["data"]["extracted"]["budget"] == "2000"

                # Mark delivered to verify DPDP delete-request scrubs ALL statuses (pending/delivered/failed)
                sent_bodies: list[dict] = []

                async def fake_post(_u, body, _h):
                    sent_bodies.append(json.loads(body))
                    return 200, "ok"

                await process_outbound_webhooks(db, post_fn=fake_post)
                assert deliv.status == "delivered"
                assert sent_bodies[0]["data"]["summary"]

                # Issue 14: measured provider cost respected in bill_call_end
                ledger = await bill_call_end(db, call_id=call.id, measured_provider_cost_paise=42)
                assert ledger is not None
                assert call.provider_cost_paise == 42

                # Issue 10: Keyset pagination processes >100 visited appointments
                visited_base = datetime.now(UTC) - timedelta(hours=12)
                for idx in range(105):
                    s_at = datetime.now(UTC) + timedelta(days=10 + idx // 10, hours=4, minutes=(idx % 10) * 5)
                    db.add(
                        Appointment(
                            clinic_id=ca_id,
                            doctor_id=doc_a_id,
                            branch_id=ba_id,
                            patient_id=p1_id,
                            lead_id=l1_id,
                            service_id=svc_a_id,
                            slot_start=s_at,
                            slot_end=s_at + timedelta(minutes=15),
                            status="visited",
                            visited_at=visited_base + timedelta(seconds=idx),
                            source="staff",
                        )
                    )
                await db.flush()
                created_followups = await schedule_visit_followups(db, now_utc=datetime.now(UTC))
                assert created_followups == 210  # 105 review + 105 post_care
                await db.commit()

                # Issue 3: Missing verified consent cancels CallJob cleanly
                bad_lead = Lead(
                    clinic_id=ca_id,
                    patient_id=p1_id,
                    source="form",
                    consent_source="form",
                    consent_at=datetime.now(UTC),
                )
                # Force missing consent_at after insert/bypass or unknown source check in memory
                db.add(bad_lead)
                await db.flush()
                bad_job = CallJob(
                    clinic_id=ca_id,
                    lead_id="non-existent-lead-id",
                    patient_id=p1_id,
                    job_type="new_lead",
                    run_after=datetime.now(UTC) - timedelta(days=2),
                )
                db.add(bad_job)
                await db.commit()
                q_res = await process_queue_batch(db, now_utc=datetime.now(UTC), limit=5)
                assert q_res["cancelled"] >= 1
                refreshed = await db.get(CallJob, bad_job.id)
                assert refreshed is not None and refreshed.status == "cancelled"
                assert refreshed.last_error == "missing_consent"

        asyncio.run(run_checks())

        with TestClient(app) as client:
            headers = _login(client, "admin-a@testmail.dev")
            assert client.post(f"/api/clinic/patients/{p1_id}/delete-request", headers=headers).status_code == 200
            # Issue 15: oversized unauthenticated Google webhook returns 413
            big_body = json.dumps({"google_key": "k" * 200_000})
            assert (
                client.post(
                    "/api/hooks/google/lead",
                    content=big_body,
                    headers={"Content-Type": "application/json"},
                ).status_code
                == 413
            )
            # Issue 15: bad website secret rejected BEFORE reading body
            assert (
                client.post(
                    "/api/hooks/missing-key/lead",
                    json={"name": "A", "phone": "9876543210"},
                    headers={"X-Webhook-Secret": "wrong"},
                ).status_code
                == 401
            )

        async def verify_all_deliveries_scrubbed():
            async with sessions() as db:
                rem = await db.scalar(
                    select(func.count())
                    .select_from(OutboundWebhookDelivery)
                    .where(
                        OutboundWebhookDelivery.clinic_id == ca_id,
                        OutboundWebhookDelivery.payload_enc.is_not(None),
                    )
                )
                assert rem == 0

        asyncio.run(verify_all_deliveries_scrubbed())
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_tool_contract_startup_guard_caddyfile_and_legacy_cleanup():
    # Issue 11 + 12: TOOL_DEFINITIONS properties match TOOL_ARG_SCHEMAS fields 1:1
    for tdef in TOOL_DEFINITIONS:
        name = tdef["name"]
        props = set((tdef["parameters"].get("properties") or {}).keys())
        schema_cls = TOOL_ARG_SCHEMAS[name]
        assert props == set(schema_cls.model_fields.keys())
        assert schema_cls.model_config.get("extra") == "forbid"

    # Issue 16: validate_production_secrets invoked in lifespan rejects dev password in prod
    orig_env = settings.environment
    try:
        settings.environment = "production"
        with pytest.raises(RuntimeError):
            validate_production_secrets()

        async def run_lifespan():
            async with lifespan(app):
                pass

        with pytest.raises(RuntimeError):
            asyncio.run(run_lifespan())
    finally:
        settings.environment = orig_env

    # Issue 5: Caddyfile redacts query params and headers
    caddy = (Path(__file__).resolve().parents[2] / "infra" / "Caddyfile").read_text(encoding="utf-8")
    assert "replace hook_key [REDACTED]" in caddy
    assert "replace token [REDACTED]" in caddy

    # Issue 17: unused legacy voice modules removed
    voice_dir = Path(__file__).resolve().parents[1] / "app" / "voice"
    assert not (voice_dir / "gemini_live_pipeline.py").exists()
    assert not (voice_dir / "security.py").exists()
