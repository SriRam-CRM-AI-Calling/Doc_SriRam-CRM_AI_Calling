import asyncio

import pytest
from app.core.auth import hash_password
from app.core.database import get_session
from app.main import app
from app.models.base import Base
from app.models.identity import AuditLog, Clinic, Membership, User
from app.seed import seed
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def identity_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'identity.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            clinic_a = Clinic(name="Clinic A", slug="clinic-a")
            clinic_b = Clinic(name="Clinic B", slug="clinic-b")
            owner = User(email="owner@testmail.dev", password_hash=hash_password("owner-password-123"),
                         is_platform_owner=True)
            admin = User(email="admin@testmail.dev", password_hash=hash_password("admin-password-123"))
            receptionist_a = User(email="reception-a@testmail.dev",
                                  password_hash=hash_password("reception-password-123"))
            receptionist_b = User(email="reception-b@testmail.dev",
                                  password_hash=hash_password("reception-password-123"))
            db.add_all([clinic_a, clinic_b, owner, admin, receptionist_a, receptionist_b])
            await db.flush()
            db.add_all([
                Membership(user_id=admin.id, clinic_id=clinic_a.id, role="clinic_admin"),
                Membership(user_id=receptionist_a.id, clinic_id=clinic_a.id, role="receptionist"),
                Membership(user_id=receptionist_b.id, clinic_id=clinic_b.id, role="receptionist"),
            ])
            await db.commit()
            return {"a": clinic_a.id, "b": clinic_b.id, "user_a": receptionist_a.id,
                    "user_b": receptionist_b.id}

    ids = asyncio.run(setup())

    async def override_session():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        yield client, sessions, ids
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def login(client: TestClient, email: str, password: str) -> dict:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["doccrm_csrf"]}


def test_routes_require_auth_and_owner_role(identity_env):
    client, _, _ = identity_env
    assert client.get("/api/owner/clinics").status_code == 401
    assert client.get("/api/clinic/users").status_code == 401
    login(client, "reception-a@testmail.dev", "reception-password-123")
    assert client.get("/api/owner/clinics").status_code == 403
    assert client.post("/api/clinic/users", headers=csrf(client), json={
        "email": "new@testmail.dev", "password": "new-password-123", "role": "doctor"
    }).status_code == 403


def test_receptionist_cannot_read_other_clinic_record(identity_env):
    client, sessions, ids = identity_env
    login(client, "reception-a@testmail.dev", "reception-password-123")
    assert client.get(f"/api/clinic/users/{ids['user_a']}").status_code == 200
    assert client.get(f"/api/clinic/users/{ids['user_b']}").status_code == 404

    async def admin_id():
        async with sessions() as db:
            return (await db.execute(select(User.id).where(
                User.email == "admin@testmail.dev"))).scalar_one()

    assert client.get(f"/api/clinic/users/{asyncio.run(admin_id())}").status_code == 404


def test_owner_creates_and_disables_clinic(identity_env):
    client, _, ids = identity_env
    owner = login(client, "owner@testmail.dev", "owner-password-123")
    assert owner["role"] == "platform_owner"
    assert "password_hash" not in str(owner)
    assert len(client.get("/api/owner/clinics").json()["items"]) == 2
    assert client.post("/api/owner/clinics", json={"name": "New Clinic", "slug": "new-clinic"}).status_code == 403
    created = client.post("/api/owner/clinics", headers=csrf(client),
                          json={"name": "New Clinic", "slug": "new-clinic"})
    assert created.status_code == 201, created.text
    assert client.post(f"/api/owner/clinics/{created.json()['id']}/admins", headers=csrf(client),
                       json={"email": "new-admin@testmail.dev", "password": "new-password-123"}).status_code == 201
    disabled = client.patch(f"/api/owner/clinics/{ids['a']}", headers=csrf(client),
                            json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False


def test_clinic_admin_manages_users_and_audit(identity_env):
    client, sessions, _ = identity_env
    login(client, "admin@testmail.dev", "admin-password-123")
    created = client.post("/api/clinic/users", headers=csrf(client), json={
        "email": "doctor@testmail.dev", "password": "doctor-password-123", "role": "doctor"
    })
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]
    assert client.get("/api/clinic/users").status_code == 200
    changed = client.patch(f"/api/clinic/users/{user_id}", headers=csrf(client),
                           json={"role": "receptionist"})
    assert changed.status_code == 200
    assert changed.json()["role"] == "receptionist"

    async def actions():
        async with sessions() as db:
            return (await db.execute(select(AuditLog.action))).scalars().all()

    assert {"login", "user_created", "role_changed"}.issubset(set(asyncio.run(actions())))


