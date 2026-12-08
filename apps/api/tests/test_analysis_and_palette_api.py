"""Integration, async lifecycle, palette editing, immutability, and RBAC tests for Phase 7."""

import hashlib
import io
import uuid
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import AuditAction, AuthProvider, MembershipStatus, OrgRole
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import AuditEvent, Base, Organization, OrganizationMembership, ProcessingRun, User
from app.services.storage.backend import LocalStorageBackend, PrivateStorageBackend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher


def _make_tricolor_png_bytes() -> bytes:
    """Deterministic 40x20 RGBA PNG: 50% Navy (#18366F), 30% Gold (#B89A58), 20% Teal (#2A7B6F)."""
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


def _make_gradient_png_bytes(width: int = 40, height: int = 20) -> bytes:
    img = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            img.putpixel(
                (x, y),
                (
                    int((x / max(width - 1, 1)) * 255),
                    int((y / max(height - 1, 1)) * 255),
                    120,
                ),
            )
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(150, 150))
    return buf.getvalue()


def _make_exact_n_colour_png_bytes(unique_count: int = 873) -> bytes:
    """Create a deterministic PNG containing exact unique RGB colours (e.g., 873)."""
    side = 32  # 1024 pixels >= 873
    assert unique_count <= side * side
    img = Image.new("RGB", (side, side))
    palette_colours = [
        ((i % 16) * 16 + 4, ((i // 16) % 16) * 16 + 4, (i // 256) * 32 + 8)
        for i in range(unique_count)
    ]
    pixels: list[tuple[int, int, int]] = []
    for idx in range(side * side):
        pixels.append(palette_colours[idx] if idx < unique_count else palette_colours[0])
    img.putdata(pixels)
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(300, 300))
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


class _ManualTaskDispatcher(TaskDispatcher):
    """Test double that records queued tasks before running them on demand."""

    def __init__(self) -> None:
        self.pending: list[tuple[Any, dict[str, Any]]] = []

    def dispatch_analysis_run(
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
        self.pending.append(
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

    def run_next(self) -> None:
        runner, kwargs = self.pending.pop(0)
        runner(**kwargs)


@pytest.fixture
def analysis_env(
    tmp_path: Path,
) -> Generator[dict[str, Any], None, None]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase7_analysis.db"
    storage_dir = tmp_path / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    test_settings = Settings(
        app_env="test",
        auth_provider="local",
        auth_secret="phase7-analysis-test-secret-with-safe-length-32chars",
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
        analysis_max_exact_colours=12,
        analysis_default_target_colours=6,
        analysis_min_target_colours=2,
        analysis_max_target_colours=32,
    )

    with session_factory() as session:
        org1 = Organization(name="Mill Colour Studio", slug="mill-colour-studio")
        org2 = Organization(name="Other Studio", slug="other-studio")
        session.add_all([org1, org2])
        session.flush()

        pw = hash_password("TestPass123!")
        owner = _create_member(
            session,
            org=org1,
            email="owner@mill.test",
            full_name="Mill Owner",
            role_key=OrgRole.OWNER_ADMIN,
            password_hash=pw,
        )
        designer = _create_member(
            session,
            org=org1,
            email="designer@mill.test",
            full_name="Textile Designer",
            role_key=OrgRole.DESIGNER,
            password_hash=pw,
        )
        viewer = _create_member(
            session,
            org=org1,
            email="viewer@mill.test",
            full_name="Studio Viewer",
            role_key=OrgRole.VIEWER,
            password_hash=pw,
        )
        other_owner = _create_member(
            session,
            org=org2,
            email="outsider@other.test",
            full_name="Other Owner",
            role_key=OrgRole.OWNER_ADMIN,
            password_hash=pw,
        )
        session.commit()

        env_ids = {
            "org1_id": str(org1.id),
            "org2_id": str(org2.id),
            "owner_id": str(owner.id),
            "designer_id": str(designer.id),
            "viewer_id": str(viewer.id),
            "other_owner_id": str(other_owner.id),
        }

    def override_db() -> Generator[Session, None, None]:
        with session_factory() as db:
            yield db

    def override_settings() -> Settings:
        return test_settings

    app: FastAPI = create_app()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = override_settings

    with TestClient(app) as client:
        yield {
            "app": app,
            "client": client,
            "session_factory": session_factory,
            "settings": test_settings,
            "storage": LocalStorageBackend(storage_dir),
            **env_ids,
        }

    app.dependency_overrides.clear()
    engine.dispose()


def _login(client: TestClient, email: str) -> None:
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": "TestPass123!"})
    assert resp.status_code == 200, resp.text
    csrf = client.cookies.get("ts_csrf")
    assert csrf is not None
    client.headers["X-CSRF-Token"] = csrf


def _create_project_and_job(client: TestClient, org_id: str, job_name: str = "Floral Motif") -> str:
    proj_resp = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Spring Print Collection", "description": "Atelier A"},
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = proj_resp.json()["id"]

    job_resp = client.post(
        f"/api/v1/organizations/{org_id}/projects/{project_id}/jobs",
        json={"name": job_name, "workflow_type": "colour_layers"},
    )
    assert job_resp.status_code == 201, job_resp.text
    return str(job_resp.json()["id"])


def test_queued_running_succeeded_lifecycle_and_immutability(analysis_env: dict[str, Any]) -> None:
    app: FastAPI = analysis_env["app"]
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    session_factory: sessionmaker[Session] = analysis_env["session_factory"]
    storage: LocalStorageBackend = analysis_env["storage"]

    _login(client, "designer@mill.test")
    job_id = _create_project_and_job(client, org_id)

    # Attempt analysis before uploading artwork -> 400
    no_art_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact"},
    )
    assert no_art_resp.status_code == 400
    assert no_art_resp.json()["error"]["code"] == "NO_SOURCE_ARTWORK"

    png_bytes = _make_tricolor_png_bytes()
    expected_sha256 = hashlib.sha256(png_bytes).hexdigest()

    upload_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("tricolor-print.png", png_bytes, "image/png")},
    )
    assert upload_resp.status_code == 201

    # Pause dispatcher to observe genuine queued -> succeeded transition cleanly
    manual_dispatcher = _ManualTaskDispatcher()
    app.dependency_overrides[get_task_dispatcher] = lambda: manual_dispatcher

    start_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "exact",
            "ignore_transparent": True,
            "palette_name": "Tricolor Exact Base",
            "idempotency_key": "exact-run-1",
        },
    )
    assert start_resp.status_code == 202
    queued_run = start_resp.json()
    run_id = queued_run["id"]
    assert queued_run["status"] == "queued"
    assert queued_run["progress_percent"] == 0
    assert queued_run["progress_stage"] == "queued"
    assert queued_run["settings_json"]["mode"] == "exact"

    # Idempotency check returns identical run without creating duplicate work
    dup_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact", "idempotency_key": "exact-run-1"},
    )
    assert dup_resp.status_code == 202
    assert dup_resp.json()["id"] == run_id
    assert len(manual_dispatcher.pending) == 1

    poll_queued = client.get(f"/api/v1/organizations/{org_id}/processing-runs/{run_id}")
    assert poll_queued.status_code == 200
    assert poll_queued.json()["status"] == "queued"

    # Execute queued background work
    manual_dispatcher.run_next()

    poll_done = client.get(f"/api/v1/organizations/{org_id}/processing-runs/{run_id}")
    assert poll_done.status_code == 200
    assert poll_done.json()["status"] == "succeeded"
    assert poll_done.json()["progress_percent"] == 100

    state_resp = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis")
    assert state_resp.status_code == 200
    state = state_resp.json()
    assert state["source_asset"]["checksum_sha256"] == expected_sha256
    palette = state["latest_palette"]
    assert palette is not None
    assert palette["name"] == "Tricolor Exact Base"
    assert palette["analysis_mode"] == "exact"
    assert palette["algorithm_name"] == "deterministic_exact_histogram"
    assert palette["algorithm_version"] == "1.0.0"
    assert palette["source_checksum_sha256"] == expected_sha256
    assert palette["total_pixels"] == 800
    assert palette["analyzed_pixels"] == 800
    assert palette["unique_colour_count"] == 3
    assert [
        (e["hex_value"], e["pixel_count"], e["coverage_percent"]) for e in palette["entries"]
    ] == [
        ("#18366F", 400, 50.0),
        ("#B89A58", 240, 30.0),
        ("#2A7B6F", 160, 20.0),
    ]

    # Verify original stored bytes are byte-for-byte unchanged
    with session_factory() as db:
        runs = db.scalars(
            select(ProcessingRun).where(ProcessingRun.job_id == uuid.UUID(job_id))
        ).all()
        assert len(runs) == 1
        asset_key = next(storage.root_dir.glob(f"organizations/{org_id}/jobs/{job_id}/originals/*"))
        assert hashlib.sha256(asset_key.read_bytes()).hexdigest() == expected_sha256


