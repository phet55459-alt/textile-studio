"""Security, validation, storage, preview recovery, and RBAC tests for Phase 6 artwork intake."""

import hashlib
import io
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    AuditAction,
    AuthProvider,
    MembershipStatus,
    OrgRole,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import (
    ArtworkAsset,
    AuditEvent,
    Base,
    Organization,
    OrganizationMembership,
    User,
)
from app.services.storage.backend import LocalStorageBackend
from app.services.workspace import artwork_service


def _make_png_bytes(
    width: int = 32,
    height: int = 24,
    mode: str = "RGBA",
    dpi: tuple[int, int] | None = (150, 150),
) -> bytes:
    img = Image.new(mode, (width, height), (24, 54, 111, 180) if "A" in mode else (24, 54, 111))
    buf = io.BytesIO()
    if dpi is not None:
        img.save(buf, format="PNG", dpi=dpi)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(
    width: int = 40,
    height: int = 30,
    dpi: tuple[int, int] = (300, 300),
) -> bytes:
    img = Image.new("RGB", (width, height), (184, 154, 88))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", dpi=dpi, quality=92)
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


@pytest.fixture()
def upload_env(
    tmp_path: Path,
) -> Generator[
    tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
    None,
    None,
]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase6_test.db"
    storage_dir = tmp_path / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    password = "Phase6Password123!"
    pw_hash = hash_password(password)

    with session_factory() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Printworks Alpha", slug="printworks-alpha")
        org_b = Organization(name="Printworks Beta", slug="printworks-beta")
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
            email="designer@alpha.test",
            full_name="Alpha Designer",
            role_key=OrgRole.DESIGNER,
            password_hash=pw_hash,
        )
        _create_member(
            s,
            org=org_a,
            email="reviewer@alpha.test",
            full_name="Alpha Reviewer",
            role_key=OrgRole.REVIEWER_APPROVER,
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
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
        max_upload_size_mb=1,
        max_image_pixels=50_000,
        max_image_dimension_px=250,
        thumbnail_max_size_px=128,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    yield app, session_factory, password, {"a": org_a, "b": org_b}, settings

    engine.dispose()
    get_rate_limiter().reset()


def _create_project_and_job(
    client: TestClient, csrf: str, org_id: str, name: str = "Artwork Job"
) -> tuple[str, str]:
    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": f"{name} Project"},
        headers={"X-CSRF-Token": csrf},
    )
    assert proj.status_code == 201, proj.text
    project_id = proj.json()["id"]
    job = client.post(
        f"/api/v1/organizations/{org_id}/projects/{project_id}/jobs",
        json={"name": name},
        headers={"X-CSRF-Token": csrf},
    )
    assert job.status_code == 201, job.text
    return project_id, job.json()["id"]


