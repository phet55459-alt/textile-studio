"""Integration tests for Phase 10/11 preflight gate, async export, retry, and signed download."""

import csv
import io
import json
import uuid
import zipfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    AuditAction,
    AuthProvider,
    MembershipStatus,
    OrgRole,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import create_signed_download_token, hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import ArtworkAsset, AuditEvent, Base, Organization, OrganizationMembership, User
from app.services.storage.backend import LocalStorageBackend, PrivateStorageBackend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher


def _make_tricolor_png_bytes() -> bytes:
    """40x20 RGBA PNG: Navy (#18366F), Gold (#B89A58), Teal (#2A7B6F)."""
    img = Image.new("RGBA", (40, 20))
    for y in range(20):
        for x in range(40):
            if y < 10:
                img.putpixel((x, y), (24, 54, 111, 255))
            elif y < 16:
                img.putpixel((x, y), (184, 154, 88, 255))
            else:
                img.putpixel((x, y), (42, 123, 111, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(300, 300))
    return buf.getvalue()


class _QueuedDispatcher(TaskDispatcher):
    """Test dispatcher that captures queued jobs without executing immediately."""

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
        session_factory = sessionmaker(bind=db_bind, autoflush=False, expire_on_commit=False)
        self.queued.append(
            (
                runner,
                {
                    "run_id": run_id,
                    "session_factory": session_factory,
                    "settings": settings,
                    "storage": storage,
                },
            )
        )

    def drain_one(self) -> None:
        if self.queued:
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


@pytest.fixture()
def export_env(
    tmp_path: Path,
) -> Generator[
    tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
    None,
    None,
]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase11_test.db"
    storage_dir = tmp_path / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)

    password = "Phase11Password!"
    pw_hash = hash_password(password)
    with sf() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Printworks Alpha", slug="printworks-alpha")
        org_b = Organization(name="Printworks Beta", slug="printworks-beta")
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

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=200,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
    )
    app = create_app(settings)
    storage = LocalStorageBackend(storage_dir)

    def _override_db() -> Generator[Session, None, None]:
        with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    yield app, sf, password, {"a": org_a, "b": org_b}, settings, storage

    engine.dispose()
    get_rate_limiter().reset()


def _setup_separated_job(
    client: TestClient, csrf: str, org_id: str, job_name: str = "Floral Print"
) -> tuple[str, str, str]:
    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Export Project"},
        headers={"X-CSRF-Token": csrf},
    )
    assert proj.status_code == 201
    proj_id = proj.json()["id"]

    job = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
        json={"name": job_name},
        headers={"X-CSRF-Token": csrf},
    )
    assert job.status_code == 201
    job_id = job.json()["id"]

    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("tricolor.png", _make_tricolor_png_bytes(), "image/png")},
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201

    ana = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact"},
        headers={"X-CSRF-Token": csrf},
    )
    assert ana.status_code == 202
    pal_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    palette_id = pal_state["latest_palette"]["id"]

    conf = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}",
        json={"is_confirmed": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert conf.status_code == 200

    sep = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"matching_rule": "exact_rgb"},
        headers={"X-CSRF-Token": csrf},
    )
    assert sep.status_code == 202
    sep_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    sep_set = sep_state["active_separation_set"]
    return job_id, sep_set["id"], sep_set["revision_id"]


