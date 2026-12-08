"""Integration tests for Phase 8 colour separation API, async lifecycle, RBAC & revisions."""

import hashlib
import io
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from engines.separation import SEPARATION_ALGORITHM_VERSION
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import AuthProvider, MembershipStatus, OrgRole
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import Base, Organization, OrganizationMembership, User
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


class _QueuedTaskDispatcher(TaskDispatcher):
    """Test dispatcher capturing separation tasks cleanly for queued/cancel/retry testing."""

    def __init__(self, *, hold_separation: bool = False) -> None:
        self.hold_separation = hold_separation
        self.pending: list[tuple[Any, dict[str, Any]]] = []

    def dispatch_separation_run(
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
        kwargs = {
            "run_id": run_id,
            "session_factory": session_factory,
            "settings": settings,
            "storage": storage,
        }
        if self.hold_separation:
            self.pending.append((runner, kwargs))
        else:
            runner(**kwargs)

    def run_next(self) -> None:
        runner, kwargs = self.pending.pop(0)
        runner(**kwargs)


@pytest.fixture
def sep_env(tmp_path: Path) -> Generator[dict[str, Any], None, None]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase8_sep.db"
    storage_dir = tmp_path / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    test_settings = Settings(
        app_env="test",
        auth_provider="local",
        auth_secret="phase8-separation-test-secret-with-safe-length-32",
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
        analysis_max_exact_colours=24,
    )

    with session_factory() as session:
        org1 = Organization(name="Sep Atelier", slug="sep-atelier")
        org2 = Organization(name="Rival Atelier", slug="rival-atelier")
        session.add_all([org1, org2])
        session.flush()

        pw = hash_password("TestPass123!")
        _create_member(
            session,
            org=org1,
            email="prepress@sep.test",
            full_name="Prepress Op",
            role_key=OrgRole.PREPRESS_OPERATOR,
            password_hash=pw,
        )
        _create_member(
            session,
            org=org1,
            email="viewer@sep.test",
            full_name="Viewer User",
            role_key=OrgRole.VIEWER,
            password_hash=pw,
        )
        _create_member(
            session,
            org=org2,
            email="outsider@rival.test",
            full_name="Outsider User",
            role_key=OrgRole.OWNER_ADMIN,
            password_hash=pw,
        )
        session.commit()

        ids = {"org1_id": str(org1.id), "org2_id": str(org2.id)}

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
            "settings": test_settings,
            "storage": LocalStorageBackend(storage_dir),
            **ids,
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


def _setup_job_and_artwork(
    client: TestClient, org_id: str, name: str = "Floral Tee"
) -> tuple[str, str, str]:
    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": f"Proj {name}"},
    )
    assert proj.status_code == 201, proj.text
    proj_id = proj.json()["id"]

    job = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
        json={"name": name, "workflow_type": "colour_layers"},
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["id"]

    png_bytes = _make_tricolor_png_bytes()
    sha = hashlib.sha256(png_bytes).hexdigest()
    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("tricolor.png", png_bytes, "image/png")},
    )
    assert up.status_code == 201, up.text
    return job_id, up.json()["source_asset"]["id"], sha


