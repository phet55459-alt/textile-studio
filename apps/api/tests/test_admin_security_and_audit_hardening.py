"""Phase 13 security, RBAC, tenant isolation, storage auth, rate-limit & audit regression tests."""

import io
import json
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    AuditAction,
    AuditOutcome,
    AuthProvider,
    InvitationStatus,
    MembershipStatus,
    OrgRole,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import (
    Base,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    User,
)
from app.services.audit import record_audit_event
from app.services.storage.backend import LocalStorageBackend, SupabaseS3StorageBackend


def _make_png_bytes() -> bytes:
    img = Image.new("RGBA", (20, 16))
    for y in range(16):
        for x in range(20):
            img.putpixel((x, y), (24, 54, 111, 255) if y < 8 else (184, 154, 88, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_member(
    session: Session,
    *,
    org: Organization,
    email: str,
    full_name: str,
    role_key: OrgRole,
    password_hash: str,
) -> User:
    roles = seed_role_catalog(session)
    user = User(
        email=email,
        full_name=full_name,
        password_hash=password_hash,
        auth_provider=AuthProvider.LOCAL,
        is_active=True,
    )
    session.add(user)
    session.flush()
    session.add(
        OrganizationMembership(
            organization_id=org.id,
            user_id=user.id,
            role_id=roles[role_key].id,
            status=MembershipStatus.ACTIVE,
        )
    )
    session.flush()
    return user


def _login(app: FastAPI, email: str, password: str) -> tuple[TestClient, str]:
    client = TestClient(app)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    csrf = client.cookies.get("ts_csrf")
    assert csrf is not None
    return client, csrf


def _build_env(
    tmp_path: Path,
    *,
    auth_limit: int = 200,
    upload_limit: int = 30,
    processing_limit: int = 40,
    export_limit: int = 30,
) -> tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings, Path]:
    get_rate_limiter().reset()
    db_file = tmp_path / f"phase13_{uuid.uuid4().hex[:8]}.db"
    storage_dir = tmp_path / f"storage_{uuid.uuid4().hex[:8]}"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)

    password = "Phase13Password!"
    pw_hash = hash_password(password)
    with sf() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Org Alpha", slug="org-alpha")
        org_b = Organization(name="Org Beta", slug="org-beta")
        s.add_all([org_a, org_b])
        s.flush()
        _create_member(
            s,
            org=org_a,
            email="owner@alpha.test",
            full_name="Alpha Owner",
            role_key=OrgRole.OWNER_ADMIN,
            password_hash=pw_hash,
        )
        _create_member(
            s,
            org=org_a,
            email="prepress@alpha.test",
            full_name="Alpha Prepress",
            role_key=OrgRole.PREPRESS_OPERATOR,
            password_hash=pw_hash,
        )
        _create_member(
            s,
            org=org_a,
            email="viewer@alpha.test",
            full_name="Alpha Viewer",
            role_key=OrgRole.VIEWER,
            password_hash=pw_hash,
        )
        _create_member(
            s,
            org=org_b,
            email="owner@beta.test",
            full_name="Beta Owner",
            role_key=OrgRole.OWNER_ADMIN,
            password_hash=pw_hash,
        )
        s.commit()

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=auth_limit,
        auth_rate_limit_window_seconds=60,
        upload_rate_limit_requests=upload_limit,
        upload_rate_limit_window_seconds=60,
        processing_rate_limit_requests=processing_limit,
        processing_rate_limit_window_seconds=60,
        export_rate_limit_requests=export_limit,
        export_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    return app, sf, password, {"a": org_a, "b": org_b}, settings, storage_dir


@pytest.fixture()
def sec_env(
    tmp_path: Path,
) -> Generator[
    tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
    None,
    None,
]:
    app, sf, password, orgs, settings, _ = _build_env(tmp_path)
    yield app, sf, password, orgs, settings
    get_rate_limiter().reset()