def test_phase11_preflight_dirty_draft_gate_export_zip_and_signed_download(
    export_env: tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    app, sf, password, orgs, settings, _storage = export_env
    org_a_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)

    prepress, p_csrf = _login(app, "prepress@alpha.test", password)
    viewer, v_csrf = _login(app, "viewer@alpha.test", password)
    beta, _b_csrf = _login(app, "owner@beta.test", password)

    job_id, sep_set_id, rev_id = _setup_separated_job(prepress, p_csrf, org_a_id)

    # 1. Cannot export before preflight is run
    no_pf = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={"revision_id": rev_id, "export_format": "zip_bundle"},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert no_pf.status_code == 409
    assert no_pf.json()["error"]["code"] == "PREFLIGHT_REQUIRED"

    # 2. TIFF screens rejected cleanly when disabled by server configuration
    tiff_off = Settings(**{**settings.model_dump(), "enable_tiff_export": False})
    app.dependency_overrides[get_settings] = lambda: tiff_off
    tiff_bad = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={"revision_id": rev_id, "export_format": "tiff_plates"},
        headers={"X-CSRF-Token": p_csrf},
    )
    app.dependency_overrides[get_settings] = lambda: settings
    assert tiff_bad.status_code == 400
    assert tiff_bad.json()["error"]["code"] == "UNSUPPORTED_EXPORT_FORMAT"

    # 3. Apply plate edit -> working draft has unsaved edits -> blocks export cleanly
    sep_detail = prepress.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set_id}"
    ).json()
    first_plate_id = sep_detail["plates"][0]["id"]

    edit_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set_id}/edits",
        json={
            "plate_id": first_plate_id,
            "operation_type": "brush",
            "parameters": {"size": 3, "points": [[2, 2], [4, 2]]},
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert edit_resp.status_code == 200
    draft_set_id = edit_resp.json()["separation_set"]["id"]
    draft_rev_id = edit_resp.json()["separation_set"]["revision_id"]

    dirty_exp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={"revision_id": draft_rev_id, "export_format": "zip_bundle"},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert dirty_exp.status_code == 409
    assert dirty_exp.json()["error"]["code"] == "UNSAVED_WORKING_DRAFT"

    # Save edits into immutable revision before preflight + export
    saved_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{draft_set_id}/save-revision",
        json={"notes": "Clean production revision"},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert saved_resp.status_code == 200

    # Viewer cannot run preflight or create export
    assert (
        viewer.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{draft_rev_id}/preflight",
            headers={"X-CSRF-Token": v_csrf},
        ).status_code
        == 403
    )
    assert (
        viewer.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
            json={"revision_id": draft_rev_id, "export_format": "zip_bundle"},
            headers={"X-CSRF-Token": v_csrf},
        ).status_code
        == 403
    )

    # 4. Run preflight on saved revision
    pf_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{draft_rev_id}/preflight",
        headers={"X-CSRF-Token": p_csrf},
    )
    assert pf_resp.status_code == 201
    pf = pf_resp.json()
    assert pf["overall_status"] == "pass"
    assert pf["has_blocking_errors"] is False

    # 5. Create export on saved preflight-verified revision
    exp_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": draft_rev_id,
            "export_format": "zip_bundle",
            "preflight_report_id": pf["id"],
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert exp_resp.status_code == 202
    exp_id = exp_resp.json()["id"]

    # Poll export state -> succeeded
    detail_resp = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}")
    assert detail_resp.status_code == 200
    exp_detail = detail_resp.json()
    assert exp_detail["status"] == "succeeded"
    assert exp_detail["revision_id"] == draft_rev_id
    assert exp_detail["preflight_report_id"] == pf["id"]
    assert exp_detail["download_available"] is True
    assert "storage_key" not in exp_detail

    # 6. Cross-tenant and unauthenticated download checks
    anon = TestClient(app)
    dl_url_a = f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download"
    dl_url_b = f"/api/v1/organizations/{org_b_id}/exports/{exp_id}/download"
    assert anon.get(dl_url_a).status_code == 401
    assert beta.get(dl_url_a).status_code == 403
    assert beta.get(dl_url_b).status_code == 404

    # 7. Authorized signed download link & expiry/tampering checks
    link_resp = viewer.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": v_csrf},
    )
    assert link_resp.status_code == 200
    link_data = link_resp.json()

    signed_dl = anon.get(link_data["download_url"])
    assert signed_dl.status_code == 200
    assert signed_dl.headers["x-content-type-options"] == "nosniff"
    assert "attachment;" in signed_dl.headers["content-disposition"]

    with zipfile.ZipFile(io.BytesIO(signed_dl.content), "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "manifest.csv" in names
        assert "composite_preview.png" in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["revision_id"] == draft_rev_id
        assert len(manifest["plates"]) == 3
        for p in manifest["plates"]:
            for fname in p["files"]:
                with Image.open(io.BytesIO(zf.read(fname))) as pimg:
                    assert pimg.size == (40, 20)
        csv_rows = list(csv.DictReader(io.StringIO(zf.read("manifest.csv").decode("utf-8"))))
        assert len(csv_rows) == 3

    # Expired token fails
    expired_tok, _ = create_signed_download_token(
        secret=settings.auth_secret.get_secret_value(),
        organization_id=org_a_id,
        export_id=exp_id,
        asset_id=exp_detail["package_asset_id"],
        user_id=link_data["download_url"],
        ttl_seconds=-10,
    )
    exp_dl = anon.get(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download?token={expired_tok}"
    )
    assert exp_dl.status_code == 401
    assert exp_dl.json()["error"]["code"] == "DOWNLOAD_TOKEN_INVALID_OR_EXPIRED"

    # Audit events recorded for exact export ID
    exp_uuid = uuid.UUID(exp_id)
    with sf() as s:
        exp_actions = [
            e.action for e in s.query(AuditEvent).filter(AuditEvent.entity_id == exp_uuid).all()
        ]
        assert AuditAction.EXPORT_CREATED in exp_actions
        assert AuditAction.EXPORT_DOWNLOADED in exp_actions


def test_phase11_export_queued_state_failure_and_non_destructive_retry(
    export_env: tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    app, sf, password, orgs, _settings, storage = export_env
    org_a_id = str(orgs["a"].id)
    prepress, p_csrf = _login(app, "prepress@alpha.test", password)
    job_id, sep_set_id, rev_id = _setup_separated_job(prepress, p_csrf, org_a_id, "Retry Print")

    pf_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
        headers={"X-CSRF-Token": p_csrf},
    )
    assert pf_resp.status_code == 201
    pf_id = pf_resp.json()["id"]

    dispatcher = _QueuedDispatcher()
    app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    try:
        # Remove one plate file on disk before queued worker executes so build fails cleanly
        sep_detail = prepress.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set_id}"
        ).json()
        mask_asset_id = sep_detail["plates"][0]["mask_asset_id"]
        with sf() as s:
            asset = s.get(ArtworkAsset, uuid.UUID(mask_asset_id))
            assert asset is not None
            lost_key = asset.storage_key
            backup_bytes = storage.read_bytes(lost_key)
        storage.delete_object(lost_key)

        queued_resp = prepress.post(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
            json={
                "revision_id": rev_id,
                "export_format": "zip_bundle",
                "preflight_report_id": pf_id,
            },
            headers={"X-CSRF-Token": p_csrf},
        )
        assert queued_resp.status_code == 202
        failed_exp_id = queued_resp.json()["id"]
        assert queued_resp.json()["status"] == "queued"

        # Downloading queued export rejected
        assert (
            prepress.get(
                f"/api/v1/organizations/{org_a_id}/exports/{failed_exp_id}/download"
            ).status_code
            == 409
        )

        # Drain worker -> fails cleanly because storage file is missing
        dispatcher.drain_one()
        failed_state = prepress.get(
            f"/api/v1/organizations/{org_a_id}/exports/{failed_exp_id}"
        ).json()
        assert failed_state["status"] == "failed"
        assert failed_state["retryable"] is True
        assert failed_state["download_available"] is False

        # Restore storage file and retry failed export
        storage.put_bytes(lost_key, backup_bytes)
        retry_resp = prepress.post(
            f"/api/v1/organizations/{org_a_id}/exports/{failed_exp_id}/retry",
            headers={"X-CSRF-Token": p_csrf},
        )
        assert retry_resp.status_code == 202
        retry_exp_id = retry_resp.json()["id"]
        assert retry_exp_id != failed_exp_id
        dispatcher.drain_one()

        retry_state = prepress.get(
            f"/api/v1/organizations/{org_a_id}/exports/{retry_exp_id}"
        ).json()
        assert retry_state["status"] == "succeeded"
        assert retry_state["retry_count"] == 1
        assert retry_state["download_available"] is True

        # Prior failed record remains preserved in history
        job_exports = prepress.get(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports"
        ).json()["exports"]
        statuses = {e["id"]: e["status"] for e in job_exports}
        assert statuses[failed_exp_id] == "failed"
        assert statuses[retry_exp_id] == "succeeded"
    finally:
        app.dependency_overrides.pop(get_task_dispatcher, None)