def test_phase8_separation_validation_generation_visibility_revisions_and_rbac(
    sep_env: dict[str, Any],
) -> None:
    """Verify full Phase 8 separation validation, plate generation, composite, revisions & RBAC."""
    client: TestClient = sep_env["client"]
    org_id: str = sep_env["org1_id"]
    org2_id: str = sep_env["org2_id"]
    storage: LocalStorageBackend = sep_env["storage"]

    _login(client, "prepress@sep.test")
    job_id, asset_id, expected_sha = _setup_job_and_artwork(client, org_id)

    # Attempting separation before any palette fails safely
    no_pal = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={},
    )
    assert no_pal.status_code == 400
    assert no_pal.json()["error"]["code"] == "NO_PALETTE_AVAILABLE"

    # Run Exact palette analysis (unconfirmed initially)
    ana = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact", "source_asset_id": asset_id},
    )
    assert ana.status_code == 202
    pal = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]
    pal_id = pal["id"]

    # Attempting separation on unconfirmed palette rejects with PALETTE_NOT_CONFIRMED
    unconf = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id},
    )
    assert unconf.status_code == 400
    assert unconf.json()["error"]["code"] == "PALETTE_NOT_CONFIRMED"

    # Confirm the palette
    conf_resp = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
        json={"is_confirmed": True},
    )
    assert conf_resp.status_code == 200

    # Deselect 1 swatch and ensure only 2 selected entries generate plates
    teal_entry = next(e for e in pal["entries"] if e["hex_value"] == "#2A7B6F")
    client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal_id}/entries/{teal_entry['id']}",
        json={"is_selected": False},
    )
    # Re-confirm after swatch toggle (toggling resets confirmation per Phase 7 safety invariant)
    client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
        json={"is_confirmed": True},
    )

    # Viewer cannot generate separations (403)
    _login(client, "viewer@sep.test")
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
            json={"palette_id": pal_id},
        ).status_code
        == 403
    )

    # Prepress operator starts separation with explicit idempotency key
    _login(client, "prepress@sep.test")
    sep_start = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={
            "palette_id": pal_id,
            "matching_rule": "exact_rgb",
            "ignore_transparent": True,
            "idempotency_key": "sep-run-1",
        },
    )
    assert sep_start.status_code == 202, sep_start.text
    run_id = sep_start.json()["id"]

    # Re-submitting same idempotency key returns identical run cleanly
    sep_dup = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id, "idempotency_key": "sep-run-1"},
    )
    assert sep_dup.json()["id"] == run_id

    state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    assert state["latest_run"]["status"] == "succeeded"
    assert state["latest_run"]["progress_percent"] == 100
    sep_set1 = state["active_separation_set"]
    assert sep_set1 is not None
    assert sep_set1["canvas_width"] == 40
    assert sep_set1["canvas_height"] == 20
    assert sep_set1["origin_x"] == 0
    assert sep_set1["origin_y"] == 0
    assert sep_set1["plate_count"] == 2
    assert len(sep_set1["plates"]) == 2

    p1 = sep_set1["plates"][0]
    p2 = sep_set1["plates"][1]
    assert p2["canvas_width"] == p1["canvas_width"]
    assert p2["canvas_height"] == p1["canvas_height"]
    assert p2["origin_x"] == 0 and p2["origin_y"] == 0
    assert p1["swatch_metadata_json"]["algorithm_version"] == SEPARATION_ALGORITHM_VERSION
    assert p1["swatch_metadata_json"]["source_revision_id"] == sep_set1["revision_id"]
    assert p1["swatch_metadata_json"]["source_checksum_sha256"] == expected_sha

    # Stream private composite + raw binary plate mask PNGs & check dimensions
    comp_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}/composite"
    )
    assert comp_resp.status_code == 200
    with Image.open(io.BytesIO(comp_resp.content)) as cim:
        assert cim.size == (40, 20)

    mask_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}"
        f"/plates/{p1['id']}/mask?preview_mode=mask"
    )
    assert mask_resp.status_code == 200
    with Image.open(io.BytesIO(mask_resp.content)) as mim:
        assert mim.size == (40, 20)
        assert mim.mode == "L"

    tinted_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}"
        f"/plates/{p1['id']}/mask?preview_mode=tinted"
    )
    assert tinted_resp.status_code == 200
    with Image.open(io.BytesIO(tinted_resp.content)) as tim:
        assert tim.size == (40, 20)
        assert tim.mode == "RGBA"

    # Toggle visibility of plate 1 -> composite reconstructs dynamically with transparent row area
    hide_resp = client.patch(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}/plates/{p1['id']}",
        json={"is_visible": False},
    )
    assert hide_resp.status_code == 200
    assert hide_resp.json()["visible_plate_count"] == 1
    comp2_resp = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}/composite"
    )
    with Image.open(io.BytesIO(comp2_resp.content)) as c2:
        rgba = c2.convert("RGBA")
        # Top row was Navy (p1) -> now transparent after hiding p1
        assert rgba.getpixel((5, 2))[3] == 0
        # Gold row (p2) stays visible
        assert rgba.getpixel((5, 12))[3] == 255

    # Generate a second separation run -> allocates NEW Revision and preserves sep_set1 untouched
    sep_start2 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id, "matching_rule": "nearest_cielab"},
    )
    assert sep_start2.status_code == 202
    state2 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    assert len(state2["separation_sets"]) == 2
    sep_set2 = state2["active_separation_set"]
    assert sep_set2["id"] != sep_set1["id"]
    assert sep_set2["revision_id"] != sep_set1["revision_id"]
    assert sep_set2["revision_number"] > sep_set1["revision_number"]

    # Previous revision set 1 stays inspectable and unmodified (p1 still hidden, p2 visible)
    old_set = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set1['id']}"
    ).json()
    assert old_set["plates"][0]["is_visible"] is False

    # Viewer can read/view generated plates & masks, but cannot toggle visibility
    _login(client, "viewer@sep.test")
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set2['id']}"
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set2['id']}"
            f"/plates/{sep_set2['plates'][0]['id']}",
            json={"is_visible": False},
        ).status_code
        == 403
    )

    # Outsider cross-org isolation -> 404
    _login(client, "outsider@rival.test")
    assert (
        client.get(f"/api/v1/organizations/{org2_id}/jobs/{job_id}/separations").status_code == 404
    )
    assert (
        client.get(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/separation-sets/{sep_set2['id']}/composite"
        ).status_code
        == 404
    )

    # Confirm private storage contains masks & source image byte-for-bit untouched
    orig_files = list(storage.root_dir.glob(f"organizations/{org_id}/jobs/{job_id}/originals/*"))
    derived_files = list(storage.root_dir.glob(f"organizations/{org_id}/jobs/{job_id}/derived/*"))
    assert len(orig_files) == 1
    assert hashlib.sha256(orig_files[0].read_bytes()).hexdigest() == expected_sha
    assert len(derived_files) >= 5

    # Replacing source artwork invalidates old palette against new checksum cleanly
    new_png = Image.new("RGBA", (24, 24), (200, 40, 40, 255))
    new_buf = io.BytesIO()
    new_png.save(new_buf, format="PNG")
    _login(client, "prepress@sep.test")
    rep_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("replacement.png", new_buf.getvalue(), "image/png")},
    )
    assert rep_resp.status_code == 201
    mismatch = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "PALETTE_ARTWORK_MISMATCH"