def test_failed_analysis_visibility_retry_and_quantized_workflow(
    analysis_env: dict[str, Any],
) -> None:
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]

    _login(client, "owner@mill.test")
    job_id = _create_project_and_job(client, org_id, "Gradient Scarf")

    gradient_png = _make_gradient_png_bytes()
    upload_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("gradient-scarf.png", gradient_png, "image/png")},
    )
    assert upload_resp.status_code == 201

    # Exact mode fails safely on gradient (configured limit = 12 in test_settings)
    start_exact = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact"},
    )
    assert start_exact.status_code == 202
    failed_run_id = start_exact.json()["id"]

    state_after_fail = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert state_after_fail["latest_run"]["id"] == failed_run_id
    assert state_after_fail["latest_run"]["status"] == "failed"
    assert state_after_fail["latest_run"]["error_code"] == "EXACT_COLOUR_LIMIT_EXCEEDED"
    assert "Quantized" in state_after_fail["latest_run"]["error_message"]
    assert state_after_fail["latest_palette"] is None

    # Replace artwork with tricolor flat artwork and retry the failed Exact run -> succeeds!
    replace_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("flat-scarf.png", _make_tricolor_png_bytes(), "image/png")},
    )
    assert replace_resp.status_code == 201

    retry_resp = client.post(
        f"/api/v1/organizations/{org_id}/processing-runs/{failed_run_id}/retry"
    )
    assert retry_resp.status_code == 202
    assert retry_resp.json()["retry_count"] == 1

    retried_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert retried_state["latest_run"]["status"] == "succeeded"
    assert retried_state["latest_palette"]["unique_colour_count"] == 3

    # Retrying an already succeeded run must fail cleanly with 409 Conflict
    invalid_retry = client.post(
        f"/api/v1/organizations/{org_id}/processing-runs/{failed_run_id}/retry"
    )
    assert invalid_retry.status_code == 409

    # Upload gradient again and run explicit Quantized analysis -> succeeds cleanly
    client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("gradient-again.png", gradient_png, "image/png")},
    )
    quant_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 5,
            "respect_locked_colours": False,
        },
    )
    assert quant_resp.status_code == 202

    quant_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert quant_state["latest_run"]["status"] == "succeeded"
    quant_palette = quant_state["latest_palette"]
    assert quant_palette["analysis_mode"] == "quantized"
    assert quant_palette["target_colour_count"] == 5
    assert quant_palette["algorithm_name"] == "deterministic_cielab_kmeans"
    assert len(quant_palette["entries"]) <= 5
    assert (
        sum(e["pixel_count"] for e in quant_palette["entries"]) == quant_palette["analyzed_pixels"]
    )


