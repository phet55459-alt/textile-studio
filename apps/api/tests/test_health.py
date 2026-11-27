"""Smoke tests for health and development database readiness endpoints."""

from fastapi.testclient import TestClient

from app.api.routes import health as health_routes
from app.core.config import Settings
from app.db.session import DatabaseCheckResult, check_database_connection
from app.main import create_app


def test_health_endpoint_returns_ok_and_request_id() -> None:
    app = create_app(Settings(app_env="test", log_format="json"))
    client = TestClient(app)

    response = client.get("/api/v1/health", headers={"X-Request-ID": "smoke-req-123"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "smoke-req-123"

    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "Textile Studio API"
    assert body["environment"] == "test"
    assert "timestamp" in body


def test_db_health_disabled_outside_development() -> None:
    app = create_app(Settings(app_env="production", database_url=None))
    client = TestClient(app)

    response = client.get("/api/v1/health/db")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_db_health_returns_503_when_not_configured_in_development() -> None:
    app = create_app(Settings(app_env="development", database_url=None))
    client = TestClient(app)

    response = client.get("/api/v1/health/db")
    assert response.status_code == 503
    payload = response.json()
    assert payload["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert payload["error"]["details"]["database_status"] == "not_configured"


def test_db_health_returns_200_when_connected(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        health_routes,
        "check_database_connection",
        lambda _url: DatabaseCheckResult(
            status="connected", detail="Database connection verified."
        ),
    )
    app = create_app(
        Settings(app_env="development", database_url="postgresql+psycopg://u:p@localhost:5432/db")
    )
    client = TestClient(app)

    response = client.get("/api/v1/health/db")
    assert response.status_code == 200
    assert response.json() == {
        "status": "connected",
        "database": "postgresql",
        "detail": "Database connection verified.",
    }


def test_check_database_connection_masks_errors_for_bad_dsn() -> None:
    secret_dsn = "postgresql+psycopg://admin:super_secret_pw@127.0.0.1:1/nonexistent"
    result = check_database_connection(secret_dsn)
    assert result.status == "unreachable"
    assert "super_secret_pw" not in result.detail
    assert "127.0.0.1" not in result.detail