def test_identical_exports_share_one_run_and_a_lost_run_never_blocks(
    export_env: tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    """A double click renders once; an export whose worker vanished is failed, not reused."""
    from datetime import timedelta

    from app.db.base import utcnow
    from app.models.processing import ProcessingRun
    from app.models.quality import Export

    app, sf, password, orgs, settings, _storage = export_env
    org_a_id = str(orgs["a"].id)
    prepress, p_csrf = _login(app, "prepress@alpha.test", password)
    job_id, _sep_set_id, rev_id = _setup_separated_job(prepress, p_csrf, org_a_id, "Twice")
    pf_id = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
        headers={"X-CSRF-Token": p_csrf},
    ).json()["id"]
    url = f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports"
    body = {"revision_id": rev_id, "export_format": "zip_bundle", "preflight_report_id": pf_id}

    dispatcher = _QueuedDispatcher()
    app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    try:
        first = prepress.post(url, json=body, headers={"X-CSRF-Token": p_csrf})
        again = prepress.post(url, json=body, headers={"X-CSRF-Token": p_csrf})
        assert first.status_code == 202 and again.status_code == 202
        assert again.json()["id"] == first.json()["id"]
        assert len(dispatcher.queued) == 1
        # Different settings are a different file: rendered on their own.
        trapped = prepress.post(
            url, json={**body, "trap_px": 1}, headers={"X-CSRF-Token": p_csrf}
        )
        assert trapped.json()["id"] != first.json()["id"]
        assert len(dispatcher.queued) == 2

        # The first export's worker is lost (no heartbeat for longer than the limit).
        stale = utcnow() - timedelta(seconds=settings.export_stale_after_seconds + 5)
        with sf() as s:
            exp = s.get(Export, uuid.UUID(first.json()["id"]))
            assert exp is not None and exp.processing_run_id is not None
            run = s.get(ProcessingRun, exp.processing_run_id)
            assert run is not None
            run.updated_at = stale
            s.commit()
        dispatcher.queued.pop(0)  # it never runs
        fresh = prepress.post(url, json=body, headers={"X-CSRF-Token": p_csrf})
        assert fresh.status_code == 202
        assert fresh.json()["id"] != first.json()["id"]
        lost = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{first.json()['id']}")
        assert lost.json()["status"] == "failed" and lost.json()["retryable"] is True

        while dispatcher.queued:
            dispatcher.drain_one()
        done = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{fresh.json()['id']}")
        assert done.json()["status"] == "succeeded"
        assert done.json()["progress_percent"] == 100

        # The export state carries what the UI needs to size every resolution up front.
        state = prepress.get(url).json()
        inputs = state["resolution_inputs"]
        assert inputs["revision_id"] == rev_id
        assert inputs["canvas_width"] > 0 and inputs["canvas_height"] > 0
        assert inputs["assumed_source_dpi"] == 72.0
        assert inputs["max_output_megapixels"] == settings.export_max_output_megapixels
    finally:
        app.dependency_overrides.pop(get_task_dispatcher, None)