def test_palette_editing_merge_reorder_remove_locking_and_rbac(
    analysis_env: dict[str, Any],
) -> None:
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    org2_id: str = analysis_env["org2_id"]
    session_factory: sessionmaker[Session] = analysis_env["session_factory"]

    _login(client, "designer@mill.test")
    job_id = _create_project_and_job(client, org_id, "Editable Palette Silk")
    client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("silk.png", _make_tricolor_png_bytes(), "image/png")},
    )
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
        ).status_code
        == 202
    )

    state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    palette = state["latest_palette"]
    palette_id = palette["id"]
    first_id = palette["entries"][0]["id"]
    second_id = palette["entries"][1]["id"]
    third_id = palette["entries"][2]["id"]

    # Rename palette and confirm it
    rename_pal = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}",
        json={"name": "Silk Ground & Trim", "is_confirmed": True},
    )
    assert rename_pal.status_code == 200
    assert rename_pal.json()["name"] == "Silk Ground & Trim"
    assert rename_pal.json()["is_confirmed"] is True

    # Edit swatch name, RGB value, and lock flag -> resets confirmation and updates hex <-> rgb
    edit_swatch = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{first_id}",
        json={
            "display_name": "Deep Indigo Ink",
            "rgb_r": 16,
            "rgb_g": 42,
            "rgb_b": 99,
            "is_locked": True,
        },
    )
    assert edit_swatch.status_code == 200
    updated_first = next(e for e in edit_swatch.json()["entries"] if e["id"] == first_id)
    assert updated_first["display_name"] == "Deep Indigo Ink"
    assert updated_first["hex_value"] == "#102A63"
    assert updated_first["is_locked"] is True
    assert edit_swatch.json()["is_confirmed"] is False

    # Editing colour value or deleting a locked swatch is blocked cleanly with 409
    locked_hex_attempt = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{first_id}",
        json={"hex_value": "#FF0000"},
    )
    assert locked_hex_attempt.status_code == 409
    assert locked_hex_attempt.json()["error"]["code"] == "ENTRY_LOCKED"

    locked_delete = client.delete(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{first_id}?confirm=true"
    )
    assert locked_delete.status_code == 409

    # Re-run quantized analysis with respect_locked_colours=True -> preserves Deep Indigo #102A63
    quant_locked = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "quantized", "target_colour_count": 3, "respect_locked_colours": True},
    )
    assert quant_locked.status_code == 202
    new_palette = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]
    assert any(
        e["hex_value"] == "#102A63" and e["is_locked"] and e["display_name"] == "Deep Indigo Ink"
        for e in new_palette["entries"]
    )

    # Switch back to editing original palette: reorder entries
    reorder_resp = client.post(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/reorder",
        json={"entry_ids": [third_id, first_id, second_id]},
    )
    assert reorder_resp.status_code == 200
    assert [e["id"] for e in reorder_resp.json()["entries"]] == [third_id, first_id, second_id]
    assert [e["sort_order"] for e in reorder_resp.json()["entries"]] == [0, 1, 2]

    # Merge requires confirm=true
    unconfirmed_merge = client.post(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/merge",
        json={"entry_ids": [second_id, third_id], "confirm": False},
    )
    assert unconfirmed_merge.status_code == 400

    # Confirmed merge combines counts & percentages cleanly
    confirmed_merge = client.post(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/merge",
        json={
            "entry_ids": [second_id, third_id],
            "target_entry_id": second_id,
            "display_name": "Warm Olive Blend",
            "confirm": True,
        },
    )
    assert confirmed_merge.status_code == 200
    merged_entries = confirmed_merge.json()["entries"]
    assert len(merged_entries) == 2
    merged_second = next(e for e in merged_entries if e["id"] == second_id)
    assert merged_second["display_name"] == "Warm Olive Blend"
    assert merged_second["pixel_count"] == 400
    assert merged_second["coverage_percent"] == 50.0

    # Remove requires confirm=true, and succeeds for unlocked non-last entry
    unconfirmed_del = client.delete(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{second_id}"
    )
    assert unconfirmed_del.status_code == 400

    confirmed_del = client.delete(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{second_id}?confirm=true"
    )
    assert confirmed_del.status_code == 200
    assert len(confirmed_del.json()["entries"]) == 1

    # Unlock last remaining entry and confirm deleting the final entry is rejected cleanly
    client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{first_id}",
        json={"is_locked": False},
    )
    last_del = client.delete(
        f"/api/v1/organizations/{org_id}/palettes/{palette_id}/entries/{first_id}?confirm=true"
    )
    assert last_del.status_code == 400
    assert last_del.json()["error"]["code"] == "LAST_ENTRY_CANNOT_REMOVE"

    # Viewer role can read palette/analysis state, but cannot analyze or edit
    _login(client, "viewer@mill.test")
    assert client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").status_code == 200
    assert client.get(f"/api/v1/organizations/{org_id}/palettes/{palette_id}").status_code == 200
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{palette_id}",
            json={"name": "Nope"},
        ).status_code
        == 403
    )

    # Cross-org isolation: non-member on org1 returns 403; org2 requesting org1 resources -> 404
    _login(client, "outsider@other.test")
    assert client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").status_code == 403
    assert client.get(f"/api/v1/organizations/{org2_id}/jobs/{job_id}/analysis").status_code == 404
    assert client.get(f"/api/v1/organizations/{org2_id}/palettes/{palette_id}").status_code == 404

    # Audit events captured across lifecycle
    with session_factory() as db:
        actions = set(
            db.scalars(
                select(AuditEvent.action).where(AuditEvent.organization_id == uuid.UUID(org_id))
            ).all()
        )
        assert {
            AuditAction.ANALYSIS_STARTED,
            AuditAction.ANALYSIS_SUCCEEDED,
            AuditAction.PALETTE_UPDATED,
            AuditAction.PALETTE_MERGED,
        }.issubset(actions)