def test_valid_png_jpeg_upload_metadata_immutable_storage_and_preview(
    upload_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    app, _sf, password, orgs, settings = upload_env
    org_a_id = str(orgs["a"].id)
    designer, d_csrf = _login(app, "designer@alpha.test", password)
    viewer, _v_csrf = _login(app, "viewer@alpha.test", password)

    # Config endpoint exposes provisional defaults safely to authenticated users
    cfg = designer.get("/api/v1/artwork/config")
    assert cfg.status_code == 200
    assert cfg.json()["allowed_formats"] == ["png", "jpeg"]
    assert cfg.json()["limits_provisional"] is True

    _, job_id = _create_project_and_job(designer, d_csrf, org_a_id, "Floral Silk Scarf")

    # Upload RGBA PNG with misleading client MIME type -> server verifies real PNG signature
    png_data = _make_png_bytes(width=64, height=48, mode="RGBA", dpi=(150, 150))
    expected_sha = hashlib.sha256(png_data).hexdigest()

    up = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("paisley scarf.png", png_data, "application/octet-stream")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up.status_code == 201, up.text
    body = up.json()
    asset = body["source_asset"]
    assert asset is not None
    assert "storage_key" not in asset
    assert asset["original_filename"] == "paisley scarf.png"
    assert asset["mime_type"] == "image/png"
    assert asset["width"] == 64
    assert asset["height"] == 48
    assert asset["pixel_count"] == 3072
    assert asset["colour_mode"] == "RGBA"
    assert asset["has_alpha"] is True
    assert asset["embedded_dpi_x"] == pytest.approx(150.0, abs=1.0)
    assert asset["checksum_sha256"] == expected_sha
    assert asset["preview_status"] == "ready"
    assert asset["preview_asset_id"] is not None

    # Viewer can stream private preview thumbnail and download exact bit-for-bit source original
    prev_resp = viewer.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset['id']}/preview"
    )
    assert prev_resp.status_code == 200
    assert prev_resp.headers["content-type"] == "image/png"
    assert "no-store" in prev_resp.headers["cache-control"]
    assert prev_resp.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(prev_resp.content)) as prev_img:
        assert prev_img.format == "PNG"

    dl_resp = viewer.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset['id']}/download"
    )
    assert dl_resp.status_code == 200
    assert dl_resp.content == png_data
    assert "attachment" in dl_resp.headers["content-disposition"]

    # Also test JPEG upload on a second job
    _, jpeg_job_id = _create_project_and_job(designer, d_csrf, org_a_id, "Jacquard Repeat")
    jpg_data = _make_jpeg_bytes(width=80, height=50, dpi=(300, 300))
    up_jpg = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{jpeg_job_id}/artwork",
        files={"file": ("jacquard.jpeg", jpg_data, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up_jpg.status_code == 201
    jpg_asset = up_jpg.json()["source_asset"]
    assert jpg_asset["mime_type"] == "image/jpeg"
    assert jpg_asset["has_alpha"] is False
    assert jpg_asset["embedded_dpi_x"] == pytest.approx(300.0, abs=1.0)

    # A filename in Hindi with an en dash used to break the download header (500).
    _, named_job_id = _create_project_and_job(designer, d_csrf, org_a_id, "Named Artwork")
    named = "डिज़ाइन – final.png"
    up_named = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{named_job_id}/artwork",
        files={"file": (named, png_data, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up_named.status_code == 201, up_named.text
    named_asset = up_named.json()["source_asset"]
    named_dl = viewer.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{named_job_id}/assets/{named_asset['id']}/download"
    )
    assert named_dl.status_code == 200
    assert named_dl.content == png_data
    disposition = named_dl.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="final.png"')
    assert "filename*=UTF-8''%E0%A4%A1" in disposition

    # A stored file that went missing is a clean 404 (not "200 OK" and a broken transfer),
    # and is not recorded as a successful download.
    with _sf() as s:
        stored = s.get(ArtworkAsset, uuid.UUID(named_asset["id"]))
        assert stored is not None
        (settings.local_storage_path / stored.storage_key).unlink()
        logged_before = s.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == AuditAction.ARTWORK_DOWNLOADED)
        )
    lost = viewer.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{named_job_id}/assets/{named_asset['id']}/download"
    )
    assert lost.status_code == 404
    assert lost.json()["error"]["code"] == "ASSET_FILE_MISSING"
    with _sf() as s:
        logged_after = s.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == AuditAction.ARTWORK_DOWNLOADED)
        )
    assert logged_after == logged_before

    # Confirm no staging temp files remain in .tmp
    tmp_dir = settings.local_storage_path / ".tmp"
    assert list(tmp_dir.iterdir()) == []


