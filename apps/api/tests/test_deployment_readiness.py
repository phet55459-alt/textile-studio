"""Phase 15 tests for startup config hardening, readiness, monitoring, cleanup, and restore."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.transport import Transport

from app.core.config import Settings
from app.core.deployment import validate_deployment_settings
from app.core.errors import UnauthorizedError
from app.core.monitoring import (
    SanitizedErrorEvent,
    clear_error_hooks,
    init_sentry,
    register_error_hook,
    report_worker_exception,
    scrub_sentry_event,
)
from app.main import create_app
from app.services.storage.backend import LocalStorageBackend, StorageCheckResult
from app.services.storage.cleanup import run_storage_retention_cleanup


def _load_backup_script_module() -> ModuleType:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "verify_backup_restore.py"
    spec = importlib.util.spec_from_file_location("verify_backup_restore", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_validate_deployment_settings_blocks_unsafe_production_defaults() -> None:
    unsafe = Settings(
        app_env="production",
        database_url=None,
        auth_provider="local",
        auth_secret="dev-insecure-change-me-in-production",
        cookie_secure=False,
        cors_origins="*",
        storage_backend="s3",
        trusted_hosts="*",
    )
    report = validate_deployment_settings(unsafe)
    assert any("AUTH_SECRET" in err for err in report.errors)
    assert any("DATABASE_URL" in err for err in report.errors)
    assert any("AUTH_PROVIDER" in err for err in report.errors)
    assert any("COOKIE_SECURE" in err for err in report.errors)
    assert any("CORS_ORIGINS" in err for err in report.errors)
    assert any("STORAGE_BACKEND=s3" in err for err in report.errors)
    assert any("TRUSTED_HOSTS" in warn for warn in report.warnings)


def test_validate_deployment_settings_passes_hardened_production_config() -> None:
    hardened = Settings(
        app_env="production",
        database_url="postgresql+psycopg://app_user:strongpass@db.internal:5432/textile_studio",
        auth_provider="supabase",
        auth_secret="x" * 48,
        cookie_secure=True,
        cookie_samesite="lax",
        cors_origins="https://studio.textile.example",
        trusted_hosts="api.textile.example",
        storage_backend="s3",
        supabase_url="https://project.supabase.co",
        # Placeholder, passed explicitly so the result never depends on the shell environment.
        supabase_anon_key="sb_publishable_placeholder_value",
        supabase_service_role_key="sb_secret_runtime_only_value",
        object_storage_bucket="textile-studio-private",
    )
    report = validate_deployment_settings(hardened)
    assert report.errors == ()
    assert report.warnings == ()


def test_lifespan_blocks_unsafe_staging_startup_and_boots_hardened_staging(tmp_path: Path) -> None:
    unsafe_staging = Settings(
        app_env="staging",
        database_url=f"sqlite:///{(tmp_path / 'unsafe.db').as_posix()}",
        local_storage_path=str(tmp_path / "storage"),
        auth_secret="dev-insecure-change-me-in-production",
        cors_origins="*",
    )
    with pytest.raises(RuntimeError, match="Invalid deployment configuration for 'staging'"):
        with TestClient(create_app(unsafe_staging)):
            pass

    safe_staging = Settings(
        app_env="staging",
        database_url="postgresql+psycopg://app_user:secret@localhost:5432/textile_stage",
        local_storage_path=str(tmp_path / "storage"),
        auth_secret="s" * 48,
        cors_origins="https://staging.textile.example",
        trusted_hosts="testserver,api.staging.example",
        cookie_secure=True,
        # Placeholders, passed explicitly so the result never depends on the shell environment.
        supabase_url="https://project.supabase.co",
        supabase_anon_key="sb_publishable_placeholder_value",
    )
    with TestClient(create_app(safe_staging)) as client:
        assert client.get("/api/v1/health").status_code == 200
        # Diagnostic /health/db endpoint stays hidden outside development
        assert client.get("/api/v1/health/db").status_code == 404


def test_readiness_reports_ready_and_fails_closed_without_secret_or_path_leakage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    healthy = Settings(
        app_env="development",
        database_url=f"sqlite:///{(tmp_path / 'healthy.db').as_posix()}",
        local_storage_path=str(tmp_path / "storage"),
    )
    with TestClient(create_app(healthy)) as client:
        ready_res = client.get("/api/v1/health/ready")
        assert ready_res.status_code == 200
        ready_body = ready_res.json()
        assert ready_body["status"] == "ready"
        assert ready_body["checks"]["database"]["status"] == "connected"
        assert ready_body["checks"]["storage"]["status"] == "ready"

    unconfigured_db = Settings(
        app_env="development",
        database_url=None,
        local_storage_path=str(tmp_path / "storage"),
    )
    with TestClient(create_app(unconfigured_db)) as client:
        res = client.get("/api/v1/health/ready")
        assert res.status_code == 503
        body = res.json()
        assert body["error"]["code"] == "SERVICE_NOT_READY"
        assert str(tmp_path) not in res.text

    def _failing_storage(_settings: Settings) -> StorageCheckResult:
        return StorageCheckResult(
            status="unavailable",
            backend="s3",
            detail="Private object storage health probe failed.",
        )

    monkeypatch.setattr("app.api.routes.health.check_storage_readiness", _failing_storage)
    healthy_db_bad_storage = Settings(
        app_env="development",
        database_url=f"sqlite:///{(tmp_path / 'ready.db').as_posix()}",
        local_storage_path=str(tmp_path / "secret-disk-path"),
    )
    with TestClient(create_app(healthy_db_bad_storage)) as client:
        res = client.get("/api/v1/health/ready")
        assert res.status_code == 503
        assert "secret-disk-path" not in res.text


def test_trusted_host_middleware_blocks_disallowed_hosts(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            app_env="staging",
            database_url=f"sqlite:///{(tmp_path / 'hosts.db').as_posix()}",
            local_storage_path=str(tmp_path / "storage"),
            auth_secret="t" * 40,
            cors_origins="https://studio.textile.example",
            trusted_hosts="api.textile.example",
        )
    )
    client = TestClient(app)
    blocked = client.get("/api/v1/health", headers={"Host": "evil.attacker.example"})
    assert blocked.status_code == 400

    allowed = client.get("/api/v1/health", headers={"Host": "api.textile.example"})
    assert allowed.status_code == 200


def test_unexpected_error_hook_receives_sanitized_metadata_without_secrets(tmp_path: Path) -> None:
    captured: list[SanitizedErrorEvent] = []
    register_error_hook(captured.append)
    try:
        app = create_app(
            Settings(
                app_env="development",
                database_url=f"sqlite:///{(tmp_path / 'err.db').as_posix()}",
                local_storage_path=str(tmp_path / "storage"),
            )
        )

        @app.get("/api/v1/_phase15-crash")
        def _crash() -> None:
            raise RuntimeError(
                r"Read C:\private\org\art.png failed with "
                "postgresql+psycopg://admin:supersecret@db.internal:5432/prod "
                "Bearer header.payload.sig"
            )

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/api/v1/_phase15-crash")
        assert response.status_code == 500
        body = response.json()
        assert "supersecret" not in response.text
        assert len(captured) == 1
        event = captured[0]
        assert event.exception_type == "RuntimeError"
        assert event.route == "/api/v1/_phase15-crash"
        assert event.request_id == body["error"]["request_id"]
        assert "supersecret" not in event.message
        assert "header.payload.sig" not in event.message
        assert r"C:\private" not in event.message
        assert "[PATH]" in event.message
    finally:
        clear_error_hooks()


def test_storage_retention_cleanup_preserves_immutable_and_recent_files(tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    storage = LocalStorageBackend(storage_root)
    immutable_key = "orgs/org-1/artworks/art-1/source.png"
    storage.put_bytes(immutable_key, b"immutable-png-bytes")

    tmp_dir = storage_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    stale_upload = tmp_dir / "upload_stale.tmp"
    stale_derived = tmp_dir / "derived_stale.tmp"
    fresh_upload = tmp_dir / "upload_fresh.tmp"
    unrelated_file = tmp_dir / "operator_note.txt"

    stale_upload.write_bytes(b"12345")
    stale_derived.write_bytes(b"1234567")
    fresh_upload.write_bytes(b"recent")
    unrelated_file.write_bytes(b"keep")

    now = time.time() + 10.0
    # Mark only fresh_upload as newer than cutoff while stale files fall well past 24h ahead check.
    old_mtime = now - (30 * 3600)
    os.utime(stale_upload, (old_mtime, old_mtime))
    os.utime(stale_derived, (old_mtime, old_mtime))
    os.utime(unrelated_file, (old_mtime, old_mtime))

    settings = Settings(local_storage_path=str(storage_root), temp_file_max_age_hours=24)

    dry_summary = run_storage_retention_cleanup(
        None,
        settings=settings,
        storage=storage,
        dry_run=True,
        now_epoch=now,
    )
    assert dry_summary.dry_run is True
    assert dry_summary.temp_files_removed == 2
    assert dry_summary.temp_bytes_reclaimed == 12
    assert dry_summary.preserved_recent_temp_files == 1
    assert stale_upload.exists()
    assert stale_derived.exists()

    apply_summary = run_storage_retention_cleanup(
        None,
        settings=settings,
        storage=storage,
        dry_run=False,
        now_epoch=now,
    )
    assert apply_summary.dry_run is False
    assert apply_summary.temp_files_removed == 2
    assert apply_summary.temp_bytes_reclaimed == 12
    assert not stale_upload.exists()
    assert not stale_derived.exists()
    assert fresh_upload.exists()
    assert unrelated_file.exists()
    assert storage.read_bytes(immutable_key) == b"immutable-png-bytes"


def test_local_backup_restore_drill_passes() -> None:
    module = _load_backup_script_module()
    result = module.run_local_backup_restore_drill()
    assert result.passed is True
    assert result.checksum_mismatches == 0
    assert result.objects_verified == 1
    assert result.tables_verified >= 20
    assert result.alembic_head == "20261208_0015"


def test_sentry_init_noop_without_dsn_and_in_test_mode() -> None:
    assert init_sentry(Settings(app_env="production", sentry_dsn=None)) is False
    assert init_sentry(Settings(app_env="production", sentry_dsn=SecretStr("   "))) is False
    assert (
        init_sentry(
            Settings(
                app_env="test",
                sentry_dsn=SecretStr("https://public@example.ingest.sentry.io/123"),
            )
        )
        is False
    )


def test_scrub_sentry_event_removes_pii_cookies_body_headers_and_frame_vars() -> None:
    raw_event: dict[str, Any] = {
        "request": {
            "url": "https://api.example.com/api/v1/exports?token=secret-tok&ok=1",
            "query_string": "access_token=jwt-query&page=2",
            "cookies": {"session": "cookie-secret"},
            "data": {"password": "pw", "artwork_bytes": "PNGDATA"},
            "env": {"DATABASE_URL": "postgresql://u:p@host/db"},
            "headers": {
                "Authorization": "Bearer super.jwt.token",
                "Cookie": "session=cookie-secret",
                "X-CSRF-Token": "csrf-secret",
                "X-API-Key": "api-secret",
                "apikey": "sb-secret",
                "X-Safe": "ok",
            },
        },
        "user": {
            "id": "usr-opaque-1",
            "email": "designer@example.com",
            "ip_address": "203.0.113.10",
            "username": "designer",
            "name": "Jane Doe",
        },
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "value": (
                        r"Open C:\secret\design.psd failed for owner@example.com "
                        "postgresql://admin:dbpass@db.internal:5432/prod"
                    ),
                    "stacktrace": {
                        "frames": [
                            {
                                "filename": "worker.py",
                                "vars": {"raw_password": "hidden"},
                            }
                        ]
                    },
                }
            ]
        },
        "extra": {"token": "extra-secret", "stage": "export_build"},
        "breadcrumbs": {
            "values": [
                {
                    "message": "Login failed for alice@example.com password=mysecret",
                    "data": {"authorization": "Bearer abc", "ok": True},
                }
            ]
        },
    }

    scrubbed = scrub_sentry_event(raw_event, None)
    serialized = json.dumps(scrubbed)

    assert "cookies" not in scrubbed["request"]
    assert "env" not in scrubbed["request"]
    assert scrubbed["request"]["data"] == "[OMITTED]"
    assert scrubbed["request"]["headers"]["Authorization"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["Cookie"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["X-CSRF-Token"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["X-API-Key"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["apikey"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["X-Safe"] == "ok"
    assert scrubbed["user"] == {"id": "usr-opaque-1"}
    assert "vars" not in scrubbed["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert scrubbed["extra"]["token"] == "[REDACTED]"
    assert scrubbed["extra"]["stage"] == "export_build"
    assert scrubbed["breadcrumbs"]["values"][0]["data"]["authorization"] == "[REDACTED]"
    assert scrubbed["breadcrumbs"]["values"][0]["data"]["ok"] is True

    for forbidden in (
        "secret-tok",
        "jwt-query",
        "cookie-secret",
        "PNGDATA",
        "super.jwt.token",
        "csrf-secret",
        "api-secret",
        "sb-secret",
        "designer@example.com",
        "203.0.113.10",
        "owner@example.com",
        "dbpass",
        r"C:\secret",
        "raw_password",
        "extra-secret",
        "alice@example.com",
        "mysecret",
    ):
        assert forbidden not in serialized


def test_sentry_captures_500_and_worker_exception_and_ignores_401_422(tmp_path: Path) -> None:
    captured_events: list[dict[str, Any]] = []

    class _RecordingTransport(Transport):
        def capture_envelope(self, envelope: Envelope) -> None:
            event = envelope.get_event()
            if event is not None:
                captured_events.append(dict(event))

    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'sentry.db').as_posix()}",
        local_storage_path=str(tmp_path / "storage"),
    )

    try:
        sentry_sdk.init(
            dsn="https://public@example.ingest.sentry.io/123",
            environment="test-sentry",
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            before_send=scrub_sentry_event,
            transport=_RecordingTransport(),
            integrations=[
                FastApiIntegration(transaction_style="endpoint"),
                SqlalchemyIntegration(),
                LoggingIntegration(level=logging.INFO, event_level=None),
            ],
        )
        app = create_app(settings)

        @app.get("/api/v1/_sentry-unauth")
        def _unauth() -> None:
            raise UnauthorizedError(code="INVALID_CREDENTIALS", message="Invalid credentials.")

        @app.get("/api/v1/_sentry-validate")
        def _validate(count: int) -> dict[str, int]:
            return {"count": count}

        @app.get("/api/v1/_sentry-crash")
        def _crash() -> None:
            pw = "super" + "secret"
            tok = "header.pay" + "load.sig"
            addr = "user" + "@example.com"
            path = "C:\\pri" + "vate\\org\\art.psd"
            raise RuntimeError(
                f"Read {path} failed for {addr} "
                f"postgresql+psycopg://admin:{pw}@db.internal:5432/prod "
                f"Bearer {tok}"
            )

        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/v1/_sentry-unauth").status_code == 401
        assert client.get("/api/v1/_sentry-validate?count=abc").status_code == 422
        assert captured_events == []

        crash_response = client.get(
            "/api/v1/_sentry-crash",
            headers={
                "Authorization": "Bearer live.jwt.token",
                "Cookie": "ts_session=secret-cookie",
                "X-CSRF-Token": "csrf-val",
            },
        )
        assert crash_response.status_code == 500
        assert len(captured_events) == 1
        http_event = captured_events[0]
        body_request_id = crash_response.json()["error"]["request_id"]
        assert body_request_id
        assert crash_response.headers["X-Request-ID"] == body_request_id
        assert http_event["tags"]["route"] == "/api/v1/_sentry-crash"
        assert http_event["tags"]["method"] == "GET"
        assert http_event["tags"]["request_id"] == body_request_id
        http_json = json.dumps(http_event)
        for forbidden in (
            "supersecret",
            "header.payload.sig",
            "live.jwt.token",
            "secret-cookie",
            "csrf-val",
            "user@example.com",
            r"C:\private",
        ):
            assert forbidden not in http_json

        worker_pw = "worker" + "pass"
        worker_path = "/var/" + "data/art.png"
        report_worker_exception(
            exc=RuntimeError(f"Worker crash {worker_path} password={worker_pw}"),
            stage="colour_separation",
            run_id="run-42",
            settings=settings,
            job_id="job-9",
            error_code="SEPARATION_EXECUTION_FAILED",
            duration_ms=1234,
        )
        assert len(captured_events) == 2
        worker_event = captured_events[1]
        assert worker_event["tags"]["processing_stage"] == "colour_separation"
        assert worker_event["tags"]["run_id"] == "run-42"
        assert worker_event["tags"]["job_id"] == "job-9"
        assert worker_event["tags"]["error_code"] == "SEPARATION_EXECUTION_FAILED"
        assert worker_event["tags"]["duration_ms"] == "1234"
        worker_json = json.dumps(worker_event)
        assert worker_pw not in worker_json
        assert "/var/data" not in worker_json
        assert "[PATH]" in worker_json
    finally:
        sentry_sdk.init(dsn=None)