def test_phase13_org_settings_ai_training_guard_and_member_lifecycle(
    sec_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    app, sf, password, orgs, _ = sec_env
    org_a_id = str(orgs["a"].id)
    owner, o_csrf = _login(app, "owner@alpha.test", password)
    prepress, p_csrf = _login(app, "prepress@alpha.test", password)
    viewer, v_csrf = _login(app, "viewer@alpha.test", password)

    # Non-admin roles cannot view or mutate settings, members, or audit logs
    for client, csrf in ((prepress, p_csrf), (viewer, v_csrf)):
        assert client.get(f"/api/v1/organizations/{org_a_id}/settings").status_code == 403
        assert (
            client.patch(
                f"/api/v1/organizations/{org_a_id}/settings",
                json={"name": "Nope"},
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 403
        )
        assert client.get(f"/api/v1/organizations/{org_a_id}/members").status_code == 403
        assert client.get(f"/api/v1/organizations/{org_a_id}/audit-logs").status_code == 403

    # Whitespace-only org name rejected; AI training opt-in rejected while unimplemented
    bad_name = owner.patch(
        f"/api/v1/organizations/{org_a_id}/settings",
        json={"name": "   "},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert bad_name.status_code == 422
    assert bad_name.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_ai = owner.patch(
        f"/api/v1/organizations/{org_a_id}/settings",
        json={"settings_json": {"allow_self_approval": False, "ai_training_opt_in": True}},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert bad_ai.status_code == 422

    # Valid profile & governance settings persist
    ok_settings = owner.patch(
        f"/api/v1/organizations/{org_a_id}/settings",
        json={
            "name": "Alpha Textile Printworks",
            "settings_json": {
                "allow_self_approval": False,
                "ai_training_opt_in": False,
                "default_timezone": "Asia/Kolkata",
                "workspace_notes": "Two-shift textile studio",
            },
        },
        headers={"X-CSRF-Token": o_csrf},
    )
    assert ok_settings.status_code == 200
    assert ok_settings.json()["name"] == "Alpha Textile Printworks"
    assert ok_settings.json()["settings_json"]["default_timezone"] == "Asia/Kolkata"

    # Last owner protection blocks removal; duplicate invite revokes stale pending token
    members = owner.get(f"/api/v1/organizations/{org_a_id}/members").json()
    owner_mem = next(m for m in members if m["email"] == "owner@alpha.test")
    del_last = owner.delete(
        f"/api/v1/organizations/{org_a_id}/members/{owner_mem['membership_id']}",
        headers={"X-CSRF-Token": o_csrf},
    )
    assert del_last.status_code == 409
    assert del_last.json()["error"]["code"] == "LAST_OWNER_REQUIRED"

    inv1 = owner.post(
        f"/api/v1/organizations/{org_a_id}/invitations",
        json={"email": "new@alpha.test", "role_key": "designer"},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert inv1.status_code == 201
    inv2 = owner.post(
        f"/api/v1/organizations/{org_a_id}/invitations",
        json={"email": "new@alpha.test", "role_key": "prepress_operator"},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert inv2.status_code == 201
    with sf() as s:
        invites = s.scalars(
            select(OrganizationInvitation).where(
                OrganizationInvitation.organization_id == orgs["a"].id,
                OrganizationInvitation.email == "new@alpha.test",
            )
        ).all()
        assert sum(1 for i in invites if i.status == InvitationStatus.PENDING) == 1
        assert sum(1 for i in invites if i.status == InvitationStatus.REVOKED) == 1

    # Role change takes effect immediately server-side and revokes existing session
    viewer_mem = next(m for m in members if m["email"] == "viewer@alpha.test")
    assert (
        viewer.patch(
            f"/api/v1/organizations/{org_a_id}/members/{viewer_mem['membership_id']}",
            json={"role_key": "owner_admin"},
            headers={"X-CSRF-Token": v_csrf},
        ).status_code
        == 403
    )
    role_upd = owner.patch(
        f"/api/v1/organizations/{org_a_id}/members/{viewer_mem['membership_id']}",
        json={"role_key": "designer"},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert role_upd.status_code == 200
    assert role_upd.json()["role_key"] == "designer"
    assert viewer.get(f"/api/v1/organizations/{org_a_id}/overview").status_code == 401


def test_phase13_cross_tenant_isolation_and_storage_security(
    sec_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    app, _, password, orgs, settings = sec_env
    org_a_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)
    owner_a, a_csrf = _login(app, "owner@alpha.test", password)
    prepress_a, pa_csrf = _login(app, "prepress@alpha.test", password)
    owner_b, b_csrf = _login(app, "owner@beta.test", password)

    proj_id = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/projects",
        json={"name": "Confidential Linen"},
        headers={"X-CSRF-Token": a_csrf},
    ).json()["id"]
    job_id = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/projects/{proj_id}/jobs",
        json={"name": "Linen Crest"},
        headers={"X-CSRF-Token": a_csrf},
    ).json()["id"]
    up = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("crest.png", _make_png_bytes(), "image/png")},
        headers={"X-CSRF-Token": a_csrf},
    ).json()
    asset_id = up["source_asset"]["id"]

    # Create full workflow up to export on Org A
    assert (
        prepress_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": pa_csrf},
        ).status_code
        == 202
    )
    pal_id = prepress_a.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]["id"]
    assert (
        prepress_a.patch(
            f"/api/v1/organizations/{org_a_id}/palettes/{pal_id}",
            json={"is_confirmed": True},
            headers={"X-CSRF-Token": pa_csrf},
        ).status_code
        == 200
    )
    assert (
        prepress_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separations",
            json={"matching_rule": "exact_rgb"},
            headers={"X-CSRF-Token": pa_csrf},
        ).status_code
        == 202
    )
    rev_id = prepress_a.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separations").json()[
        "active_separation_set"
    ]["revision_id"]
    pf = prepress_a.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
        headers={"X-CSRF-Token": pa_csrf},
    ).json()
    exp_id = prepress_a.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "zip_bundle",
            "preflight_report_id": pf["id"],
        },
        headers={"X-CSRF-Token": pa_csrf},
    ).json()["id"]
    dl_url = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": a_csrf},
    ).json()["download_url"]

    # Org B owner tries every Org A route and Org-B-aliased IDs -> strict 403/404 denial
    for url in (
        f"/api/v1/organizations/{org_a_id}/projects/{proj_id}",
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset_id}/preview",
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset_id}/download",
        f"/api/v1/organizations/{org_a_id}/palettes/{pal_id}",
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions",
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}",
        f"/api/v1/organizations/{org_a_id}/audit-logs",
    ):
        assert owner_b.get(url).status_code == 403

    assert owner_b.get(f"/api/v1/organizations/{org_b_id}/jobs/{job_id}").status_code == 404
    assert owner_b.get(f"/api/v1/organizations/{org_b_id}/palettes/{pal_id}").status_code == 404
    assert owner_b.get(f"/api/v1/organizations/{org_b_id}/exports/{exp_id}").status_code == 404
    assert (
        owner_b.post(
            f"/api/v1/organizations/{org_b_id}/exports/{exp_id}/download-link",
            headers={"X-CSRF-Token": b_csrf},
        ).status_code
        == 404
    )

    # Remove Prepress Operator -> replayed signed link must be rejected & audited
    members = owner_a.get(f"/api/v1/organizations/{org_a_id}/members").json()
    prepress_mem = next(m for m in members if m["email"] == "prepress@alpha.test")
    p_link = prepress_a.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": pa_csrf},
    ).json()["download_url"]
    assert (
        owner_a.delete(
            f"/api/v1/organizations/{org_a_id}/members/{prepress_mem['membership_id']}",
            headers={"X-CSRF-Token": a_csrf},
        ).status_code
        == 200
    )
    revoked_dl = TestClient(app).get(p_link)
    assert revoked_dl.status_code == 403
    assert revoked_dl.json()["error"]["code"] == "DOWNLOAD_FORBIDDEN"

    # Storage traversal blocked consistently across both Local & S3 storage backends
    local_backend = LocalStorageBackend(settings.local_storage_path)
    s3_settings = settings.model_copy(
        update={
            "supabase_url": "https://example.supabase.co",
            "supabase_service_role_key": SecretStr("test-service-key"),
            "object_storage_bucket": "private-art",
        }
    )
    s3_backend = SupabaseS3StorageBackend(s3_settings)
    for bad_key in ("", "../../etc/passwd", "/abs/path.png", "bad\\key.png", "org\x00key.png"):
        with pytest.raises(ValueError):
            local_backend.read_bytes(bad_key)
        with pytest.raises(ValueError):
            s3_backend._object_url(bad_key)

    # Signed download works for active authorized owner and leaks no storage_key
    valid_dl = owner_a.get(dl_url)
    assert valid_dl.status_code == 200
    assert valid_dl.headers["x-content-type-options"] == "nosniff"
    job_detail_json = json.dumps(
        owner_a.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}").json()
    )
    assert "storage_key" not in job_detail_json