def test_optional_palette_name_detected_counts_and_reanalysis_no_duplicates(
    analysis_env: dict[str, Any],
) -> None:
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]

    _login(client, "owner@mill.test")
    job_id = _create_project_and_job(client, org_id, "Reanalysis Dedup Job")

    # Upload 40x20 gradient (> 12 unique colours limit in test fixture)
    grad_bytes = _make_gradient_png_bytes()
    expected_sha256 = hashlib.sha256(grad_bytes).hexdigest()
    up_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("photo-gradient.png", grad_bytes, "image/png")},
    )
    assert up_resp.status_code == 201

    initial_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis")
    assert initial_state.status_code == 200
    assert initial_state.json()["detected_unique_colours"] > 12
    assert initial_state.json()["exceeds_exact_limit"] is True

    # Exact mode fails with structured guidance and leaves 0 palettes in DB
    fail_exact = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact", "palette_name": ""},
    )
    assert fail_exact.status_code == 202
    after_fail = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert after_fail["latest_run"]["status"] == "failed"
    assert after_fail["latest_run"]["error_code"] == "EXACT_COLOUR_LIMIT_EXCEEDED"
    assert after_fail["palettes"] == []

    # Quantized (12 colours) with blank optional palette_name succeeds cleanly
    q1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 12,
            "ignore_transparent": True,
            "palette_name": "   ",
        },
    )
    assert q1.status_code == 202
    state_q1 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert len(state_q1["palettes"]) == 1
    pal1 = state_q1["latest_palette"]
    assert pal1["analysis_mode"] == "quantized"
    assert pal1["target_colour_count"] == 12
    assert pal1["name"] == "Quantized Palette (12 colours)"
    assert 1 <= len(pal1["entries"]) <= 12
    assert 99.5 <= sum(e["coverage_percent"] for e in pal1["entries"]) <= 100.5
    assert pal1["source_checksum_sha256"] == expected_sha256

    # Re-running identical parameters reuses the matching unconfirmed palette (no duplicate)
    q2 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 12,
            "ignore_transparent": True,
            "palette_name": None,
        },
    )
    assert q2.status_code == 202
    state_q2 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert len(state_q2["palettes"]) == 1
    assert state_q2["latest_palette"]["id"] == pal1["id"]

    # Running with a different target count (6) creates a separate history palette entry cleanly
    q3 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 6,
            "ignore_transparent": True,
        },
    )
    assert q3.status_code == 202
    state_q3 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    assert len(state_q3["palettes"]) == 2
    assert state_q3["latest_palette"]["target_colour_count"] == 6


