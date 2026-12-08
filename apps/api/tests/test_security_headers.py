"""Every API response carries baseline browser hardening headers."""

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app


def _client(**overrides: object) -> TestClient:
    settings = Settings(
        app_env="test",
        auth_secret="security-headers-test-secret-32-chars!",
        **overrides,  # type: ignore[arg-type]
    )
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_api_responses_are_hardened_and_not_cached() -> None:
    r = _client().get("/api/v1/health")
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert "Strict-Transport-Security" not in r.headers  # plain-HTTP local setup
    # Errors are hardened too.
    missing = _client().get("/api/v1/organizations/not-a-uuid/jobs")
    assert missing.headers["X-Frame-Options"] == "DENY"


def test_hsts_is_sent_only_behind_https() -> None:
    r = _client(cookie_secure=True).get("/api/v1/health")
    assert r.headers["Strict-Transport-Security"].startswith("max-age=31536000")