def test_phase13_rate_limiting_across_upload_processing_and_export(tmp_path: Path) -> None:
    app, _, password, orgs, _, _ = _build_env(
        tmp_path,
        auth_limit=50,
        upload_limit=2,
        processing_limit=2,
        export_limit=2,
    )
    try:
        org_a_id = str(orgs["a"].id)
        org_b_id = str(orgs["b"].id)
        owner_a, csrf_a = _login(app, "owner@alpha.test", password)
        owner_b, csrf_b = _login(app, "owner@beta.test", password)

        proj_a = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/projects",
            json={"name": "RL Proj A"},
            headers={"X-CSRF-Token": csrf_a},
        ).json()["id"]
        job_a = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/projects/{proj_a}/jobs",
            json={"name": "RL Job A"},
            headers={"X-CSRF-Token": csrf_a},
        ).json()["id"]

        proj_b = owner_b.post(
            f"/api/v1/organizations/{org_b_id}/projects",
            json={"name": "RL Proj B"},
            headers={"X-CSRF-Token": csrf_b},
        ).json()["id"]
        job_b = owner_b.post(
            f"/api/v1/organizations/{org_b_id}/projects/{proj_b}/jobs",
            json={"name": "RL Job B"},
            headers={"X-CSRF-Token": csrf_b},
        ).json()["id"]

        png = _make_png_bytes()
        # 2 uploads allowed on Org A; 3rd hits 429 RATE_LIMIT_EXCEEDED
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/artwork",
                files={"file": ("a1.png", png, "image/png")},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 201
        )
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/artwork?replace=true",
                files={"file": ("a2.png", png, "image/png")},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 201
        )
        upload_429 = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/artwork?replace=true",
            files={"file": ("a3.png", png, "image/png")},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert upload_429.status_code == 429
        assert upload_429.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert "retry-after" in upload_429.headers

        # Org B upload quota remains isolated from Org A's exhausted quota
        assert (
            owner_b.post(
                f"/api/v1/organizations/{org_b_id}/jobs/{job_b}/artwork",
                files={"file": ("b1.png", png, "image/png")},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 201
        )

        # Processing rate limit (analysis) & export rate limit (download-link / download)
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/analysis",
                json={"mode": "exact"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 202
        )
        pal_id = owner_a.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/analysis").json()[
            "latest_palette"
        ]["id"]
        assert (
            owner_a.patch(
                f"/api/v1/organizations/{org_a_id}/palettes/{pal_id}",
                json={"is_confirmed": True},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 200
        )
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/analysis",
                json={"mode": "exact"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 202
        )
        ana_429 = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert ana_429.status_code == 429

        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/separations",
                json={"matching_rule": "exact_rgb"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 202
        )
        rev_id = owner_a.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/separations").json()[
            "active_separation_set"
        ]["revision_id"]
        pf = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/revisions/{rev_id}/preflight",
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/exports",
                json={
                    "revision_id": rev_id,
                    "export_format": "zip_bundle",
                    "preflight_report_id": pf["id"],
                },
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 202
        )
        assert (
            owner_a.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/exports",
                json={
                    "revision_id": rev_id,
                    "export_format": "zip_bundle",
                    "preflight_report_id": pf["id"],
                },
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 202
        )
        exp_429 = owner_a.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_a}/exports",
            json={
                "revision_id": rev_id,
                "export_format": "zip_bundle",
                "preflight_report_id": pf["id"],
            },
            headers={"X-CSRF-Token": csrf_a},
        )
        assert exp_429.status_code == 429
    finally:
        get_rate_limiter().reset()