def test_873_unique_colours_exact_fails_and_quantized_12_succeeds(
    analysis_env: dict[str, Any],
) -> None:
    app: FastAPI = analysis_env["app"]
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    base_settings: Settings = analysis_env["settings"]
    storage: LocalStorageBackend = analysis_env["storage"]

    # Explicitly test production default cap of 256 exact colours against an 873-colour image.
    prod_cap_settings = base_settings.model_copy(update={"analysis_max_exact_colours": 256})
    prev_override = app.dependency_overrides.get(get_settings)
    app.dependency_overrides[get_settings] = lambda: prod_cap_settings

    try:
        _login(client, "designer@mill.test")
        job_id = _create_project_and_job(client, org_id, "873 Colour Test Job")

        png_873 = _make_exact_n_colour_png_bytes(873)
        expected_sha256 = hashlib.sha256(png_873).hexdigest()

        up_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("motif-873.png", png_873, "image/png")},
        )
        assert up_resp.status_code == 201, up_resp.text
        asset_id = str(up_resp.json()["source_asset"]["id"])

        initial = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis")
        assert initial.status_code == 200
        assert initial.json()["detected_unique_colours"] == 873
        assert initial.json()["exceeds_exact_limit"] is True

        # Exact extraction MUST fail safely against 256 limit and never silently downgrade.
        exact_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={
                "mode": "exact",
                "source_asset_id": asset_id,
                "ignore_transparent": True,
            },
        )
        assert exact_resp.status_code == 202
        after_exact = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
        assert after_exact["latest_run"]["status"] == "failed"
        assert after_exact["latest_run"]["error_code"] == "EXACT_COLOUR_LIMIT_EXCEEDED"
        assert "873 unique colours" in after_exact["latest_run"]["error_message"]
        assert "limit of 256" in after_exact["latest_run"]["error_message"]

        # Mismatched source_asset_id is rejected before queueing.
        bad_asset_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={
                "mode": "quantized",
                "target_colour_count": 12,
                "source_asset_id": str(uuid.uuid4()),
            },
        )
        assert bad_asset_resp.status_code == 400
        assert bad_asset_resp.json()["error"]["code"] == "INVALID_SOURCE_ARTWORK"

        # Quantized request (case-variant mode + target 12 + explicit asset ID) succeeds.
        quant_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={
                "mode": "QUANTIZED",
                "target_colour_count": 12,
                "source_asset_id": asset_id,
                "ignore_transparent": True,
                "palette_name": "873 Motif Screen Palette",
            },
        )
        assert quant_resp.status_code == 202, quant_resp.text
        queued = quant_resp.json()
        assert queued["settings_json"]["mode"] == "quantized"
        assert queued["settings_json"]["target_colour_count"] == 12
        assert queued["settings_json"]["source_asset_id"] == asset_id
        assert queued["settings_json"]["palette_name"] == "873 Motif Screen Palette"

        final_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
        assert final_state["latest_run"]["status"] == "succeeded"
        assert final_state["latest_run"]["error_code"] is None
        palette = final_state["latest_palette"]
        assert palette is not None
        assert palette["job_id"] == job_id
        assert palette["source_asset_id"] == asset_id
        assert palette["analysis_mode"] == "quantized"
        assert palette["target_colour_count"] == 12
        assert palette["unique_colour_count"] == 873
        assert palette["name"] == "873 Motif Screen Palette"
        assert 1 <= len(palette["entries"]) <= 12
        assert 99.5 <= sum(e["coverage_percent"] for e in palette["entries"]) <= 100.5
        assert palette["source_checksum_sha256"] == expected_sha256

        # Source file bytes on disk stay completely unmodified.
        stored_file = next(
            storage.root_dir.glob(f"organizations/{org_id}/jobs/{job_id}/originals/*")
        )
        assert hashlib.sha256(stored_file.read_bytes()).hexdigest() == expected_sha256
        assert up_resp.json()["source_asset"]["detected_unique_colours"] == 873
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_settings] = prev_override
        else:
            app.dependency_overrides.pop(get_settings, None)


