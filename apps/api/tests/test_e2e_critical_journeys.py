"""Phase 14 end-to-end critical user journeys, bounds limits, stale-task recovery, and isolation."""

import io
import json
import logging
import uuid
import zipfile
from collections.abc import Generator
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    AuditAction,
    AuditActorType,
    AuditOutcome,
    AuthProvider,
    ExportFormat,
    MembershipStatus,
    OrgRole,
    ProcessingStatus,
)
from app.core.logging import RedactionFilter, redact_text, request_id_ctx
from app.core.rate_limit import get_rate_limiter
from app.core.security import create_signed_download_token, hash_password
from app.db.base import utcnow
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import (
    AuditEvent,
    Base,
    Export,
    Organization,
    OrganizationMembership,
    ProcessingRun,
    User,
)
from app.services.storage.backend import LocalStorageBackend, PrivateStorageBackend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher
from app.services.tasks.reconciliation import reconcile_interrupted_tasks_on_startup


def _make_spot_png_bytes(width: int = 36, height: int = 24) -> bytes:
    """Create deterministic 3-colour RGBA PNG with 300 DPI metadata."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[: height // 2, :, :] = [24, 54, 111, 255]  # Navy
    arr[height // 2 : (height * 3) // 4, :, :] = [184, 154, 88, 255]  # Gold
    arr[(height * 3) // 4 :, :, :] = [42, 123, 111, 255]  # Teal
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", dpi=(300, 300))
    return buf.getvalue()


def _make_multicolour_png_bytes(width: int = 24, height: int = 24) -> bytes:
    """Create image exceeding low exact colour limit for quantized fallback testing."""
    yy, xx = np.mgrid[0:height, 0:width]
    arr = np.stack(
        [
            ((xx * 11) % 256).astype(np.uint8),
            ((yy * 11) % 256).astype(np.uint8),
            (((xx + yy) * 7) % 256).astype(np.uint8),
        ],
        axis=2,
    )
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", dpi=(300, 300))
    return buf.getvalue()


class _QueuedOnlyDispatcher(TaskDispatcher):
    """Capture background run tasks without auto-executing so stale state can be tested."""

    def __init__(self) -> None:
        self.queued: list[tuple[Any, dict[str, Any]]] = []

    def _dispatch_run(
        self,
        background_tasks: BackgroundTasks | None,
        runner: Any,
        *,
        run_id: Any,
        db_bind: Engine | Connection,
        settings: Settings,
        storage: PrivateStorageBackend,
    ) -> None:
        sf = sessionmaker(bind=db_bind, autoflush=False, expire_on_commit=False)
        self.queued.append(
            (
                runner,
                {
                    "run_id": run_id,
                    "session_factory": sf,
                    "settings": settings,
                    "storage": storage,
                },
            )
        )

    def drain_all(self) -> None:
        while self.queued:
            runner, kwargs = self.queued.pop(0)
            runner(**kwargs)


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
    settings_kwargs: dict[str, Any] | None = None,
    dispatcher: TaskDispatcher | None = None,
) -> tuple[
    FastAPI,
    sessionmaker[Session],
    str,
    dict[str, Organization],
    LocalStorageBackend,
    Settings,
    Any,
]:
    get_rate_limiter().reset()
    db_file = tmp_path / f"phase14_{uuid.uuid4().hex[:8]}.db"
    storage_dir = tmp_path / f"storage_{uuid.uuid4().hex[:8]}"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)

    password = "Phase14Password!"
    pw_hash = hash_password(password)
    with sf() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Mill Alpha", slug="mill-alpha")
        org_b = Organization(name="Mill Beta", slug="mill-beta")
        s.add_all([org_a, org_b])
        s.flush()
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

    base_kwargs: dict[str, Any] = {
        "app_env": "test",
        "auth_provider": "local",
        "allow_self_registration": True,
        "auth_rate_limit_requests": 200,
        "auth_rate_limit_window_seconds": 60,
        "upload_rate_limit_requests": 200,
        "processing_rate_limit_requests": 200,
        "export_rate_limit_requests": 200,
        "cookie_secure": False,
        "storage_backend": "local",
        "local_storage_path": storage_dir,
    }
    if settings_kwargs:
        base_kwargs.update(settings_kwargs)
    settings = Settings(**base_kwargs)
    app = create_app(settings)
    storage = LocalStorageBackend(storage_dir)

    def _override_db() -> Generator[Session, None, None]:
        with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    if dispatcher is not None:
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher

    return app, sf, password, {"a": org_a, "b": org_b}, storage, settings, engine


QaEnvTuple = tuple[
    FastAPI,
    sessionmaker[Session],
    str,
    dict[str, Organization],
    LocalStorageBackend,
    Settings,
]


@pytest.fixture()
def qa_env(tmp_path: Path) -> Generator[QaEnvTuple, None, None]:
    app, sf, password, orgs, storage, settings, engine = _build_env(tmp_path)
    yield app, sf, password, orgs, storage, settings
    engine.dispose()
    get_rate_limiter().reset()


def test_e2e_critical_production_journey_exact_and_quantized(qa_env: QaEnvTuple) -> None:
    """Verify Login -> Project -> Job -> Upload -> Analysis -> Sep -> Edit -> PF -> Export."""
    app, _, password, orgs, _, _ = qa_env
    org_a_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)

    prepress, csrf = _login(app, "prepress@alpha.test", password)
    viewer, _ = _login(app, "viewer@alpha.test", password)
    outsider, outsider_csrf = _login(app, "owner@beta.test", password)

    # 1. Project & Job creation
    proj = prepress.post(
        f"/api/v1/organizations/{org_a_id}/projects",
        json={"name": "Release QA Damask", "description": "Critical journey check"},
        headers={"X-CSRF-Token": csrf},
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    job = prepress.post(
        f"/api/v1/organizations/{org_a_id}/projects/{project_id}/jobs",
        json={"name": "Three-Ink Damask Tile"},
        headers={"X-CSRF-Token": csrf},
    )
    assert job.status_code == 201
    job_id = job.json()["id"]

    # 2. Upload spot artwork
    up = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/artwork",
        files={"file": ("damask.png", _make_spot_png_bytes(36, 24), "image/png")},
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    assert up.json()["source_asset"]["width"] == 36
    assert up.json()["source_asset"]["height"] == 24

    # 3. Exact analysis -> Confirm Palette -> Generate Separations
    ana_exact = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/analysis",
        json={"mode": "exact"},
        headers={"X-CSRF-Token": csrf},
    )
    assert ana_exact.status_code == 202
    ana_run_status = prepress.get(
        f"/api/v1/organizations/{org_a_id}/processing-runs/{ana_exact.json()['id']}"
    )
    assert ana_run_status.status_code == 200
    assert ana_run_status.json()["status"] == "succeeded"

    ana_state = prepress.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/analysis").json()
    palette_id = ana_state["latest_palette"]["id"]
    assert ana_state["latest_palette"]["unique_colour_count"] == 3

    conf = prepress.patch(
        f"/api/v1/organizations/{org_a_id}/palettes/{palette_id}",
        json={"is_confirmed": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert conf.status_code == 200

    sep = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separations",
        json={"matching_rule": "exact_rgb"},
        headers={"X-CSRF-Token": csrf},
    )
    assert sep.status_code == 202
    sep_run_status = prepress.get(
        f"/api/v1/organizations/{org_a_id}/processing-runs/{sep.json()['id']}"
    )
    assert sep_run_status.status_code == 200
    assert sep_run_status.json()["status"] == "succeeded"

    sep_state = prepress.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separations"
    ).json()
    sep_set = sep_state["active_separation_set"]
    plate_id = sep_set["plates"][0]["id"]

    # 4. Edit & Save Plate Revision
    edit_res = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set['id']}/edits",
        json={
            "plate_id": plate_id,
            "operation_type": "brush",
            "parameters": {"points": [[2, 2], [6, 2]], "size": 2},
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert edit_res.status_code == 200
    draft_set_id = edit_res.json()["separation_set"]["id"]
    target_rev_id = edit_res.json()["separation_set"]["revision_id"]

    save_res = prepress.post(
        (
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}"
            f"/separation-sets/{draft_set_id}/save-revision"
        ),
        json={"notes": "Clean print stroke edge"},
        headers={"X-CSRF-Token": csrf},
    )
    assert save_res.status_code == 200

    # 5. Preflight + Export + Signed Download & Archive Integrity
    pf_res = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{target_rev_id}/preflight",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert pf_res.status_code == 201

    exp_res = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": target_rev_id,
            "export_format": "zip_bundle",
            "preflight_report_id": pf_res.json()["id"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert exp_res.status_code == 202
    exp_id = exp_res.json()["id"]
    exp_poll = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}")
    assert exp_poll.status_code == 200
    assert exp_poll.json()["status"] == "succeeded"

    dl_link = prepress.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": csrf},
    )
    assert dl_link.status_code == 200
    dl_url = dl_link.json()["download_url"]
    dl_resp = prepress.get(dl_url)
    assert dl_resp.status_code == 200
    assert dl_resp.headers["content-type"].startswith("application/zip")

    tampered_dl = prepress.get(f"{dl_url}tampered")
    assert tampered_dl.status_code in (401, 403)

    with zipfile.ZipFile(io.BytesIO(dl_resp.content), mode="r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "manifest.csv" in names
        assert "composite_preview.png" in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["revision_id"] == target_rev_id
        assert manifest["canvas"]["width"] == 36
        assert manifest["canvas"]["height"] == 24
        assert len(manifest["plates"]) == 3
        with Image.open(io.BytesIO(zf.read("composite_preview.png"))) as comp_img:
            assert comp_img.size == (36, 24)

    # 6. Quantized fallback path on high-colour image + RBAC/Isolation assertions
    q_job = prepress.post(
        f"/api/v1/organizations/{org_a_id}/projects/{project_id}/jobs",
        json={"name": "Gradient Motif Quantized"},
        headers={"X-CSRF-Token": csrf},
    ).json()
    q_job_id = q_job["id"]
    prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{q_job_id}/artwork",
        files={"file": ("gradient.png", _make_multicolour_png_bytes(24, 24), "image/png")},
        headers={"X-CSRF-Token": csrf},
    )
    q_ana = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{q_job_id}/analysis",
        json={"mode": "quantized", "target_colour_count": 4, "strategy": "photographic"},
        headers={"X-CSRF-Token": csrf},
    )
    assert q_ana.status_code == 202
    q_poll = prepress.get(
        f"/api/v1/organizations/{org_a_id}/processing-runs/{q_ana.json()['id']}"
    )
    assert q_poll.status_code == 200
    assert q_poll.json()["status"] == "succeeded"

    # Cross-tenant isolation check (Org B cannot access Org A resources)
    assert outsider.get(f"/api/v1/organizations/{org_a_id}/projects/{project_id}").status_code in (
        403,
        404,
    )
    assert (
        outsider.get(
            f"/api/v1/organizations/{org_b_id}/exports/{exp_id}",
        ).status_code
        in (403, 404)
    )
    assert (
        outsider.post(
            f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
            headers={"X-CSRF-Token": outsider_csrf},
        ).status_code
        in (403, 404)
    )

    # Viewer RBAC check (Viewer may read & download, never mutate)
    assert viewer.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports").status_code == 200
    assert (
        viewer.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": viewer.cookies.get("ts_csrf", "")},
        ).status_code
        == 403
    )
    assert (
        viewer.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
            json={"revision_id": target_rev_id, "export_format": "zip_bundle"},
            headers={"X-CSRF-Token": viewer.cookies.get("ts_csrf", "")},
        ).status_code
        == 403
    )


def test_oversized_inputs_and_exact_limit_errors_fail_gracefully(tmp_path: Path) -> None:
    """Oversized bytes, pixels, dimensions, stroke payloads, and colour overflow fail cleanly."""
    app, _, password, orgs, _, _, engine = _build_env(
        tmp_path,
        settings_kwargs={
            "max_upload_size_mb": 1,
            "max_image_pixels": 500,
            "max_image_dimension_px": 30,
            "analysis_max_exact_colours": 6,
        },
    )
    try:
        org_id = str(orgs["a"].id)
        client, csrf = _login(app, "prepress@alpha.test", password)
        proj = client.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={"name": "Bounds QA Project"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job = client.post(
            f"/api/v1/organizations/{org_id}/projects/{proj['id']}/jobs",
            json={"name": "Oversized Test Job"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job_id = job["id"]

        # 1. > max_upload_size_mb (1.2 MB dummy PNG)
        oversized_bytes = b"\x89PNG\r\n\x1a\n" + (b"0" * (1_200_000))
        too_big = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("huge.png", oversized_bytes, "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "FILE_TOO_LARGE"

        # 2. > max_image_dimension_px (40x8 <= 500 px, width 40 > 30)
        wide_png = _make_spot_png_bytes(40, 8)
        too_wide = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("wide.png", wide_png, "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert too_wide.status_code == 400
        assert "DIMENSION" in too_wide.json()["error"]["code"]

        # 3. > max_image_pixels (24x24 = 576 > 500)
        many_px = _make_multicolour_png_bytes(24, 24)
        too_dense = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("dense.png", many_px, "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert too_dense.status_code == 400
        assert "PIXELS" in too_dense.json()["error"]["code"]

        # 4. Upload valid 16x16 (>6 unique colours) -> Exact analysis fails clearly
        small_multi = _make_multicolour_png_bytes(16, 16)
        ok_up = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("multi.png", small_multi, "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert ok_up.status_code == 201

        exact_fail = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": csrf},
        )
        assert exact_fail.status_code == 202
        exact_poll = client.get(
            f"/api/v1/organizations/{org_id}/processing-runs/{exact_fail.json()['id']}"
        ).json()
        assert exact_poll["status"] == "failed"
        assert exact_poll["error_code"] == "EXACT_COLOUR_LIMIT_EXCEEDED"

        # Quantized retry/rerun succeeds cleanly -> test oversized brush stroke rejection (422)
        q_ok = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "quantized", "target_colour_count": 3},
            headers={"X-CSRF-Token": csrf},
        )
        assert q_ok.status_code == 202
        q_ok_poll = client.get(
            f"/api/v1/organizations/{org_id}/processing-runs/{q_ok.json()['id']}"
        ).json()
        assert q_ok_poll["status"] == "succeeded"
        pal_id = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
            "latest_palette"
        ]["id"]
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
            json={"is_confirmed": True},
            headers={"X-CSRF-Token": csrf},
        )
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
            json={"matching_rule": "nearest_cielab"},
            headers={"X-CSRF-Token": csrf},
        )
        sep_set = client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
        ).json()["active_separation_set"]

        huge_stroke = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set['id']}/edits",
            json={
                "plate_id": sep_set["plates"][0]["id"],
                "operation_type": "brush",
                "parameters": {"points": [[1, 1]] * 4500, "size": 2},
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert huge_stroke.status_code == 422
        assert huge_stroke.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        engine.dispose()
        get_rate_limiter().reset()


def test_stale_background_tasks_recover_cleanly_and_retry_succeeds(tmp_path: Path) -> None:
    """Orphaned QUEUED/RUNNING analysis, separation, and export runs time out cleanly and retry."""
    dispatcher = _QueuedOnlyDispatcher()
    app, sf, password, orgs, _, _, engine = _build_env(
        tmp_path,
        settings_kwargs={"stale_task_timeout_seconds": 15},
        dispatcher=dispatcher,
    )
    try:
        org_id = str(orgs["a"].id)
        client, csrf = _login(app, "prepress@alpha.test", password)
        proj = client.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={"name": "Crash Recovery Project"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job = client.post(
            f"/api/v1/organizations/{org_id}/projects/{proj['id']}/jobs",
            json={"name": "Interrupted Jobs"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job_id = job["id"]

        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("spot.png", _make_spot_png_bytes(24, 16), "image/png")},
            headers={"X-CSRF-Token": csrf},
        )

        # 1. Start analysis (stays QUEUED in simulated crash), backdate timestamp past 15s timeout
        ana_run = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": csrf},
        )
        assert ana_run.status_code == 202
        ana_run_id = uuid.UUID(ana_run.json()["id"])
        dispatcher.queued.clear()

        past = utcnow() - timedelta(seconds=120)
        with sf() as s:
            run_row = s.scalar(select(ProcessingRun).where(ProcessingRun.id == ana_run_id))
            assert run_row is not None
            run_row.status = ProcessingStatus.RUNNING
            run_row.started_at = past
            run_row.updated_at = past
            s.commit()

        # Polling reconciles stale task cleanly into failed + audit log
        polled = client.get(f"/api/v1/organizations/{org_id}/processing-runs/{ana_run_id}")
        assert polled.status_code == 200
        assert polled.json()["status"] == "failed"
        assert polled.json()["error_code"] == "TASK_TIMEOUT"

        with sf() as s:
            timeout_audit = s.scalar(
                select(AuditEvent).where(
                    AuditEvent.organization_id == orgs["a"].id,
                    AuditEvent.entity_id == ana_run_id,
                    AuditEvent.actor_type == AuditActorType.SYSTEM,
                    AuditEvent.outcome == AuditOutcome.FAILURE,
                    AuditEvent.action == AuditAction.ANALYSIS_FAILED,
                )
            )
            assert timeout_audit is not None

        # Retry recovers cleanly once worker drains
        retried_ana = client.post(
            f"/api/v1/organizations/{org_id}/processing-runs/{ana_run_id}/retry",
            headers={"X-CSRF-Token": csrf},
        )
        assert retried_ana.status_code == 202
        dispatcher.drain_all()
        assert (
            client.get(f"/api/v1/organizations/{org_id}/processing-runs/{ana_run_id}").json()[
                "status"
            ]
            == "succeeded"
        )

        pal_id = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
            "latest_palette"
        ]["id"]
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
            json={"is_confirmed": True},
            headers={"X-CSRF-Token": csrf},
        )

        # 2. Enqueue separation, simulate crash, recover via state poll, and retry
        sep_run = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
            json={"matching_rule": "exact_rgb"},
            headers={"X-CSRF-Token": csrf},
        )
        sep_run_id = uuid.UUID(sep_run.json()["id"])
        dispatcher.queued.clear()
        with sf() as s:
            sr = s.scalar(select(ProcessingRun).where(ProcessingRun.id == sep_run_id))
            assert sr is not None
            sr.status = ProcessingStatus.RUNNING
            sr.started_at = past
            sr.updated_at = past
            s.commit()

        sep_state = client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
        ).json()
        assert sep_state["latest_run"]["status"] == "failed"
        assert sep_state["latest_run"]["error_code"] == "TASK_TIMEOUT"

        retry_sep = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations/runs/{sep_run_id}/retry",
            headers={"X-CSRF-Token": csrf},
        )
        assert retry_sep.status_code == 200
        dispatcher.drain_all()

        # Run preflight on produced separation revision cleanly
        sep_ready = client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
        ).json()["active_separation_set"]
        pf = client.post(
            (
                f"/api/v1/organizations/{org_id}/jobs/{job_id}"
                f"/revisions/{sep_ready['revision_id']}/preflight"
            ),
            json={},
            headers={"X-CSRF-Token": csrf},
        )
        assert pf.status_code == 201

        # 3. Enqueue export, simulate crash, poll marks Export failed+retryable, retry succeeds
        exp_req = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports",
            json={
                "revision_id": sep_ready["revision_id"],
                "export_format": ExportFormat.ZIP_BUNDLE.value,
                "preflight_report_id": pf.json()["id"],
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert exp_req.status_code == 202
        exp_id = uuid.UUID(exp_req.json()["id"])
        exp_run_id = uuid.UUID(exp_req.json()["processing_run_id"])
        dispatcher.queued.clear()

        with sf() as s:
            er = s.scalar(select(ProcessingRun).where(ProcessingRun.id == exp_run_id))
            ex = s.scalar(select(Export).where(Export.id == exp_id))
            assert er is not None and ex is not None
            er.status = ProcessingStatus.RUNNING
            er.started_at = past
            er.updated_at = past
            ex.status = ProcessingStatus.RUNNING
            ex.updated_at = past
            s.commit()

        exp_detail = client.get(f"/api/v1/organizations/{org_id}/exports/{exp_id}")
        assert exp_detail.status_code == 200
        assert exp_detail.json()["status"] == "failed"
        assert exp_detail.json()["error_code"] == "TASK_TIMEOUT"
        assert exp_detail.json()["retryable"] is True

        retried_exp = client.post(
            f"/api/v1/organizations/{org_id}/exports/{exp_id}/retry",
            headers={"X-CSRF-Token": csrf},
        )
        assert retried_exp.status_code == 202
        dispatcher.drain_all()
        final_exp = client.get(
            f"/api/v1/organizations/{org_id}/exports/{retried_exp.json()['id']}"
        ).json()
        assert final_exp["status"] == "succeeded"
        assert final_exp["download_available"] is True
    finally:
        engine.dispose()
        get_rate_limiter().reset()


def test_secret_redaction_for_signed_urls_tokens_and_tampered_download(
    qa_env: QaEnvTuple,
) -> None:
    """Verify URL token/sig query secrets scrub cleanly and expired links fail safely."""
    app, _, _, orgs, _, settings = qa_env

    sample = (
        "GET /api/v1/organizations/123/exports/456/download"
        "?token=eyJabc.def.ghi&sig=supersecret123&safe=1 HTTP/1.1"
    )
    scrubbed = redact_text(sample)
    assert "eyJabc.def.ghi" not in scrubbed
    assert "supersecret123" not in scrubbed
    assert "safe=1" in scrubbed

    ctx_token = request_id_ctx.set("req-qa-log-1")
    try:
        log_filter = RedactionFilter()
        rec = logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="%s",
            args=(sample,),
            exc_info=None,
        )
        rec.exc_text = "ValueError: signature=my-hmac-key failed at /private/path"
        assert log_filter.filter(rec) is True
        assert "eyJabc.def.ghi" not in rec.getMessage()
        assert "supersecret123" not in rec.getMessage()
        assert isinstance(rec.exc_text, str) and "my-hmac-key" not in rec.exc_text
    finally:
        request_id_ctx.reset(ctx_token)

    client = TestClient(app)
    expired_token, _ = create_signed_download_token(
        secret=settings.auth_secret.get_secret_value(),
        organization_id=str(orgs["a"].id),
        export_id=str(uuid.uuid4()),
        asset_id=str(uuid.uuid4()),
        user_id=str(uuid.uuid4()),
        ttl_seconds=-10,
    )
    dl_fail = client.get(
        f"/api/v1/organizations/{orgs['a'].id}/exports/{uuid.uuid4()}/download"
        f"?token={expired_token}"
    )
    assert dl_fail.status_code == 404
    assert settings.auth_secret.get_secret_value() not in dl_fail.text


def test_startup_reconcile_marks_interrupted_runs_and_exports_failed(tmp_path: Path) -> None:
    """Server-boot recovery transitions orphaned queued/running jobs into failed cleanly."""
    dispatcher = _QueuedOnlyDispatcher()
    app, sf, password, orgs, _, _, engine = _build_env(
        tmp_path,
        dispatcher=dispatcher,
    )
    try:
        org_id = str(orgs["a"].id)
        client, csrf = _login(app, "prepress@alpha.test", password)
        proj = client.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={"name": "Startup Recovery"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job = client.post(
            f"/api/v1/organizations/{org_id}/projects/{proj['id']}/jobs",
            json={"name": "Crashed Run"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        job_id = job["id"]

        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("spot.png", _make_spot_png_bytes(24, 16), "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        ana_req = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": csrf},
        )
        assert ana_req.status_code == 202
        ana_run_id = uuid.UUID(ana_req.json()["id"])

        with sf() as s:
            run = s.scalar(select(ProcessingRun).where(ProcessingRun.id == ana_run_id))
            assert run is not None
            run.status = ProcessingStatus.RUNNING
            run.progress_stage = "analyzing_colours"
            s.commit()

        with sf() as s:
            recovered = reconcile_interrupted_tasks_on_startup(s)
            assert recovered == 1

        polled = client.get(f"/api/v1/organizations/{org_id}/processing-runs/{ana_run_id}")
        assert polled.status_code == 200
        body = polled.json()
        assert body["status"] == "failed"
        assert body["progress_stage"] == "failed"
        assert body["error_code"] == "PROCESS_INTERRUPTED"
        assert "interrupted by a server restart" in body["error_message"]
        assert body["completed_at"] is not None

        retried = client.post(
            f"/api/v1/organizations/{org_id}/processing-runs/{ana_run_id}/retry",
            headers={"X-CSRF-Token": csrf},
        )
        assert retried.status_code == 202
    finally:
        engine.dispose()
        get_rate_limiter().reset()
