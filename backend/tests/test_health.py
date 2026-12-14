from app.core import database
from app.main import app
from fastapi.testclient import TestClient


def test_health_returns_status_only() -> None:
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_does_not_require_database(monkeypatch) -> None:
    def reject_session():
        raise AssertionError("Health endpoint must not request a database session")

    monkeypatch.setattr(database, "SessionFactory", reject_session)
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