def test_high_colour_jpeg_upload_caches_count_and_quantizes_quickly(
    analysis_env: dict[str, Any],
) -> None:
    import numpy as np

    app: FastAPI = analysis_env["app"]
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    base_settings: Settings = analysis_env["settings"]
    storage: LocalStorageBackend = analysis_env["storage"]

    prod_cap = base_settings.model_copy(update={"analysis_max_exact_colours": 256})
    prev_override = app.dependency_overrides.get(get_settings)
    app.dependency_overrides[get_settings] = lambda: prod_cap

    try:
        _login(client, "designer@mill.test")
        job_id = _create_project_and_job(client, org_id, "High-Colour Print JPEG")

        w, h = 320, 240
        yy, xx = np.mgrid[0:h, 0:w]
        arr = np.stack(
            [
                ((xx * 255) // (w - 1)).astype(np.uint8),
                ((yy * 255) // (h - 1)).astype(np.uint8),
                (((xx * 3 + yy * 5) * 255) // (w * 3 + h * 5)).astype(np.uint8),
            ],
            axis=2,
        )
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="JPEG", quality=96, dpi=(300, 300))
        jpeg_bytes = buf.getvalue()
        expected_sha256 = hashlib.sha256(jpeg_bytes).hexdigest()

        up_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
            files={"file": ("hetNEW.jpg", jpeg_bytes, "image/jpeg")},
        )
        assert up_resp.status_code == 201, up_resp.text
        asset = up_resp.json()["source_asset"]
        asset_id = str(asset["id"])
        assert asset["detected_unique_colours"] > 20_000

        state_resp = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
        assert state_resp["detected_unique_colours"] == asset["detected_unique_colours"]
        assert state_resp["exceeds_exact_limit"] is True

        quant_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={
                "mode": "quantized",
                "target_colour_count": 12,
                "source_asset_id": asset_id,
                "ignore_transparent": True,
                "palette_name": "High-Res Textile Palette",
            },
        )
        assert quant_resp.status_code == 202
        final_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
        assert final_state["latest_run"]["status"] == "succeeded"
        pal = final_state["latest_palette"]
        assert pal["analysis_mode"] == "quantized"
        assert pal["source_asset_id"] == asset_id
        assert 4 <= len(pal["entries"]) <= 12
        assert 99.5 <= sum(e["coverage_percent"] for e in pal["entries"]) <= 100.5
        stored_file = next(
            storage.root_dir.glob(f"organizations/{org_id}/jobs/{job_id}/originals/*")
        )
        assert hashlib.sha256(stored_file.read_bytes()).hexdigest() == expected_sha256
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_settings] = prev_override
        else:
            app.dependency_overrides.pop(get_settings, None)


