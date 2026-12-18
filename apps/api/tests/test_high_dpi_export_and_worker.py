"""Tests for high-DPI streaming exports, 30k/memory guards, size-preview API, and DB worker."""

from __future__ import annotations

import io
import uuid
from collections.abc import Generator
from pathlib import Path

import numpy as np
from engines.separation.exporter import estimate_export_requirements
from engines.separation.psd_exporter import (
    PSD_ALPHA_KIND_SPOT,
    PSD_COLOR_MODE_MULTICHANNEL,
    PsdLayerSpec,
    build_multichannel_spot_psd_to_file,
    build_print_ready_psd_to_file,
    inspect_psd_bytes,
)
from engines.separation.resolution import (
    plan_output_resolution,
    upscale_label_map,
    upscale_label_map_to_memmap,
)
from engines.separation.rotary import encode_1bit_tiff_to_file
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.enums import (
    AuthProvider,
    ExportFormat,
    MembershipStatus,
    OrgRole,
    ProcessingStatus,
    ProcessingTaskType,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import Base, Organization, OrganizationMembership, ProcessingRun, User
from app.services.storage.backend import LocalStorageBackend
from app.worker import run_worker_once


def _make_mask_png(mask: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(mask.astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def test_upscale_label_map_to_memmap_matches_in_memory(tmp_path: Path) -> None:
    rng = np.random.default_rng(42)
    labels = np.zeros((48, 64), dtype=np.int16)
    labels[8:40, 12:34] = 1
    labels[16:36, 24:56] = 2
    guide = rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)
    inks = [(20, 20, 20), (200, 40, 40), (40, 140, 220)]

    in_mem = upscale_label_map(labels, 128, 96, guide_rgb=guide, ink_rgbs=inks)
    mm, path = upscale_label_map_to_memmap(
        labels, 128, 96, guide_rgb=guide, ink_rgbs=inks, tmp_dir=tmp_path
    )
    try:
        assert np.array_equal(in_mem, np.asarray(mm))
        assert path.exists()
    finally:
        del mm
        path.unlink(missing_ok=True)
    assert not path.exists()


def test_encode_1bit_tiff_to_file_preserves_dpi_and_mode(tmp_path: Path) -> None:
    mask = np.zeros((160, 200), dtype=np.uint8)
    mask[20:140, 40:160] = 255
    for dpi in (300.0, 600.0, 1200.0):
        out_path = tmp_path / f"screen_{int(dpi)}.tif"
        encode_1bit_tiff_to_file(
            mask, out_path, dpi_x=dpi, dpi_y=dpi, compression="group4", polarity="ink_black"
        )
        with Image.open(out_path) as img:
            assert img.mode == "1"
            assert img.size == (200, 160)
            xdpi, ydpi = img.info["dpi"]
            assert abs(float(xdpi) - dpi) < 1.5
            assert abs(float(ydpi) - dpi) < 1.5
            assert img.info.get("compression") == "group4"


def test_psd_to_file_roundtrip_print_and_multichannel(tmp_path: Path) -> None:
    h, w = 64, 80
    m0 = np.zeros((h, w), dtype=np.uint8)
    m0[:32, :] = 255
    m1 = np.zeros((h, w), dtype=np.uint8)
    m1[32:, :] = 255
    plates = [
        PsdLayerSpec("Crimson", 200, 20, 40, True, 0, _make_mask_png(m0), "#C81428"),
        PsdLayerSpec("Navy", 20, 50, 140, True, 1, _make_mask_png(m1), "#14328C"),
    ]

    print_path = tmp_path / "print.psd"
    build_print_ready_psd_to_file(
        output_path=print_path, canvas_width=w, canvas_height=h, plates=plates, dpi_x=300, dpi_y=300
    )
    print_summary = inspect_psd_bytes(print_path.read_bytes())
    assert (print_summary.width, print_summary.height) == (w, h)
    assert print_summary.spot_channel_count == 2
    assert print_summary.spot_channel_kinds == (PSD_ALPHA_KIND_SPOT, PSD_ALPHA_KIND_SPOT)
    assert print_summary.dpi_x == 300.0

    mc_path = tmp_path / "mc.psd"
    build_multichannel_spot_psd_to_file(
        output_path=mc_path, canvas_width=w, canvas_height=h, plates=plates, dpi_x=600, dpi_y=600
    )
    mc_summary = inspect_psd_bytes(mc_path.read_bytes())
    assert mc_summary.color_mode == PSD_COLOR_MODE_MULTICHANNEL
    assert mc_summary.channels == 2
    assert mc_summary.spot_channel_count == 2
    assert mc_summary.dpi_x == 600.0


def test_estimate_export_requirements_guards_30k_and_memory() -> None:
    # 2500x1794 @ 72 dpi -> 1200 dpi = 41,667 x 29,900 px (> 30,000 px PSD limit).
    plan_1200 = plan_output_resolution(
        2500, 1794, target_dpi=1200.0, embedded_dpi_x=72.0, embedded_dpi_y=72.0,
        max_output_megapixels=5000.0,
    )
    est_psd_1200 = estimate_export_requirements(
        plan_1200, plate_count=11, export_format="psd_layered",
        worker_memory_mb=8192, max_output_megapixels=2000.0,
    )
    assert est_psd_1200.allowed is False
    assert est_psd_1200.error_code == "PSD_DIMENSIONS_EXCEED_LIMIT"
    assert est_psd_1200.fits_psd_v1 is False

    # Same 2500x1794 with real print size (source_dpi_override=300) fits cleanly at 1200 dpi.
    plan_1200_real = plan_output_resolution(
        2500, 1794, target_dpi=1200.0, embedded_dpi_x=72.0, embedded_dpi_y=72.0,
        source_dpi_override=300.0, max_output_megapixels=200.0,
    )
    est_real = estimate_export_requirements(
        plan_1200_real, plate_count=11, export_format="psd_layered",
        worker_memory_mb=4096, max_output_megapixels=200.0,
    )
    assert est_real.allowed is True
    assert est_real.fits_psd_v1 is True

    # Low RAM worker budget blocks giant PSD cleanly before enqueueing.
    plan_300 = plan_output_resolution(
        2500, 1794, target_dpi=300.0, embedded_dpi_x=72.0, embedded_dpi_y=72.0,
        max_output_megapixels=200.0,
    )
    est_low_ram = estimate_export_requirements(
        plan_300, plate_count=11, export_format="psd_layered",
        worker_memory_mb=512, max_output_megapixels=200.0,
    )
    assert est_low_ram.allowed is False
    assert est_low_ram.error_code == "EXPORT_MEMORY_BUDGET_EXCEEDED"


def test_export_size_preview_guard_and_worker_mode_execution(tmp_path: Path) -> None:
    get_rate_limiter().reset()
    db_path = tmp_path / "worker_test.db"
    storage_dir = tmp_path / "storage"
    engine = build_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)
    storage = LocalStorageBackend(storage_dir)
    password = "StrongPassword!123"

    try:
        with sf() as db:
            roles = seed_role_catalog(db)
            org = Organization(name="Worker Org", slug="worker-org")
            db.add(org)
            db.flush()
            user = User(
                email="worker@example.com",
                full_name="Worker Tester",
                password_hash=hash_password(password),
                auth_provider=AuthProvider.LOCAL,
                is_active=True,
            )
            db.add(user)
            db.flush()
            db.add(
                OrganizationMembership(
                    organization_id=org.id,
                    user_id=user.id,
                    role_id=roles[OrgRole.OWNER_ADMIN].id,
                    status=MembershipStatus.ACTIVE,
                )
            )
            org_id = str(org.id)
            db.commit()

        settings = Settings(
            app_env="test",
            auth_provider="local",
            auth_secret="test-secret-key-for-worker-suite-only-123456",
            database_url=f"sqlite:///{db_path.as_posix()}",
            cookie_secure=False,
            storage_backend="local",
            local_storage_path=storage_dir,
            task_execution_mode="worker",
            export_worker_memory_mb=2048,
            export_max_output_megapixels=200.0,
        )
        app = create_app(settings)

        def _override_db() -> Generator[Session, None, None]:
            with sf() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_settings] = lambda: settings

        # Enter TestClient in worker mode after verifying an existing RUNNING row stays RUNNING.
        with TestClient(app) as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"email": "worker@example.com", "password": password},
            )
            assert login.status_code == 200, login.text
            csrf = client.cookies.get("ts_csrf", "")
            headers = {"X-CSRF-Token": csrf}

            proj = client.post(
                f"/api/v1/organizations/{org_id}/projects",
                json={"name": "DPI Suite"},
                headers=headers,
            )
            assert proj.status_code == 201, proj.text
            proj_id = proj.json()["id"]

            job = client.post(
                f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
                json={"name": "Two Colour"},
                headers=headers,
            )
            assert job.status_code == 201, job.text
            job_id = job.json()["id"]

            # Seed an in-flight RUNNING row and verify a fresh worker-mode app startup preserves it.
            with sf() as db:
                stale_run = ProcessingRun(
                    organization_id=uuid.UUID(org_id),
                    job_id=uuid.UUID(job_id),
                    task_type=ProcessingTaskType.ANALYZE_PALETTE,
                    status=ProcessingStatus.RUNNING,
                    algorithm_name="test_algo",
                    algorithm_version="1.0",
                    progress_percent=25,
                    progress_stage="running",
                )
                db.add(stale_run)
                db.commit()
                stale_run_id = stale_run.id

            worker_app2 = create_app(settings)
            worker_app2.dependency_overrides[get_db] = _override_db
            worker_app2.dependency_overrides[get_settings] = lambda: settings
            with TestClient(worker_app2):
                pass

            with sf() as db:
                refreshed = db.scalar(select(ProcessingRun).where(ProcessingRun.id == stale_run_id))
                assert refreshed is not None and refreshed.status == ProcessingStatus.RUNNING
                db.delete(refreshed)
                db.commit()

            # Create a tiny crisp 2-colour PNG (300x40) with 72 dpi metadata.
            img = np.zeros((40, 300, 3), dtype=np.uint8)
            img[:, :150] = (200, 20, 40)
            img[:, 150:] = (20, 60, 180)
            png_buf = io.BytesIO()
            Image.fromarray(img).save(png_buf, format="PNG", dpi=(72, 72))

            up = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
                files={"file": ("two.png", png_buf.getvalue(), "image/png")},
                headers=headers,
            )
            assert up.status_code == 201, up.text

            # 1. Queue analysis in worker mode -> must stay QUEUED until worker runs.
            an = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
                json={"mode": "exact"},
                headers=headers,
            )
            assert an.status_code == 202, an.text
            an_run_id = uuid.UUID(an.json()["id"])

            with sf() as db:
                row = db.scalar(select(ProcessingRun).where(ProcessingRun.id == an_run_id))
                assert row is not None and row.status == ProcessingStatus.QUEUED
                assert row.task_type == ProcessingTaskType.ANALYZE_PALETTE

            assert run_worker_once(session_factory=sf, settings=settings, storage=storage) is True
            with sf() as db:
                row = db.scalar(select(ProcessingRun).where(ProcessingRun.id == an_run_id))
                assert row is not None and row.status == ProcessingStatus.SUCCEEDED

            # 2. Confirm palette & run separation via worker.
            an_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
            pal_id = an_state["latest_palette"]["id"]
            cf = client.patch(
                f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
                json={"is_confirmed": True},
                headers=headers,
            )
            assert cf.status_code == 200, cf.text

            sep = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
                json={"matching_rule": "exact_rgb"},
                headers=headers,
            )
            assert sep.status_code == 202, sep.text
            assert run_worker_once(session_factory=sf, settings=settings, storage=storage) is True

            sep_state = client.get(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
            ).json()
            rev_id = sep_state["active_separation_set"]["revision_id"]

            pf = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev_id}/preflight",
                json={},
                headers=headers,
            )
            assert pf.status_code == 201, pf.text

            # 3. Size preview endpoint returns Original, 300, 600, 1200 dpi estimates.
            preview = client.get(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports/size-preview",
                params={"revision_id": rev_id, "export_format": ExportFormat.PSD_LAYERED.value},
            )
            assert preview.status_code == 200, preview.text
            ests = preview.json()["estimates"]
            assert [e["output_dpi"] for e in ests] == [None, 300.0, 600.0, 1200.0]
            assert ests[0]["native_resolution"] is True
            assert all(e["allowed"] is True for e in ests)

            # 4. Request exceeding PSD 30,000 px limit returns HTTP 422 before creating a run.
            blocked = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports",
                json={
                    "revision_id": rev_id,
                    "export_format": "psd_layered",
                    "include_psd_layered": True,
                    "output_dpi": 1200,
                    "source_dpi_override": 10,
                    "warning_acknowledged": True,
                    "include_zip_bundle": False,
                },
                headers=headers,
            )
            assert blocked.status_code == 422, blocked.text
            assert blocked.json()["error"]["code"] == "PSD_DIMENSIONS_EXCEED_LIMIT"

            # 5. Enqueue 300 dpi layered PSD export via worker mode -> stays QUEUED, then succeeds.
            exp = client.post(
                f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports",
                json={
                    "revision_id": rev_id,
                    "export_format": "psd_layered",
                    "include_psd_layered": True,
                    "output_dpi": 300,
                    "warning_acknowledged": True,
                    "include_zip_bundle": False,
                },
                headers=headers,
            )
            assert exp.status_code == 202, exp.text
            exp_id = exp.json()["id"]
            assert exp.json()["status"] == "queued"
            assert run_worker_once(session_factory=sf, settings=settings, storage=storage) is True
            exp_done = client.get(f"/api/v1/organizations/{org_id}/exports/{exp_id}").json()
            assert exp_done["status"] == "succeeded"
            assert exp_done["download_available"] is True
    finally:
        engine.dispose()
        get_rate_limiter().reset()
