from datetime import UTC, datetime, timedelta

import pytest
from app.integrations.whatsapp import MetaCloudAdapter


@pytest.mark.asyncio
async def test_template_payload_and_receipt():
    adapter = MetaCloudAdapter(phone_number_id="1234567890", token="secret")
    payloads = []

    async def fake_post(payload):
        payloads.append(payload)
        return "wamid.test"

    adapter._post = fake_post
    receipt = await adapter.send_template("+919876543210", "appointment_confirmation", "en_US", ["Asha", "10 AM"])
    assert receipt == "wamid.test"
    assert payloads[0]["to"] == "919876543210"
    assert payloads[0]["template"]["components"][0]["parameters"][1]["text"] == "10 AM"


@pytest.mark.asyncio
async def test_text_requires_open_window():
    adapter = MetaCloudAdapter(phone_number_id="1234567890", token="secret")
    with pytest.raises(ValueError, match="expired"):
        await adapter.send_text("+919876543210", "hello", datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(ValueError, match="E.164"):
        await adapter.send_text("9876543210", "hello", datetime.now(UTC) + timedelta(hours=1))


def test_clinic_config_isolated_and_webhook_signed(tmp_path):
    import asyncio
    import hashlib
    import hmac
    import json

    from app.core.auth import hash_password
    from app.core.database import get_session
    from app.main import app
    from app.models.base import Base
    from app.models.identity import Clinic, Membership, User
    from fastapi.testclient import TestClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'whatsapp.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            a, b = Clinic(name="A", slug="clinic-a"), Clinic(name="B", slug="clinic-b")
            ua = User(email="a@testmail.dev", password_hash=hash_password("password-12345"))
            ub = User(email="b@testmail.dev", password_hash=hash_password("password-12345"))
            db.add_all([a, b, ua, ub])
            await db.flush()
            db.add_all([
                Membership(user_id=ua.id, clinic_id=a.id, role="clinic_admin"),
                Membership(user_id=ub.id, clinic_id=b.id, role="clinic_admin"),
            ])
            await db.commit()

    async def override():
        async with sessions() as db:
            yield db

    asyncio.run(seed())
    app.dependency_overrides[get_session] = override
    try:
        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"email": "a@testmail.dev", "password": "password-12345"}).status_code == 200
            body = {"phone_number_id": "1234567890", "access_token": "token-private-1234",
                    "app_secret": "app-secret-private-1234", "verify_token": "verify-secret-1234", "active": True}
            res = client.put("/api/clinic/whatsapp", headers={"X-CSRF-Token": client.cookies["doccrm_csrf"]}, json=body)
            assert res.status_code == 200, res.text
            assert "token-private" not in str(client.get("/api/clinic/whatsapp").json())
            mapping = client.put("/api/clinic/whatsapp/templates", headers={"X-CSRF-Token": client.cookies["doccrm_csrf"]}, json={"message_type": "clinic_location", "meta_name": "clinic_location", "language": "en_US", "variables": ["map_link"]})
            assert mapping.status_code == 200, mapping.text
            assert client.get("/api/clinic/whatsapp").json()["templates"][0]["message_type"] == "clinic_location"
            assert client.get("/api/hooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-secret-1234", "hub.challenge": "challenge"}).text == "challenge"
            payload = {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "1234567890"}, "statuses": []}}]}]}
            raw = json.dumps(payload).encode()
            sig = hmac.new(body["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
            assert client.post("/api/hooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": "sha256=wrong"}).status_code == 401
            assert client.post("/api/hooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": f"sha256={sig}"}).json() == {"ok": True, "updated": 0}
            async def seed_message():
                from app.core.crypto import encrypt_text, phone_lookup_hash
                from app.models.crm import Lead, Patient
                from app.models.identity import Clinic
                from app.models.whatsapp import WhatsAppMessage
                from sqlalchemy import select

                async with sessions() as db:
                    clinic = (await db.execute(select(Clinic).where(Clinic.slug == "clinic-a"))).scalar_one()
                    phone = "+919876543210"
                    patient = Patient(clinic_id=clinic.id, name_enc=encrypt_text("Asha"),
                                      phone_enc=encrypt_text(phone), phone_hash=phone_lookup_hash(clinic.id, phone))
                    db.add(patient)
                    await db.flush()
                    lead = Lead(clinic_id=clinic.id, patient_id=patient.id, source="manual", consent_source="form")
                    db.add(lead)
                    await db.flush()
                    db.add(WhatsAppMessage(clinic_id=clinic.id, patient_id=patient.id, lead_id=lead.id,
                                            idempotency_key="test-1", message_type="clinic_location",
                                            meta_message_id="wamid.test-1", status="sent"))
                    await db.commit()
            asyncio.run(seed_message())
            payload["entry"][0]["changes"][0]["value"]["statuses"] = [{"id": "wamid.test-1", "status": "delivered"}]
            raw = json.dumps(payload).encode()
            sig = hmac.new(body["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
            headers = {"X-Hub-Signature-256": f"sha256={sig}"}
            assert client.post("/api/hooks/whatsapp", content=raw, headers=headers).json()["updated"] == 1
            assert client.post("/api/hooks/whatsapp", content=raw, headers=headers).json()["updated"] == 0
            assert client.post("/api/auth/login", json={"email": "b@testmail.dev", "password": "password-12345"}).status_code == 200
            assert client.get("/api/clinic/whatsapp").json()["configured"] is False
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())




@pytest.mark.asyncio
async def test_outbox_dispatch_idempotency_opt_out_and_tenant_scope(tmp_path, monkeypatch):
    from app.core.crypto import encrypt_text, phone_lookup_hash
    from app.models.base import Base
    from app.models.crm import Lead, Patient
    from app.models.identity import Clinic
    from app.models.whatsapp import WhatsAppConfig, WhatsAppTemplate
    from app.services.whatsapp import dispatch_one, enqueue_template
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'outbox.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sent = []

    async def fake_send(self, to, name, language, values):
        sent.append((to, name, language, values))
        return "wamid.outbox-test"

    monkeypatch.setattr(MetaCloudAdapter, "send_template", fake_send)
    async with sessions() as db:
        a, b = Clinic(name="A", slug="a"), Clinic(name="B", slug="b")
        db.add_all([a, b])
        await db.flush()
        phone = "+919876543210"
        patient = Patient(clinic_id=a.id, name_enc=encrypt_text("Asha"),
                          phone_enc=encrypt_text(phone), phone_hash=phone_lookup_hash(a.id, phone))
        db.add(patient)
        await db.flush()
        lead = Lead(clinic_id=a.id, patient_id=patient.id, source="manual", consent_source="form")
        db.add_all([lead, WhatsAppConfig(clinic_id=a.id, phone_number_id="1234567890",
                   token_enc=encrypt_text("token-12345"), app_secret_enc=encrypt_text("secret-12345"),
                   verify_token_hash="hash", active=True),
                   WhatsAppTemplate(clinic_id=a.id, message_type="clinic_location",
                   meta_name="clinic_location", language="en_US", variables=[])])
        await db.commit()
        row = await enqueue_template(db, clinic_id=a.id, patient_id=patient.id, lead_id=lead.id,
                                     message_type="clinic_location", idempotency_key="call-1")
        assert row is not None
        await db.commit()
        assert (await dispatch_one(db, row.id, clinic_id=b.id))["reason"] == "not_queued"
        assert (await dispatch_one(db, row.id, clinic_id=a.id))["sent"] is True
        duplicate = await enqueue_template(db, clinic_id=a.id, patient_id=patient.id, lead_id=lead.id,
                                           message_type="clinic_location", idempotency_key="call-1")
        assert duplicate.id == row.id
        assert len(sent) == 1
        assert await enqueue_template(db, clinic_id=a.id, patient_id=patient.id, lead_id=None,
                                      message_type="clinic_location", idempotency_key="no-consent") is None
        assert await enqueue_template(db, clinic_id=b.id, patient_id=patient.id, lead_id=None,
                                      message_type="clinic_location", idempotency_key="cross-clinic") is None
        patient.opted_out = True
        await db.commit()
        assert await enqueue_template(db, clinic_id=a.id, patient_id=patient.id, lead_id=lead.id,
                                      message_type="clinic_location", idempotency_key="call-2") is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_process_whatsapp_queue_dispatches_and_suppresses(tmp_path, monkeypatch):
    from app.core.crypto import encrypt_text, phone_lookup_hash
    from app.models.base import Base
    from app.models.crm import Lead, Patient
    from app.models.identity import Clinic
    from app.models.whatsapp import WhatsAppConfig, WhatsAppTemplate
    from app.services.whatsapp import enqueue_template, process_whatsapp_queue
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    sent = []

    async def fake_send(self, to, meta_name, language, values):
        sent.append((to, meta_name))
        return f"wamid.q.{len(sent)}"

    monkeypatch.setattr(MetaCloudAdapter, "send_template", fake_send)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wa_queue.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions() as db:
        clinic = Clinic(name="Queue Clinic", slug="queue-clinic")
        db.add(clinic)
        await db.flush()
        p1 = Patient(
            clinic_id=clinic.id,
            name_enc=encrypt_text("Riya"),
            phone_enc=encrypt_text("+919876543211"),
            phone_hash=phone_lookup_hash(clinic.id, "+919876543211"),
        )
        p2 = Patient(
            clinic_id=clinic.id,
            name_enc=encrypt_text("Aman"),
            phone_enc=encrypt_text("+919876543212"),
            phone_hash=phone_lookup_hash(clinic.id, "+919876543212"),
        )
        db.add_all([p1, p2])
        await db.flush()
        l1 = Lead(clinic_id=clinic.id, patient_id=p1.id, source="manual", consent_source="form")
        l2 = Lead(clinic_id=clinic.id, patient_id=p2.id, source="manual", consent_source="form")
        db.add_all(
            [
                l1,
                l2,
                WhatsAppConfig(
                    clinic_id=clinic.id,
                    phone_number_id="1234567899",
                    token_enc=encrypt_text("token-12345"),
                    app_secret_enc=encrypt_text("secret-12345"),
                    verify_token_hash="hash",
                    active=True,
                ),
                WhatsAppTemplate(
                    clinic_id=clinic.id,
                    message_type="clinic_location",
                    meta_name="clinic_location",
                    language="en_US",
                    variables=[],
                ),
            ]
        )
        await db.flush()
        m1 = await enqueue_template(
            db,
            clinic_id=clinic.id,
            patient_id=p1.id,
            lead_id=l1.id,
            message_type="clinic_location",
            idempotency_key="q-1",
        )
        m2 = await enqueue_template(
            db,
            clinic_id=clinic.id,
            patient_id=p2.id,
            lead_id=l2.id,
            message_type="clinic_location",
            idempotency_key="q-2",
        )
        assert m1 is not None and m2 is not None
        p2.opted_out = True  # Opted out after enqueue, before worker dispatch
        await db.commit()

        processed = await process_whatsapp_queue(db)
        assert processed == 2
        await db.refresh(m1)
        await db.refresh(m2)
        assert m1.status == "sent"
        assert m1.meta_message_id == "wamid.q.1"
        assert m2.status == "suppressed"
        assert len(sent) == 1
    await engine.dispose()




