import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest
from app.ai.tools.healthcare_tools import HealthcareToolExecutor
from app.core.auth import hash_password
from app.core.config import settings
from app.core.crypto import encrypt_text
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.billing import Wallet
from app.models.clinic_setup import ClinicSettings, Doctor
from app.models.crm import LeadEvent
from app.models.identity import Clinic, Membership, User
from app.models.ingestion import Integration
from app.models.queue import CallJob, Campaign
from app.models.voice_calls import Callback, PhoneNumber
from app.models.whatsapp import WhatsAppConfig
from app.services.ingestion import ingest_lead_and_enqueue, source_report
from app.services.post_call import decrypt_extracted, load_call_tool_logs, process_call_end
from app.services.queue_compliance import process_queue_batch
from app.services.templates import default_clinic_settings
from app.services.voice_calls import (
    admit_outbound_call,
    inbound_hook_signature,
    save_call_transcript,
)
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.websockets import WebSocketDisconnect


def _setup_db(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic = Clinic(name="Care Clinic", slug="care-clinic")
            user = User(email="admin@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([clinic, user])
            await db.flush()
            db.add(Membership(user_id=user.id, clinic_id=clinic.id, role="clinic_admin"))
            cfg = default_clinic_settings()
            cfg["calling_window_start"] = "00:00"
            cfg["calling_window_end"] = "23:59"
            db.add(ClinicSettings(clinic_id=clinic.id, version=1, settings_json=cfg))
            db.add(Wallet(clinic_id=clinic.id, balance_paise=100_000))
            db.add(
                PhoneNumber(
                    clinic_id=clinic.id,
                    did="+912240006666",
                    channels=2,
                    active=True,
                    inbound_enabled=True,
                    outbound_enabled=True,
                )
            )
            db.add(Doctor(clinic_id=clinic.id, name="Dr. Sen", specialty="Dental"))
            db.add(
                Integration(
                    clinic_id=clinic.id,
                    provider="meta",
                    external_id="page-123",
                    token_enc=encrypt_text("page-tok"),
                    active=True,
                )
            )
            db.add(
                WhatsAppConfig(
                    clinic_id=clinic.id,
                    phone_number_id="pn-1",
                    token_enc=encrypt_text("wa-tok"),
                    app_secret_enc=encrypt_text("meta-app-secret-123"),
                    verify_token_hash="h",
                    active=True,
                )
            )
            await db.commit()
            return clinic.id, user.id

    clinic_id, user_id = asyncio.run(seed())
    return engine, sessions, clinic_id, user_id


def test_websocket_inbound_signature_and_meta_webhook_hmac(tmp_path):
    engine, sessions, _clinic_id, _user_id = _setup_db(tmp_path, "rem_sec.db")

    async def override_db():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_db
    orig_meta_secret = settings.meta_app_secret
    try:
        with TestClient(app) as client:
            # Issue #1: arbitrary non-empty hook_key for DID must be rejected
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(
                "/api/voicelink/stream?did=+912240006666&hook_key=any-nonempty-fake-key"
            ):
                pass

            # Valid inbound hook_key connects cleanly
            valid_sig = inbound_hook_signature("+912240006666")
            with client.websocket_connect(
                f"/api/voicelink/stream?did=+912240006666&hook_key={valid_sig}"
            ) as ws:
                ws.close()

            # Issue #2: Meta webhook rejects unsigned or invalid signature
            payload = {"entry": [{"id": "page-123", "changes": []}]}
            raw = json.dumps(payload).encode("utf-8")
            assert (
                client.post(
                    "/api/hooks/meta/webhook",
                    content=raw,
                    headers={"Content-Type": "application/json"},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/api/hooks/meta/webhook",
                    content=raw,
                    headers={
                        "Content-Type": "application/json",
                        "X-Hub-Signature-256": "sha256=deadbeef",
                    },
                ).status_code
                == 403
            )
            sig = hmac.new(b"meta-app-secret-123", raw, hashlib.sha256).hexdigest()
            ok = client.post(
                "/api/hooks/meta/webhook",
                content=raw,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": f"sha256={sig}",
                },
            )
            assert ok.status_code == 200 and ok.json()["ok"] is True

            # Also verify global meta_app_secret fallback works
            settings.meta_app_secret = SecretStr("global-secret")
            gsig = hmac.new(b"global-secret", raw, hashlib.sha256).hexdigest()
            ok2 = client.post(
                "/api/hooks/meta/webhook",
                content=raw,
                headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={gsig}"},
            )
            assert ok2.status_code == 200
    finally:
        settings.meta_app_secret = orig_meta_secret
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_encrypted_tools_validation_idempotent_postcall_dedupe_and_worker(tmp_path):
    engine, sessions, clinic_id, _user_id = _setup_db(tmp_path, "rem_logic.db")

    async def run():
        async with sessions() as db:
            # Issue #7: duplicate lead ingestion reuses active CallJob
            r1 = await ingest_lead_and_enqueue(
                db,
                clinic_id=clinic_id,
                name="Asha",
                phone="9876543210",
                source="meta",
                consent_proof="meta:leadgen:lg-1",
                campaign="Dec",
                event_id="lg-1",
            )
            r2 = await ingest_lead_and_enqueue(
                db,
                clinic_id=clinic_id,
                name="Asha",
                phone="9876543210",
                source="meta",
                consent_proof="meta:leadgen:lg-1",
                campaign="Dec",
                event_id="lg-1",
            )
            assert r1["job_id"] == r2["job_id"]
            assert r2["job_reused"] is True

            # Issue #5: unconfigured VoiceLink does NOT mark CallJob completed
            job = await db.get(CallJob, r1["job_id"])
            assert job is not None
            job.run_after = datetime.now(UTC)
            await db.flush()
            batch = await process_queue_batch(db, now_utc=datetime.now(UTC), limit=5)
            await db.refresh(job)
            assert batch["deferred"] == 1
            assert job.status == "pending"
            assert job.last_error == "voicelink_not_configured"

            # Issue #3, #8, #9: tool arg validation, encrypted tool_logs & extracted, idempotent process_call_end
            call = await admit_outbound_call(
                db,
                clinic_id=clinic_id,
                lead_id=r1["lead_id"],
                patient_id=r1["patient_id"],
                call_type="new_lead",
            )
            save_call_transcript(
                call,
                [{"speaker": "patient", "text": "Kal subah callback kar dena"}],
            )
            executor = HealthcareToolExecutor(
                db,
                clinic_id=clinic_id,
                call_id=call.id,
                lead_id=r1["lead_id"],
                patient_id=r1["patient_id"],
            )
            bad_res = await executor.execute("find_slots", {"doctor": None})
            assert bad_res["found"] is False and "Invalid tool arguments" in bad_res["error"]

            ok_res = await executor.execute("get_doctor_info", {"specialty_or_name": "Dental"})
            assert ok_res["found"] is True
            assert call.tool_logs == []
            assert call.tool_logs_enc is not None
            assert len(load_call_tool_logs(call)) == 2

            await process_call_end(db, call_id=call.id)
            assert call.extracted == {}
            assert call.extracted_enc is not None
            assert isinstance(decrypt_extracted(call), dict)
            ev_count_1 = await db.scalar(
                select(func.count()).select_from(LeadEvent).where(LeadEvent.lead_id == r1["lead_id"])
            )
            cb_count_1 = await db.scalar(
                select(func.count()).select_from(Callback).where(Callback.call_id == call.id)
            )
            # Repeat analyze must be idempotent
            await process_call_end(db, call_id=call.id)
            ev_count_2 = await db.scalar(
                select(func.count()).select_from(LeadEvent).where(LeadEvent.lead_id == r1["lead_id"])
            )
            cb_count_2 = await db.scalar(
                select(func.count()).select_from(Callback).where(Callback.call_id == call.id)
            )
            assert ev_count_1 == ev_count_2
            assert cb_count_1 == cb_count_2

            # Issue #12 & #13: SQL aggregated source_report & paginated campaigns
            rep = await source_report(db, clinic_id=clinic_id)
            assert len(rep) == 1 and rep[0]["leads"] >= 1
            db.add(Campaign(clinic_id=clinic_id, name="C1", status="draft", total_count=0))
            await db.commit()

    try:
        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())