def test_refresh_rotates_and_logout_clears_session(identity_env):
    client, _, _ = identity_env
    login(client, "admin@testmail.dev", "admin-password-123")
    old_refresh = client.cookies["doccrm_refresh"]
    assert client.post("/api/auth/refresh", headers=csrf(client)).status_code == 200
    assert client.cookies["doccrm_refresh"] != old_refresh
    current_access = client.cookies["doccrm_access"]
    assert client.post("/api/auth/logout", headers=csrf(client)).status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    replay = TestClient(app)
    replay.cookies.set("doccrm_access", current_access)
    assert replay.get("/api/auth/me").status_code == 401


def test_failed_logins_are_limited(identity_env):
    client, _, _ = identity_env
    for _ in range(5):
        response = client.post("/api/auth/login", json={
            "email": "admin@testmail.dev", "password": "wrong-password"
        })
        assert response.status_code == 401
    limited = client.post("/api/auth/login", json={
        "email": "admin@testmail.dev", "password": "admin-password-123"
    })
    assert limited.status_code == 429


def test_disabled_clinic_blocks_existing_session(identity_env):
    client, _, ids = identity_env
    login(client, "admin@testmail.dev", "admin-password-123")
    access = client.cookies["doccrm_access"]
    login(client, "owner@testmail.dev", "owner-password-123")
    assert client.patch(f"/api/owner/clinics/{ids['a']}", headers=csrf(client),
                        json={"enabled": False}).status_code == 200
    other = TestClient(app)
    other.cookies.set("doccrm_access", access)
    assert other.get("/api/clinic/users").status_code == 403


def test_seed_is_idempotent(identity_env):
    _, sessions, _ = identity_env
    entries = [("seed-owner@testmail.dev", "seed-owner-password", "platform_owner"),
               ("seed-admin@testmail.dev", "seed-admin-password", "clinic_admin"),
               ("seed-reception@testmail.dev", "seed-reception-password", "receptionist")]

    async def run_twice():
        async with sessions() as db:
            await seed(db, entries)
        async with sessions() as db:
            await seed(db, entries)
            clinics = await db.scalar(select(func.count()).select_from(Clinic).where(
                Clinic.slug == "demo-dental-clinic-ranchi"))
            audited_users = await db.scalar(select(func.count()).select_from(AuditLog).where(
                AuditLog.action == "user_created"))
            return clinics, audited_users

    assert asyncio.run(run_twice()) == (1, 3)


def test_user_can_switch_only_to_own_clinic(identity_env):
    client, sessions, ids = identity_env
    login(client, "admin@testmail.dev", "admin-password-123")
    assert client.post("/api/auth/select-clinic", headers=csrf(client),
                       json={"clinic_id": ids["b"]}).status_code == 404

    async def add_second_membership():
        async with sessions() as db:
            admin = (await db.execute(select(User).where(
                User.email == "admin@testmail.dev"))).scalar_one()
            db.add(Membership(user_id=admin.id, clinic_id=ids["b"], role="doctor"))
            await db.commit()

    asyncio.run(add_second_membership())
    switched = client.post("/api/auth/select-clinic", headers=csrf(client),
                           json={"clinic_id": ids["b"]})
    assert switched.status_code == 200
    assert switched.json()["role"] == "doctor"
    assert client.get("/api/auth/me").json()["clinic"]["id"] == ids["b"]
    assert client.get(f"/api/clinic/users/{ids['user_a']}").status_code == 404
    assert client.get(f"/api/clinic/users/{ids['user_b']}").status_code == 404
    assert client.get(f"/api/clinic/users/{switched.json()['user']['id']}").status_code == 200


def test_last_clinic_admin_cannot_be_demoted(identity_env):
    client, _, _ = identity_env
    own = login(client, "admin@testmail.dev", "admin-password-123")
    response = client.patch(f"/api/clinic/users/{own['user']['id']}",
                            headers=csrf(client), json={"role": "doctor"})
    assert response.status_code == 409