def test_phase11_preflight_warning_acknowledgement_and_stale_report_gate(
    export_env: tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    app, _sf, password, orgs, _settings, _storage = export_env
    org_a_id = str(orgs["a"].id)
    prepress, p_csrf = _login(app, "prepress@alpha.test", password)
    job_id, sep_set_id, _rev_id = _setup_separated_job(prepress, p_csrf, org_a_id, "Warn Gate")

    # Erase the Gold plate's pixels completely -> empty plate warning on save
    sep_detail = prepress.get(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set_id}"
    ).json()
    gold_plate = next(p for p in sep_detail["plates"] if "Gold" in p["name"])
    erase_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{sep_set_id}/edits",
        json={
            "plate_id": gold_plate["id"],
            "operation_type": "erase",
            "parameters": {"size": 12, "points": [[0, 12], [39, 12]]},
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert erase_resp.status_code == 200, erase_resp.text
    draft_set_id = erase_resp.json()["separation_set"]["id"]
    draft_rev_id = erase_resp.json()["separation_set"]["revision_id"]
    draft_gold_plate = next(
        p for p in erase_resp.json()["separation_set"]["plates"] if "Gold" in p["name"]
    )
    # Sweep top & bottom rows of Gold band (y=10..15) to guarantee 0 pixels remain
    sweep = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{draft_set_id}/edits",
        json={
            "plate_id": draft_gold_plate["id"],
            "operation_type": "erase",
            "parameters": {"size": 12, "points": [[0, 15], [39, 15], [39, 10], [0, 10]]},
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert sweep.status_code == 200, sweep.text
    save_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/separation-sets/{draft_set_id}/save-revision",
        json={"notes": "Saved with empty Gold plate"},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert save_resp.status_code == 200

    pf_resp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{draft_rev_id}/preflight",
        headers={"X-CSRF-Token": p_csrf},
    )
    assert pf_resp.status_code == 201
    pf = pf_resp.json()
    assert pf["overall_status"] == "warning"
    assert pf["has_blocking_errors"] is False
    assert pf["warning_count"] >= 1

    # Export blocked without warning acknowledgement
    unack = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": draft_rev_id,
            "export_format": "zip_bundle",
            "warning_acknowledged": False,
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert unack.status_code == 409
    assert unack.json()["error"]["code"] == "PREFLIGHT_WARNINGS_UNACKNOWLEDGED"

    # Succeeds once warnings are explicitly acknowledged
    ack = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": draft_rev_id,
            "export_format": "zip_bundle",
            "warning_acknowledged": True,
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert ack.status_code == 202
    detail = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{ack.json()['id']}").json()
    assert detail["status"] == "succeeded"
    assert detail["warning_acknowledged"] is True

    # Standalone format option (JSON manifest only) verified cleanly on same revision
    json_only = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": draft_rev_id,
            "export_format": "json_manifest",
            "include_png_plates": False,
            "include_composite": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
            "warning_acknowledged": True,
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert json_only.status_code == 202
    json_detail = prepress.get(
        f"/api/v1/organizations/{org_a_id}/exports/{json_only.json()['id']}"
    ).json()
    assert json_detail["status"] == "succeeded"
    assert json_detail["mime_type"] == "application/json"

    # Mutating saved plate invalidates earlier preflight report -> PREFLIGHT_STALE
    patch_url = (
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}"
        f"/separation-sets/{draft_set_id}/plates/{draft_gold_plate['id']}"
    )
    patch_plate = prepress.patch(
        patch_url,
        json={"name": "Muted Gold"},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert patch_plate.status_code == 200
    stale_exp = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": draft_rev_id,
            "export_format": "zip_bundle",
            "warning_acknowledged": True,
        },
        headers={"X-CSRF-Token": p_csrf},
    )
    assert stale_exp.status_code == 409
    assert stale_exp.json()["error"]["code"] == "PREFLIGHT_STALE"