def test_phase13_audit_coverage_filtering_pagination_and_secret_scrubbing(
    sec_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    app, sf, password, orgs, _ = sec_env
    org_a_id = str(orgs["a"].id)

    # Record failed login + succeeded login + logout
    anon = TestClient(app)
    bad_login = anon.post(
        "/api/v1/auth/login", json={"email": "owner@alpha.test", "password": "WrongPassword!"}
    )
    assert bad_login.status_code == 401

    owner, o_csrf = _login(app, "owner@alpha.test", password)
    assert (
        owner.patch(
            f"/api/v1/organizations/{org_a_id}/settings",
            json={"name": "Audited Print Studio"},
            headers={"X-CSRF-Token": o_csrf},
        ).status_code
        == 200
    )

    # Attempt logging sensitive keys via audit helper -> must scrub cleanly before persistence
    with sf() as s:
        record_audit_event(
            s,
            organization_id=orgs["a"].id,
            action=AuditAction.SECURITY_EVENT,
            entity_type="diagnostic",
            outcome=AuditOutcome.SUCCESS,
            metadata={
                "event": "redaction_probe",
                "password": "my-secret-password",
                "storage_key": "organizations/raw/secret.png",
                "nested": {"signed_url": "https://example.com?token=secret"},
                "note": "Authorization: Bearer topsecretjwt123",
            },
        )
        s.commit()

    # Query filtered & paginated audit log endpoint
    denied_logs = owner.get(
        f"/api/v1/organizations/{org_a_id}/audit-logs?action=security_event&outcome=failure"
    )
    assert denied_logs.status_code == 200
    dl_json = denied_logs.json()
    assert dl_json["total"] >= 1
    assert any(item["metadata_json"].get("event") == "login_failed" for item in dl_json["items"])

    probe_logs = owner.get(
        f"/api/v1/organizations/{org_a_id}/audit-logs?q=redaction_probe&page=1&page_size=2"
    )
    assert probe_logs.status_code == 200
    probe_json = probe_logs.json()
    assert probe_json["total"] == 1
    meta = probe_json["items"][0]["metadata_json"]
    assert meta["password"] == "[REDACTED]"
    assert meta["storage_key"] == "[REDACTED]"
    assert meta["nested"]["signed_url"] == "[REDACTED]"
    assert "topsecretjwt123" not in meta["note"]
    assert "security_event" in probe_json["available_actions"]

    # Pagination returns distinct slices & actor metadata
    page1 = owner.get(
        f"/api/v1/organizations/{org_a_id}/audit-logs?page=1&page_size=2"
    ).json()
    page2 = owner.get(
        f"/api/v1/organizations/{org_a_id}/audit-logs?page=2&page_size=2"
    ).json()
    assert page1["page"] == 1
    assert page2["page"] == 2
    assert len(page1["items"]) == 2
    assert page1["items"][0]["id"] != page2["items"][0]["id"]
    serialized_all = json.dumps(page1) + json.dumps(page2)
    assert "password_hash" not in serialized_all
    assert "Phase13Password!" not in serialized_all