def test_invalid_spoofed_corrupt_oversized_pixel_bomb_and_traversal_rejected(
    upload_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    app, _sf, password, orgs, settings = upload_env
    org_a_id = str(orgs["a"].id)
    designer, d_csrf = _login(app, "designer@alpha.test", password)
    _, job_id = _create_project_and_job(designer, d_csrf, org_a_id, "Validation Target")

    # 1. Path traversal filename blocked
    png_ok = _make_png_bytes()
    traversal = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("../../etc/passwd.png", png_ok, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert traversal.status_code == 400
    assert traversal.json()["error"]["code"] == "INVALID_FILENAME"

    # 2. Unsupported format (SVG disguised as SVG / fake PNG header)
    fake_svg = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("vector.png", b"<svg onload=alert(1)></svg>", "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert fake_svg.status_code == 400
    assert fake_svg.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    # 3. Disallowed extension (.gif / .webp)
    bad_ext = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("anim.gif", b"GIF89a...", "image/gif")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    # 4. Spoofed extension (.png extension containing genuine JPEG bytes)
    jpg_bytes = _make_jpeg_bytes()
    mismatch = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("spoofed.png", jpg_bytes, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "EXTENSION_SIGNATURE_MISMATCH"

    # 5. Truncated/corrupt PNG & JPEG data stream
    corrupt_png = png_ok[:28]
    corrupt = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("broken.png", corrupt_png, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert corrupt.status_code == 400
    assert corrupt.json()["error"]["code"] == "CORRUPT_IMAGE_FILE"

    # 6. Oversized upload aborted mid-stream with 413 FILE_TOO_LARGE (test cap = 1 MB)
    oversized_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (1_100_000))
    too_big = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("huge.png", oversized_bytes, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert list((settings.local_storage_path / ".tmp").iterdir()) == []

    # 7. Image exceeding configured axis dimension cap (250 px in fixture)
    too_wide = _make_png_bytes(width=300, height=20)
    axis_err = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("wide.png", too_wide, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert axis_err.status_code == 400
    assert axis_err.json()["error"]["code"] == "IMAGE_DIMENSIONS_EXCEEDED"

    # 8. Image exceeding max_image_pixels (50,000 px in fixture) within axis limit
    too_many_px = _make_png_bytes(width=240, height=240)  # 57,600 > 50,000
    px_err = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("dense.png", too_many_px, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert px_err.status_code == 400
    assert px_err.json()["error"]["code"] == "IMAGE_TOO_LARGE_PIXELS"


def test_preview_failure_is_recoverable_and_replace_remove_preserves_original_and_rbac(
    upload_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _sf, password, orgs, _settings = upload_env
    org_a_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)

    designer, d_csrf = _login(app, "designer@alpha.test", password)
    reviewer, r_csrf = _login(app, "reviewer@alpha.test", password)
    viewer, v_csrf = _login(app, "viewer@alpha.test", password)
    owner_b, _b_csrf = _login(app, "owner@beta.test", password)

    _, job_id = _create_project_and_job(designer, d_csrf, org_a_id, "Replaceable Scarf")

    # Simulate preview failure while preserving original source intake
    def _boom(*_args: object, **_kwargs: object) -> bytes:
        raise RuntimeError("Simulated preview failure")

    monkeypatch.setattr(artwork_service, "generate_thumbnail_png_bytes", _boom)

    v1_bytes = _make_png_bytes(width=48, height=48, mode="RGB")
    up1 = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("v1_master.png", v1_bytes, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up1.status_code == 201
    asset1 = up1.json()["source_asset"]
    assert asset1["preview_status"] == "failed"
    assert asset1["preview_error"] is not None

    # Preview route returns 404 until recovered, while source download already serves intact v1
    assert (
        designer.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/preview"
        ).status_code
        == 404
    )
    assert (
        designer.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/download"
        ).content
        == v1_bytes
    )

    # Restore preview generator & recover via retry-preview
    monkeypatch.undo()
    retry_resp = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/retry-preview",
        headers={"X-CSRF-Token": d_csrf},
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["source_asset"]["preview_status"] == "ready"
    assert (
        designer.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/preview"
        ).status_code
        == 200
    )

    # Duplicate upload without replace=true returns 409 SOURCE_ASSET_EXISTS
    v2_bytes = _make_jpeg_bytes(width=72, height=60)
    conflict_up = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("v2_master.jpg", v2_bytes, "image/jpeg")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert conflict_up.status_code == 409
    assert conflict_up.json()["error"]["code"] == "SOURCE_ASSET_EXISTS"

    # Viewer and Reviewer cannot upload, replace, retry preview, or remove (403)
    for denied_client, denied_csrf in ((viewer, v_csrf), (reviewer, r_csrf)):
        assert (
            denied_client.post(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork?replace=true",
                files={"file": ("v2_master.jpg", v2_bytes, "image/jpeg")},
                headers={"X-CSRF-Token": denied_csrf},
            ).status_code
            == 403
        )
        assert (
            denied_client.delete(
                f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}",
                headers={"X-CSRF-Token": denied_csrf},
            ).status_code
            == 403
        )

    # Cross-org access from Org B denied cleanly (403 on Org A path, 404 when swapping Org B)
    assert (
        owner_b.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/preview"
        ).status_code
        == 403
    )
    assert (
        owner_b.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/download"
        ).status_code
        == 403
    )
    assert (
        owner_b.get(
            f"/api/v1/organizations/{org_b_id}/jobs/{job_id}/assets/{asset1['id']}/preview"
        ).status_code
        == 404
    )

    # Replace with replace=true switches active source while preserving v1 intact
    rep = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("v2_master.jpg", v2_bytes, "image/jpeg")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert rep.status_code == 201
    rep_body = rep.json()
    asset2 = rep_body["source_asset"]
    assert asset2["id"] != asset1["id"]
    assert asset2["mime_type"] == "image/jpeg"
    assert len(rep_body["preserved_source_assets"]) == 1
    assert rep_body["preserved_source_assets"][0]["id"] == asset1["id"]

    # Preserved v1 original bytes remain untouched and downloadable
    assert (
        designer.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset1['id']}/download"
        ).content
        == v1_bytes
    )

    # Remove active source detaches from job while keeping preserved history
    rem = designer.delete(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{asset2['id']}",
        headers={"X-CSRF-Token": d_csrf},
    )
    assert rem.status_code == 200
    assert rem.json()["source_asset"] is None
    assert len(rem.json()["preserved_source_assets"]) == 2

    # Locking/approving a job prevents modifying artwork afterwards
    up3 = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("final.png", v1_bytes, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up3.status_code == 201
    final_asset_id = up3.json()["source_asset"]["id"]
    designer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"status": "needs_review"},
        headers={"X-CSRF-Token": d_csrf},
    )
    reviewer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"status": "approved"},
        headers={"X-CSRF-Token": r_csrf},
    )
    locked_rem = designer.delete(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/assets/{final_asset_id}",
        headers={"X-CSRF-Token": d_csrf},
    )
    assert locked_rem.status_code == 409
    assert locked_rem.json()["error"]["code"] == "JOB_LOCKED_FOR_UPLOAD"