def test_phase11_layered_psd_export_download_toggle_and_isolation(
    export_env: tuple[
        FastAPI,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    from engines.separation import (
        PSD_MIME_TYPE,
        decode_layered_psd_pixels,
        decode_multichannel_psd_channels,
        inspect_psd_bytes,
    )

    app, _sf, password, orgs, base_settings, _storage = export_env
    org_a_id = str(orgs["a"].id)
    prepress, csrf = _login(app, "prepress@alpha.test", password)
    viewer, _v_csrf = _login(app, "viewer@alpha.test", password)
    other, _o_csrf = _login(app, "owner@beta.test", password)

    job_id, _set_id, rev_id = _setup_separated_job(prepress, csrf, org_a_id, "Flora Dress")

    state_before = prepress.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports").json()
    caps = {c["format_key"]: c for c in state_before["capabilities"]}
    assert caps["psd_layered"]["enabled"] is True
    assert caps["psd_multichannel"]["enabled"] is True

    # Preflight required cleanly before export
    pf = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
        headers={"X-CSRF-Token": csrf},
    )
    assert pf.status_code == 201

    psd_req = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_layered",
            "include_png_plates": False,
            "include_composite": False,
            "include_psd_layered": True,
            "psd_include_background": True,
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert psd_req.status_code == 202
    exp_id = psd_req.json()["id"]

    detail = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}").json()
    assert detail["status"] == "succeeded"
    assert detail["export_format"] == "psd_layered"
    assert detail["primary_filename"] == "flora_dress_rev4_layered.psd"
    assert detail["mime_type"] == PSD_MIME_TYPE
    assert detail["download_available"] is True

    link = prepress.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": csrf},
    )
    assert link.status_code == 200
    dl = prepress.get(link.json()["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith(PSD_MIME_TYPE)
    assert 'filename="flora_dress_rev4_layered.psd"' in dl.headers["content-disposition"]

    summary, layers, _comp = decode_layered_psd_pixels(dl.content)
    assert (summary.width, summary.height) == (40, 20)
    assert summary.dpi_x == 300.0
    # Print-ready by default: locked paper layer + 3 ink layers, and one spot channel per ink.
    assert summary.layer_count == 4
    assert summary.layer_names[0] == "Paper (white)"
    info = inspect_psd_bytes(dl.content)
    assert info.color_mode == 3
    assert info.spot_channel_count == 3
    assert set(info.spot_channel_names) == set(summary.layer_names[1:])
    assert set(info.spot_channel_kinds) == {2}
    assert set(info.spot_channel_solidities) == {100}
    # Spot channels are hard screens; the smooth-edged layers at 50 % are exactly them.
    _s, spot_planes = decode_multichannel_psd_channels(dl.content)
    spots = dict(spot_planes)
    for name in summary.layer_names[1:]:
        alpha = layers[name][:, :, 3]
        assert bool(np.all((spots[name] == 0) | (spots[name] == 255)))
        assert np.array_equal(alpha >= 128, spots[name] == 0)

    # The legacy preview PSD (no spot channels) remains available on request.
    legacy_req = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_layered",
            "include_png_plates": False,
            "include_composite": False,
            "include_psd_layered": True,
            "psd_include_background": True,
            "psd_spot_channels": False,
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert legacy_req.status_code == 202
    legacy_id = legacy_req.json()["id"]
    legacy_link = prepress.post(
        f"/api/v1/organizations/{org_a_id}/exports/{legacy_id}/download-link",
        headers={"X-CSRF-Token": csrf},
    )
    legacy = prepress.get(legacy_link.json()["download_url"]).content
    legacy_summary, _l, _c = decode_layered_psd_pixels(legacy)
    assert legacy_summary.layer_names[0] == "Reference Background (White)"
    assert inspect_psd_bytes(legacy).spot_channel_count == 0

    # Viewer cannot create PSD exports; cross-tenant user cannot download PSDs
    viewer_forbidden = viewer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={"revision_id": rev_id, "export_format": "psd_layered", "include_zip_bundle": False},
        headers={"X-CSRF-Token": _v_csrf},
    )
    assert viewer_forbidden.status_code == 403

    foreign_dl = other.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download")
    assert foreign_dl.status_code == 403

    # Disabling ENABLE_PSD_EXPORT blocks new psd_layered requests cleanly
    disabled_settings = Settings(**{**base_settings.model_dump(), "enable_psd_export": False})
    app.dependency_overrides[get_settings] = lambda: disabled_settings
    blocked_psd = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_layered",
            "include_psd_layered": True,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert blocked_psd.status_code == 400
    assert blocked_psd.json()["error"]["code"] == "UNSUPPORTED_EXPORT_FORMAT"


def test_multichannel_spot_psd_export_download_and_gate_api(
    export_env: tuple[
        TestClient,
        sessionmaker[Session],
        str,
        dict[str, Organization],
        Settings,
        LocalStorageBackend,
    ],
) -> None:
    from engines.separation import PSD_MIME_TYPE, decode_multichannel_psd_channels

    app, _sf, password, orgs, base_settings, _storage = export_env
    org_a_id = str(orgs["a"].id)
    prepress, csrf = _login(app, "prepress@alpha.test", password)
    viewer, _v_csrf = _login(app, "viewer@alpha.test", password)
    other, _o_csrf = _login(app, "owner@beta.test", password)

    job_id, _set_id, rev_id = _setup_separated_job(prepress, csrf, org_a_id, "Lotus Velvet")

    pf = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
        headers={"X-CSRF-Token": csrf},
    )
    assert pf.status_code == 201

    mc_req = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_multichannel",
            "include_png_plates": False,
            "include_composite": False,
            "include_psd_layered": False,
            "include_psd_multichannel": True,
            "psd_spot_solidity": 78,
            "psd_spot_channel_mode": "multichannel",
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert mc_req.status_code == 202
    exp_id = mc_req.json()["id"]

    detail = prepress.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}").json()
    assert detail["status"] == "succeeded"
    assert detail["export_format"] == "psd_multichannel"
    assert detail["primary_filename"] == "lotus_velvet_rev4_multichannel_spot.psd"
    assert detail["mime_type"] == PSD_MIME_TYPE
    assert detail["manifest_summary"]["psd_spot_workflow"] == {
        "workflow_mode": "multichannel_spot_channels",
        "ink_polarity": "0_is_100pct_ink",
        "spot_solidity": 78,
    }

    link = prepress.post(
        f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": csrf},
    )
    assert link.status_code == 200
    dl = prepress.get(link.json()["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith(PSD_MIME_TYPE)

    summary, spot_channels = decode_multichannel_psd_channels(dl.content)
    assert summary.color_mode == 7
    assert summary.channels == 3
    assert summary.spot_channel_count == 3
    assert summary.spot_channel_kinds == (2, 2, 2)
    assert summary.spot_channel_solidities == (78, 78, 78)
    assert len(spot_channels) == 3

    rgb_spot_req = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_multichannel",
            "include_png_plates": False,
            "include_composite": False,
            "include_psd_multichannel": True,
            "psd_spot_channel_mode": "rgb_plus_spot",
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert rgb_spot_req.status_code == 202
    rgb_dl = prepress.get(
        prepress.post(
            f"/api/v1/organizations/{org_a_id}/exports/{rgb_spot_req.json()['id']}/download-link",
            headers={"X-CSRF-Token": csrf},
        ).json()["download_url"]
    )
    rgb_summary, _ = decode_multichannel_psd_channels(rgb_dl.content)
    assert rgb_summary.color_mode == 3
    assert rgb_summary.channels == 6
    assert rgb_summary.spot_channel_count == 3

    viewer_forbidden = viewer.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_multichannel",
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": _v_csrf},
    )
    assert viewer_forbidden.status_code == 403

    foreign_dl = other.get(f"/api/v1/organizations/{org_a_id}/exports/{exp_id}/download")
    assert foreign_dl.status_code == 403

    disabled_mc = Settings(
        **{**base_settings.model_dump(), "enable_psd_multichannel_export": False}
    )
    app.dependency_overrides[get_settings] = lambda: disabled_mc
    blocked_mc = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_multichannel",
            "include_psd_multichannel": True,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert blocked_mc.status_code == 400
    assert blocked_mc.json()["error"]["code"] == "UNSUPPORTED_EXPORT_FORMAT"

    # Layered RGB PSD remains strictly independent and enabled even when multichannel flag is off
    layered_still_ok = prepress.post(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev_id,
            "export_format": "psd_layered",
            "include_png_plates": False,
            "include_composite": False,
            "include_psd_layered": True,
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert layered_still_ok.status_code == 202
