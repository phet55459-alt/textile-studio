"""Tests for structured API error responses and sensitive log redaction."""

import logging

from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.core.logging import RedactionFilter, request_id_ctx
from app.main import create_app


class _EchoPayload(BaseModel):
    count: int


def test_404_uses_structured_error_envelope() -> None:
    app = create_app(Settings(app_env="test"))
    client = TestClient(app)

    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "HTTP_404"
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]


def test_validation_error_returns_422_envelope() -> None:
    app = create_app(Settings(app_env="test"))

    @app.post("/api/v1/_test-validate")
    def _validate(payload: _EchoPayload) -> dict[str, int]:
        return {"count": payload.count}

    client = TestClient(app)
    response = client.post("/api/v1/_test-validate", json={"count": "not-an-int"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)


def test_unhandled_exception_does_not_leak_internals() -> None:
    app = create_app(Settings(app_env="test"))

    @app.get("/api/v1/_test-crash")
    def _crash() -> None:
        raise RuntimeError("/var/private/artwork/secret.png failed with secret=abc123")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/_test-crash")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "/var/private" not in body["error"]["message"]
    assert "abc123" not in body["error"]["message"]


def test_redaction_filter_scrubs_secrets_and_artwork_extras() -> None:
    token = request_id_ctx.set("req-redact-1")
    try:
        log_filter = RedactionFilter()
        record = logging.LogRecord(
            name="test.security",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=(
                "Connecting postgresql+psycopg://dbuser:topsecret@localhost:5432/app "
                "with Bearer my.jwt.token and password=hunter2"
            ),
            args=(),
            exc_info=None,
        )
        record.artwork_bytes = b"RAW_PNG_BYTES"
        record.signed_url = "https://storage.example/private?sig=12345"
        record.safe_job_id = "job-42"

        assert log_filter.filter(record) is True
        msg = record.getMessage()
        assert "topsecret" not in msg
        assert "my.jwt.token" not in msg
        assert "hunter2" not in msg
        assert record.__dict__["artwork_bytes"] == "[REDACTED]"
        assert record.__dict__["signed_url"] == "[REDACTED]"
        assert record.__dict__["safe_job_id"] == "job-42"
        assert record.__dict__["request_id"] == "req-redact-1"
    finally:
        request_id_ctx.reset(token)