def test_phase8_separation_cancellation_and_retry_recovery(sep_env: dict[str, Any]) -> None:
    """
    Verify queued separation cancellation leaves zero partial sets and retry completes cleanly.
    """
    app: FastAPI = sep_env["app"]
    client: TestClient = sep_env["client"]
    org_id: str = sep_env["org1_id"]

    held_dispatcher = _QueuedTaskDispatcher(hold_separation=True)
    app.dependency_overrides[get_task_dispatcher] = lambda: held_dispatcher
    try:
        _login(client, "prepress@sep.test")
        job_id, asset_id, _ = _setup_job_and_artwork(client, org_id, "Cancel Retry Silk")

        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact", "source_asset_id": asset_id},
        )
        pal_id = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
            "latest_palette"
        ]["id"]
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
            json={"is_confirmed": True},
        )

        # Start separation (held in queued state by dispatcher)
        start_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
            json={"palette_id": pal_id},
        )
        assert start_resp.status_code == 202
        run_id = start_resp.json()["id"]
        assert start_resp.json()["status"] == "queued"

        # Cancel the queued run cleanly
        cancel_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations/runs/{run_id}/cancel"
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        # Even if delayed worker wakes up afterwards, cancelled status aborts cleanly without sets
        held_dispatcher.run_next()
        after_cancel = client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
        ).json()
        assert after_cancel["latest_run"]["status"] == "cancelled"
        assert after_cancel["active_separation_set"] is None

        # Retry now succeeds cleanly and creates SeparationSet with 3 plates
        held_dispatcher.hold_separation = False
        retry_resp = client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations/runs/{run_id}/retry"
        )
        assert retry_resp.status_code == 200
        assert retry_resp.json()["retry_count"] == 1
        assert retry_resp.json()["status"] == "succeeded"

        final_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
        assert final_state["active_separation_set"]["plate_count"] == 3
        assert final_state["active_separation_set"]["validation_summary"]["is_valid"] is True
        assert (
            final_state["active_separation_set"]["validation_summary"]["missing_opaque_pixels"]
            == 0
        )
    finally:
        app.dependency_overrides.pop(get_task_dispatcher, None)