def test_local_storage_backend_blocks_key_traversal(tmp_path: Path) -> None:
    backend = LocalStorageBackend(tmp_path / "vault")
    for bad_key in ("../escape.png", "/abs/path.png", "organizations/../../escape.png", ".tmp/x"):
        with pytest.raises(ValueError):
            backend.put_bytes(bad_key, b"data")


def test_metadata_extraction_handles_missing_and_embedded_exif_tags_independently(
    upload_env: tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], Settings],
) -> None:
    """High-colour files with missing metadata succeed and EXIF tags extract safely."""
    app, _sf, password, orgs, _settings = upload_env
    org_a_id = str(orgs["a"].id)
    designer, d_csrf = _login(app, "designer@alpha.test", password)

    _, job1_id = _create_project_and_job(designer, d_csrf, org_a_id, "No Metadata High Colour")
    # Build >300 unique colours PNG with NO DPI and NO EXIF/text metadata
    high_colour = Image.new("RGB", (40, 20))
    for y in range(20):
        for x in range(40):
            high_colour.putpixel((x, y), ((x * 6) % 256, (y * 12) % 256, (x + y * 5) % 256))
    png_buf = io.BytesIO()
    high_colour.save(png_buf, format="PNG")
    raw_png = png_buf.getvalue()

    up_plain = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job1_id}/artwork",
        files={"file": ("gradient-no-meta.png", raw_png, "image/png")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up_plain.status_code == 201, up_plain.text
    asset_plain = up_plain.json()["source_asset"]
    assert asset_plain["width"] == 40
    assert asset_plain["height"] == 20
    assert asset_plain["colour_mode"] == "RGB"
    assert asset_plain["has_alpha"] is False
    assert asset_plain["embedded_dpi_x"] is None
    assert asset_plain["embedded_dpi_y"] is None
    assert asset_plain["embedded_metadata"] == {}

    # Upload JPEG with EXIF tags -> safe tags extracted cleanly without mutating bytes
    _, job2_id = _create_project_and_job(designer, d_csrf, org_a_id, "EXIF Tagged Artwork")
    jpeg_img = Image.new("RGB", (32, 32), (184, 154, 88))
    exif_obj = Image.Exif()
    exif_obj[274] = 6  # Orientation
    exif_obj[305] = "Textile Studio QA"  # Software
    jpeg_buf = io.BytesIO()
    jpeg_img.save(jpeg_buf, format="JPEG", dpi=(240, 240), exif=exif_obj.tobytes(), quality=90)
    raw_jpeg = jpeg_buf.getvalue()

    up_exif = designer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job2_id}/artwork",
        files={"file": ("tagged-scan.jpg", raw_jpeg, "image/jpeg")},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert up_exif.status_code == 201, up_exif.text
    asset_exif = up_exif.json()["source_asset"]
    assert asset_exif["mime_type"] == "image/jpeg"
    assert asset_exif["embedded_dpi_x"] == pytest.approx(240.0, abs=1.0)
    assert asset_exif["embedded_metadata"]["exif"]["Orientation"] == 6
    assert asset_exif["embedded_metadata"]["exif"]["Software"] == "Textile Studio QA"
    dl_jpeg = designer.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job2_id}/assets/{asset_exif['id']}/download"
    )
    assert dl_jpeg.status_code == 200
    assert dl_jpeg.content == raw_jpeg