def test_colour_naming_pixel_eyedropper_and_visual_plate_previews(
    analysis_env: dict[str, Any],
) -> None:
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    org2_id: str = analysis_env["org2_id"]

    _login(client, "designer@mill.test")
    job_id = _create_project_and_job(client, org_id, "Plate Preview & Eyedropper Job")

    tricolor_png = _make_tricolor_png_bytes()
    expected_sha = hashlib.sha256(tricolor_png).hexdigest()
    up_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("tricolor-print.png", tricolor_png, "image/png")},
    )
    assert up_resp.status_code == 201
    asset_id = str(up_resp.json()["source_asset"]["id"])

    run_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact", "source_asset_id": asset_id},
    )
    assert run_resp.status_code == 202

    state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    pal = state["latest_palette"]
    pal_id = pal["id"]
    navy_entry = next(e for e in pal["entries"] if e["hex_value"] == "#18366F")
    assert navy_entry["hue_family"] == "Blue / Navy"
    assert not navy_entry["display_name"].startswith("Colour ")

    # Pixel eyedropper at top row (y_norm=0.1) samples exact Navy pixel and matches swatch (dE = 0)
    sample_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/assets/{asset_id}/sample-pixel"
        f"?x_norm=0.25&y_norm=0.1&palette_id={pal_id}"
    )
    assert sample_resp.status_code == 200, sample_resp.text
    sample = sample_resp.json()
    assert sample["hex_value"] == "#18366F"
    assert sample["hue_family"] == "Blue / Navy"
    assert sample["nearest_swatch_id"] == navy_entry["id"]
    assert sample["nearest_delta_e"] == pytest.approx(0.0, abs=0.2)

    # Composite reduced preview returns valid PNG bytes
    comp_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/composite-preview?cleanup_px=16"
    )
    assert comp_resp.status_code == 200
    assert comp_resp.headers["content-type"].startswith("image/png")
    assert comp_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Isolated plate overlay preview highlights ~50% Navy plate accurately
    plate_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plate-preview"
        f"?entry_id={navy_entry['id']}&cleanup_px=0"
    )
    assert plate_resp.status_code == 200
    assert plate_resp.headers["content-type"].startswith("image/png")
    assert plate_resp.content.startswith(b"\x89PNG\r\n\x1a\n")
    matched_pct = float(plate_resp.headers["x-plate-matched-percent"])
    assert 48.0 <= matched_pct <= 52.0

    # Original file remains bit-for-bit untouched
    dl_orig = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/assets/{asset_id}/download")
    assert hashlib.sha256(dl_orig.content).hexdigest() == expected_sha

    # Back as designer: verify multi-plate inventory, B&W film positive, SVG vector, & ZIP export
    _login(client, "designer@mill.test")
    assert sample["cmyk"] == [78, 51, 0, 56]
    assert len(sample["loupe_grid"]) == 5

    inv_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plates?cleanup_px=0"
    )
    assert inv_resp.status_code == 200, inv_resp.text
    inv_body = inv_resp.json()
    assert len(inv_body["plates"]) == 3
    assert sum(p["coverage_percent"] for p in inv_body["plates"]) == pytest.approx(100.0, abs=0.2)

    film_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plate-preview"
        f"?entry_id={navy_entry['id']}&view_mode=film_positive"
    )
    assert film_resp.status_code == 200
    assert film_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    svg_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plate-svg"
        f"?entry_id={navy_entry['id']}"
    )
    assert svg_resp.status_code == 200
    assert svg_resp.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in svg_resp.text

    zip_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/export-zip"
    )
    assert zip_resp.status_code == 200
    assert zip_resp.headers["content-type"].startswith("application/zip")
    assert zip_resp.content.startswith(b"PK")

    # Cross-org isolation: org2 cannot inspect pixels or render previews on org1 job
    _login(client, "outsider@other.test")
    assert (
        client.get(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/assets/{asset_id}/sample-pixel"
            "?x_norm=0.25&y_norm=0.1"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/palettes/{pal_id}/composite-preview"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/palettes/{pal_id}/plates"
        ).status_code
        == 404
    )


def test_error_heatmap_halftone_backdrop_and_pin_swatch_entry_flow(
    analysis_env: dict[str, Any],
) -> None:
    """
    Verify Error Heatmap endpoint (no entry_id needed), Halftone LPI film positive, optional
    studio backdrop exclusion flag, and 1-click Pin/Add swatch plate endpoint with RBAC.
    """
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    org2_id: str = analysis_env["org2_id"]

    _login(client, "designer@mill.test")
    job_id = _create_project_and_job(client, org_id, "Pin Recovery Tee")

    # Upload tricolor artwork (Navy, Gold, Crimson)
    img = Image.new("RGBA", (60, 60))
    for y in range(60):
        for x in range(60):
            if y < 20:
                img.putpixel((x, y), (24, 54, 111, 255))
            elif y < 40:
                img.putpixel((x, y), (184, 154, 88, 255))
            else:
                img.putpixel((x, y), (186, 36, 52, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw_bytes = buf.getvalue()
    expected_sha = hashlib.sha256(raw_bytes).hexdigest()

    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("tricolor.png", raw_bytes, "image/png")},
    )
    assert up.status_code == 201, up.text
    asset_id = str(up.json()["source_asset"]["id"])

    # Run quantized with k=2 + ignore_border_background flag so Crimson becomes a hotspot
    run_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 2,
            "source_asset_id": asset_id,
            "ignore_transparent": True,
            "ignore_border_background": False,
            "palette_name": "Two Ink Test",
        },
    )
    assert run_resp.status_code == 202, run_resp.text

    state_resp = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis")
    assert state_resp.status_code == 200
    pal = state_resp.json()["latest_palette"]
    pal_id = pal["id"]
    first_entry_id = pal["entries"][0]["id"]

    # Plates inventory reports mean_delta_e & worst_hotspot_hex
    inv_resp = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plates")
    assert inv_resp.status_code == 200, inv_resp.text
    inv = inv_resp.json()
    assert "mean_delta_e" in inv
    assert "coverage_within_tolerance_percent" in inv
    assert inv["worst_hotspot_delta_e"] is not None

    # Error heatmap streams without requiring entry_id
    hm_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plate-preview"
        "?view_mode=error_heatmap"
    )
    assert hm_resp.status_code == 200, hm_resp.text
    assert hm_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Halftone LPI film positive streams cleanly
    ht_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/plate-preview"
        f"?entry_id={first_entry_id}&view_mode=film_positive&halftone=true&halftone_lpi=45"
    )
    assert ht_resp.status_code == 200, ht_resp.text
    assert ht_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Viewer cannot pin/add a new colour plate (403)
    _login(client, "viewer@mill.test")
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/entries",
            json={"hex_value": "#BA2434", "is_locked": True},
        ).status_code
        == 403
    )

    # Outsider gets 404
    _login(client, "outsider@other.test")
    assert (
        client.post(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/palettes/{pal_id}/entries",
            json={"hex_value": "#BA2434", "is_locked": True},
        ).status_code
        == 404
    )

    hotspot_hex = inv["worst_hotspot_hex"]
    assert hotspot_hex is not None

    # Designer pins the missing Error Heatmap hotspot colour -> 201, locked=True, 3 entries ~100%
    _login(client, "designer@mill.test")
    pin_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_id}/entries",
        json={"hex_value": hotspot_hex, "display_name": "Hotspot Recovery", "is_locked": True},
    )
    assert pin_resp.status_code == 201, pin_resp.text
    updated_pal = pin_resp.json()
    assert len(updated_pal["entries"]) == 3
    pinned = next(e for e in updated_pal["entries"] if e["hex_value"] == hotspot_hex)
    assert pinned["is_locked"] is True
    assert pinned["display_name"] == "Hotspot Recovery"
    total_cov = sum(e["coverage_percent"] for e in updated_pal["entries"])
    assert total_cov == pytest.approx(100.0, abs=0.2)

    # Immutable source artwork checksum preserved
    dl = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/assets/{asset_id}/download")
    assert hashlib.sha256(dl.content).hexdigest() == expected_sha