def test_quantized_separation_defaults_binary_screens_and_persists_speckle_cleanup(
    sep_env: dict[str, Any],
) -> None:
    """Runs default to 1-bit rotary screens + 4px min feature, and persist overrides."""
    client: TestClient = sep_env["client"]
    org_id: str = sep_env["org1_id"]

    _login(client, "prepress@sep.test")
    # Build smooth gradient artwork (>256 unique colours -> quantized palette)
    grad = Image.new("RGBA", (32, 32))
    for y in range(32):
        for x in range(32):
            r = int(24 + (x / 31.0) * 160)
            g = int(54 + (y / 31.0) * 100)
            b = int(111 - (x / 31.0) * 25)
            grad.putpixel((x, y), (r, g, b, 255))
    buf = io.BytesIO()
    grad.save(buf, format="PNG")

    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Soft Alpha Gradient Silk"},
    ).json()
    job_id = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj['id']}/jobs",
        json={"name": "Gradient Scarf"},
    ).json()["id"]
    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("gradient.png", buf.getvalue(), "image/png")},
    )
    assert up.status_code == 201
    asset_id = up.json()["source_asset"]["id"]

    ana = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "quantized", "target_colour_count": 4, "source_asset_id": asset_id},
    )
    assert ana.status_code == 202
    pal_id = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]["id"]
    client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal_id}",
        json={"is_confirmed": True},
    )

    # Check separation state exposes confirmed_palette_analysis_mode & speckle cleanup config
    pre_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    assert pre_state["confirmed_palette_analysis_mode"] == "quantized"
    assert pre_state["config"]["supported_mask_representations"] == ["binary", "grayscale"]
    assert pre_state["config"]["supported_min_speckle_px"] == [0, 2, 4, 8, 16]
    assert pre_state["config"]["default_min_speckle_px"] == 4
    assert pre_state["config"]["supported_mask_representation"] == "binary"

    # Omit mask_representation and min_speckle_px -> 1-bit screens + 4px minimum feature
    r_auto = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id},
    )
    assert r_auto.status_code == 202
    st_auto = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    sep_auto = st_auto["active_separation_set"]
    assert sep_auto["mask_representation"] == "binary"
    assert sep_auto["settings_json"]["min_speckle_px"] == 4

    # Explicit grayscale (soft-edge preview) + 2px override persists cleanly
    r_soft = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id, "mask_representation": "grayscale", "min_speckle_px": 2},
    )
    assert r_soft.status_code == 202
    st_soft = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    sep_soft = st_soft["active_separation_set"]
    assert sep_soft["mask_representation"] == "grayscale"
    assert sep_soft["settings_json"]["min_speckle_px"] == 2

    # Out-of-bounds min_speckle_px returns 422 cleanly
    bad = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"palette_id": pal_id, "min_speckle_px": 99},
    )
    assert bad.status_code == 422

    # exact_rgb normalizes effective mask_representation=binary & min_speckle_px=0 cleanly
    r_exact = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={
            "palette_id": pal_id,
            "matching_rule": "exact_rgb",
            "mask_representation": "grayscale",
            "min_speckle_px": 4,
            "tolerance_delta_e": None,
        },
    )
    assert r_exact.status_code == 202
    r_exact_body = r_exact.json()
    assert r_exact_body["settings_json"]["mask_representation"] == "binary"
    assert r_exact_body["settings_json"]["min_speckle_px"] == 0