def test_supabase_storage_maps_400_not_found_and_404_to_missing_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import httpx

    from app.core.errors import NotFoundError, ServiceUnavailableError
    from app.services.storage.backend import SupabaseS3StorageBackend

    settings = Settings(
        storage_backend="s3",
        supabase_url="https://project.supabase.co",
        supabase_service_role_key="service-role-key",
        object_storage_bucket="textile-studio-private",
        local_storage_path=str(tmp_path),
    )
    backend = SupabaseS3StorageBackend(settings)
    key = (
        f"organizations/{uuid.uuid4()}/jobs/{uuid.uuid4()}/previews/{uuid.uuid4()}.png"
    )

    def _fake_get_400(url: str, headers: dict[str, str], timeout: float) -> httpx.Response:
        return httpx.Response(
            400,
            json={"statusCode": "404", "error": "not_found", "message": "Object not found"},
        )

    monkeypatch.setattr(httpx, "get", _fake_get_400)
    with pytest.raises(NotFoundError) as missing_exc:
        backend.read_bytes(key)
    assert missing_exc.value.code == "ASSET_FILE_MISSING"

    def _fake_get_502(url: str, headers: dict[str, str], timeout: float) -> httpx.Response:
        return httpx.Response(502, text="Bad Gateway")

    monkeypatch.setattr(httpx, "get", _fake_get_502)
    with pytest.raises(ServiceUnavailableError) as outage_exc:
        backend.read_bytes(key)
    assert outage_exc.value.code == "STORAGE_READ_FAILED"

    def _fake_send_400(
        self: httpx.Client, request: httpx.Request, *, stream: bool = False
    ) -> httpx.Response:
        return httpx.Response(
            400,
            json={"statusCode": "404", "error": "not_found", "message": "Object not found"},
            request=request,
        )

    monkeypatch.setattr(httpx.Client, "send", _fake_send_400)
    with pytest.raises(NotFoundError) as stream_missing_exc:
        backend.iter_chunks(key)
    assert stream_missing_exc.value.code == "ASSET_FILE_MISSING"

    def _fake_send_503(
        self: httpx.Client, request: httpx.Request, *, stream: bool = False
    ) -> httpx.Response:
        return httpx.Response(503, text="Upstream outage", request=request)

    monkeypatch.setattr(httpx.Client, "send", _fake_send_503)
    with pytest.raises(ServiceUnavailableError) as stream_outage_exc:
        backend.iter_chunks(key)
    assert stream_outage_exc.value.code == "STORAGE_READ_FAILED"