def test_cross_asset_locked_swatch_isolation_and_quality_validation_telemetry(
    analysis_env: dict[str, Any],
) -> None:
    """Replacing artwork isolates locked swatches per asset & records quality telemetry."""
    client: TestClient = analysis_env["client"]
    org_id: str = analysis_env["org1_id"]
    _login(client, "designer@mill.test")
    job_id = _create_project_and_job(client, org_id, "Replaced Asset Isolation")

    # Artwork A: white border around crimson & green inner blocks
    buf_a = io.BytesIO()
    img_a = Image.new("RGB", (60, 40), (248, 248, 248))
    for y in range(8, 32):
        for x in range(8, 30):
            img_a.putpixel((x, y), (190, 20, 35))
        for x in range(30, 52):
            img_a.putpixel((x, y), (30, 145, 70))
    img_a.save(buf_a, format="PNG")
    up_a = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("art_a.png", buf_a.getvalue(), "image/png")},
    )
    assert up_a.status_code == 201
    asset_a_id = str(up_a.json()["source_asset"]["id"])

    run_a = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 2,
            "source_asset_id": asset_a_id,
            "ignore_border_background": True,
        },
    )
    assert run_a.status_code == 202
    state_a = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    pal_a = state_a["latest_palette"]
    assert pal_a["quality_status"] == "passed"
    assert pal_a["coverage_within_tolerance_percent"] >= 99.0

    # Lock red entry from Artwork A
    red_entry = next(e for e in pal_a["entries"] if e["rgb_r"] > 150)
    lock_resp = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal_a['id']}/entries/{red_entry['id']}",
        json={"is_locked": True},
    )
    assert lock_resp.status_code == 200

    # Replace artwork on SAME job with Artwork B: pure yellow & navy
    buf_b = io.BytesIO()
    img_b = Image.new("RGB", (60, 40), (238, 210, 45))
    for y in range(40):
        for x in range(30, 60):
            img_b.putpixel((x, y), (20, 48, 122))
    img_b.save(buf_b, format="PNG")
    up_b = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("art_b.png", buf_b.getvalue(), "image/png")},
    )
    assert up_b.status_code in (200, 201)
    asset_b_id = str(up_b.json()["source_asset"]["id"])
    assert asset_b_id != asset_a_id

    # Re-run analysis on Artwork B with respect_locked_colours=True — must NOT pull Artwork A's red
    run_b = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "quantized",
            "target_colour_count": 2,
            "source_asset_id": asset_b_id,
            "respect_locked_colours": True,
            "ignore_border_background": False,
        },
    )
    assert run_b.status_code == 202
    state_b = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    pal_b = state_b["latest_palette"]
    assert pal_b["source_asset_id"] == asset_b_id
    assert all(e["hex_value"] != red_entry["hex_value"] for e in pal_b["entries"])
    assert any(e["rgb_r"] > 200 and e["rgb_g"] > 180 for e in pal_b["entries"])
    assert any(e["rgb_b"] > 90 and e["rgb_r"] < 50 for e in pal_b["entries"])

    inv_b = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/palettes/{pal_b['id']}/plates"
    )
    assert inv_b.status_code == 200
    val = inv_b.json()["validation"]
    assert val is not None
    assert val["is_valid"] is True
    assert val["missing_opaque_pixels"] == 0
    assert val["plate_composite_desync_pixels"] == 0