def test_task_dispatcher_limits_concurrent_background_tasks(tmp_path: Path) -> None:
    import threading
    import time

    from fastapi import BackgroundTasks

    from app.services.tasks.dispatcher import TaskDispatcher

    engine = build_engine(f"sqlite:///{(tmp_path / 'disp.db').as_posix()}")
    settings = Settings(max_concurrent_background_tasks=1)
    storage = LocalStorageBackend(tmp_path / "vault")
    dispatcher = TaskDispatcher()

    active = 0
    peak_active = 0
    guard = threading.Lock()
    bg = BackgroundTasks()

    def _runner(**_kwargs: object) -> None:
        nonlocal active, peak_active
        with guard:
            active += 1
            peak_active = max(peak_active, active)
        time.sleep(0.05)
        with guard:
            active -= 1

    for _ in range(3):
        dispatcher.dispatch_analysis_run(
            bg,
            _runner,
            run_id=uuid.uuid4(),
            db_bind=engine,
            settings=settings,
            storage=storage,
        )

    threads = [
        threading.Thread(target=task.func, args=task.args, kwargs=task.kwargs)
        for task in bg.tasks
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert peak_active == 1


def test_supabase_storage_chunks_large_objects_transparently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import json

    import httpx

    from app.core.errors import NotFoundError, ServiceUnavailableError
    from app.services.storage.backend import SupabaseS3StorageBackend

    settings = Settings(
        storage_backend="s3",
        supabase_url="https://project.supabase.co",
        supabase_service_role_key="service-role-key",
        object_storage_bucket="textile-studio-private",
        local_storage_path=str(tmp_path),
    )
    backend = SupabaseS3StorageBackend(settings)
    backend.chunk_threshold_bytes = 1024
    backend.chunk_part_bytes = 400

    store: dict[str, bytes] = {}
    prefix = f"{backend.base_url}/storage/v1/object/{backend.bucket}/"

    def _extract_key(url: str) -> str:
        assert url.startswith(prefix)
        return url[len(prefix) :]

    def _fake_post(
        url: str,
        headers: dict[str, str] | None = None,
        content: object = None,
        timeout: float = 60.0,
    ) -> httpx.Response:
        key = _extract_key(url)
        raw = content if isinstance(content, bytes) else b"".join(content)  # type: ignore[arg-type]
        if headers and headers.get("Content-Length") is not None:
            assert int(headers["Content-Length"]) == len(raw)
        store[key] = raw
        return httpx.Response(200, json={"Key": key})

    def _fake_get(
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 60.0,
    ) -> httpx.Response:
        key = _extract_key(url)
        if key not in store:
            return httpx.Response(
                400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"}
            )
        return httpx.Response(200, content=store[key])

    def _fake_head(
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
    ) -> httpx.Response:
        key = _extract_key(url)
        if key not in store:
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-length": str(len(store[key]))})

    def _fake_delete(
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        key = _extract_key(url)
        store.pop(key, None)
        return httpx.Response(200)

    def _fake_send(
        self: httpx.Client, request: httpx.Request, *, stream: bool = False
    ) -> httpx.Response:
        key = _extract_key(str(request.url))
        if key not in store:
            return httpx.Response(
                400,
                json={"statusCode": "404", "error": "not_found", "message": "Object not found"},
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-length": str(len(store[key]))},
            content=store[key],
            request=request,
        )

    monkeypatch.setattr(httpx, "post", _fake_post)
    monkeypatch.setattr(httpx, "get", _fake_get)
    monkeypatch.setattr(httpx, "head", _fake_head)
    monkeypatch.setattr(httpx, "delete", _fake_delete)
    monkeypatch.setattr(httpx.Client, "send", _fake_send)

    large_key = f"organizations/{uuid.uuid4()}/jobs/{uuid.uuid4()}/derived/big.psd"
    payload = b"8BPS" + bytes(i % 251 for i in range(1100))
    backend.put_bytes(large_key, payload)

    assert f"{large_key}.part.0000" in store
    assert f"{large_key}.part.0001" in store
    assert f"{large_key}.part.0002" in store
    manifest = json.loads(store[large_key].decode("utf-8"))
    assert manifest["total_bytes"] == len(payload)

    assert backend.read_bytes(large_key) == payload
    streamed = b"".join(backend.iter_chunks(large_key, chunk_size=128))
    assert streamed == payload

    # Regular small JSON export manifest must not be treated as chunked storage metadata.
    json_key = f"organizations/{uuid.uuid4()}/jobs/{uuid.uuid4()}/derived/manifest.json"
    normal_json = json.dumps({"job_id": "123", "plates": []}).encode("utf-8")
    backend.put_bytes(json_key, normal_json)
    assert backend.read_bytes(json_key) == normal_json
    assert b"".join(backend.iter_chunks(json_key, chunk_size=16)) == normal_json

    # commit_temp_file uses the same chunking transparently and deletes the temp file.
    temp_file = tmp_path / "big_upload.psd"
    temp_file.write_bytes(payload)
    temp_key = f"organizations/{uuid.uuid4()}/jobs/{uuid.uuid4()}/originals/up.psd"
    backend.commit_temp_file(temp_file, temp_key)
    assert not temp_file.exists()
    assert backend.read_bytes(temp_key) == payload

    # delete_object deletes manifest and all parts.
    backend.delete_object(large_key)
    assert large_key not in store
    assert f"{large_key}.part.0000" not in store
    assert f"{large_key}.part.0002" not in store

    # Missing part raises NotFoundError synchronously in iter_chunks.
    store.pop(f"{temp_key}.part.0000")
    with pytest.raises(NotFoundError) as missing_part_exc:
        backend.iter_chunks(temp_key)
    assert missing_part_exc.value.code == "ASSET_FILE_MISSING"

    # Partial failure during chunked upload cleans up previously uploaded parts.
    fail_key = f"organizations/{uuid.uuid4()}/jobs/{uuid.uuid4()}/derived/fail.psd"

    def _fail_second_part(
        url: str,
        headers: dict[str, str] | None = None,
        content: object = None,
        timeout: float = 60.0,
    ) -> httpx.Response:
        key = _extract_key(url)
        if key.endswith(".part.0001"):
            return httpx.Response(400, json={"statusCode": "413", "message": "Payload too large"})
        return _fake_post(url, headers=headers, content=content, timeout=timeout)

    monkeypatch.setattr(httpx, "post", _fail_second_part)
    with pytest.raises(ServiceUnavailableError) as up_exc:
        backend.put_bytes(fail_key, payload)
    assert up_exc.value.code == "STORAGE_UPLOAD_FAILED"
    assert f"{fail_key}.part.0000" not in store
