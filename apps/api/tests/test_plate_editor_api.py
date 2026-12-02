"""Integration tests for Phase 9 plate viewer & editor API, undo/redo, revisions & RBAC."""

import base64
import hashlib
import io
from collections.abc import Generator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pyvips  # type: ignore[import-untyped]
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.enums import AuthProvider, MembershipStatus, OrgRole
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import Base, Organization, OrganizationMembership, User
from app.services.storage.backend import LocalStorageBackend


def _make_bicolor_with_hole_png_bytes() -> bytes:
    """
    40x24 RGBA PNG:
    - Top band (y < 12): Navy (#18366F) with an enclosed transparent/background hole?
      Wait: top band (y < 12) has Navy (#18366F), plus a Gold (#B89A58) closed rectangle border
      inside y=[2..10], x=[16..26] surrounding an empty-for-gold / navy interior [4..8, 18..24].
    - Bottom band (y >= 12): Gold (#B89A58).
    """
    img = Image.new("RGBA", (40, 24))
    for y in range(24):
        for x in range(40):
            if 2 <= y <= 10 and 16 <= x <= 26 and not (4 <= y <= 8 and 18 <= x <= 24):
                img.putpixel((x, y), (184, 154, 88, 255))
            elif y < 12:
                img.putpixel((x, y), (24, 54, 111, 255))
            else:
                img.putpixel((x, y), (184, 154, 88, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _decode_mask_bytes(png_bytes: bytes, w: int = 40, h: int = 24) -> np.ndarray:
    vimg = pyvips.Image.new_from_buffer(png_bytes, "")
    assert (vimg.width, vimg.height) == (w, h)
    arr = np.asarray(vimg.cast("uchar").numpy(), dtype=np.uint8).reshape(h, w)
    assert set(np.unique(arr).tolist()).issubset({0, 255})
    return arr > 0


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


def _build_env(root_dir: Path, *, enable_sensitive: bool = False) -> dict[str, Any]:
    get_rate_limiter().reset()
    root_dir.mkdir(parents=True, exist_ok=True)
    db_file = root_dir / "phase9_editor.db"
    storage_dir = root_dir / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    test_settings = Settings(
        app_env="test",
        auth_provider="local",
        auth_secret="phase9-editor-test-secret-with-safe-length-32",
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
        analysis_max_exact_colours=24,
        enable_production_sensitive_plate_ops=enable_sensitive,
        edit_snapshot_interval=3,
    )

    with session_factory() as session:
        org1 = Organization(name="Editor Atelier", slug="editor-atelier")
        org2 = Organization(name="Outside Atelier", slug="outside-atelier")
        session.add_all([org1, org2])
        session.flush()

        pw = hash_password("TestPass123!")
        _create_member(
            session,
            org=org1,
            email="prepress@edit.test",
            full_name="Prepress Editor",
            role_key=OrgRole.PREPRESS_OPERATOR,
            password_hash=pw,
        )
        _create_member(
            session,
            org=org1,
            email="viewer@edit.test",
            full_name="Viewer ReadOnly",
            role_key=OrgRole.VIEWER,
            password_hash=pw,
        )
        _create_member(
            session,
            org=org2,
            email="outsider@outside.test",
            full_name="Outsider Admin",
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
    client = TestClient(app)
    return {
        "app": app,
        "client": client,
        "engine": engine,
        "settings": test_settings,
        "storage": LocalStorageBackend(storage_dir),
        **ids,
    }


@pytest.fixture
def editor_env(tmp_path: Path) -> Generator[dict[str, Any], None, None]:
    env = _build_env(tmp_path / "std", enable_sensitive=False)
    try:
        with env["client"]:
            yield env
    finally:
        env["app"].dependency_overrides.clear()
        env["engine"].dispose()


@pytest.fixture
def sensitive_editor_env(tmp_path: Path) -> Generator[dict[str, Any], None, None]:
    env = _build_env(tmp_path / "sensitive", enable_sensitive=True)
    try:
        with env["client"]:
            yield env
    finally:
        env["app"].dependency_overrides.clear()
        env["engine"].dispose()


def _login(client: TestClient, email: str) -> None:
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": "TestPass123!"})
    assert resp.status_code == 200, resp.text
    client.headers["X-CSRF-Token"] = client.cookies["ts_csrf"]


def _bootstrap_baseline_separation(
    client: TestClient, org_id: str, name: str = "Heritage Stripe"
) -> tuple[str, str, dict[str, Any]]:
    proj = client.post(f"/api/v1/organizations/{org_id}/projects", json={"name": "P9 Proj"})
    assert proj.status_code == 201
    job = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj.json()['id']}/jobs",
        json={"name": name, "workflow_type": "colour_layers"},
    )
    assert job.status_code == 201
    job_id = job.json()["id"]

    png_bytes = _make_bicolor_with_hole_png_bytes()
    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("bicolor.png", png_bytes, "image/png")},
    )
    assert up.status_code == 201

    run = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={"mode": "exact"},
    )
    assert run.status_code == 202
    pal = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]
    conf = client.patch(
        f"/api/v1/organizations/{org_id}/palettes/{pal['id']}",
        json={"is_confirmed": True},
    )
    assert conf.status_code == 200, conf.text

    sep = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"matching_rule": "exact_rgb"},
    )
    assert sep.status_code == 202
    state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    return job_id, hashlib.sha256(png_bytes).hexdigest(), state["active_separation_set"]


def test_phase9_edit_fork_undo_redo_save_and_baseline_immutability(
    editor_env: dict[str, Any],
) -> None:
    client: TestClient = editor_env["client"]
    org_id: str = editor_env["org1_id"]
    _login(client, "prepress@edit.test")

    job_id, _, base_set = _bootstrap_baseline_separation(client, org_id)
    base_id = base_set["id"]
    assert base_set["is_baseline"] is True
    assert base_set["has_unsaved_edits"] is False

    navy_plate = next(p for p in base_set["plates"] if p["colour_hex"].upper() == "#18366F")
    gold_plate = next(p for p in base_set["plates"] if p["colour_hex"].upper() == "#B89A58")

    # Capture immutable baseline mask bytes before edits
    orig_navy_png = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/plates/{navy_plate['id']}/mask"
    ).content
    orig_gold_png = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/plates/{gold_plate['id']}/mask"
    ).content

    # Connected-region selection inside Navy hole island vs Gold border
    sel_hit = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/select-region",
        json={"plate_id": navy_plate["id"], "seed_x": 20, "seed_y": 6, "connectivity": 8},
    )
    assert sel_hit.status_code == 200
    assert sel_hit.json()["matched"] is True
    assert sel_hit.json()["pixel_count"] == (5 * 7)
    assert len(base64.b64decode(sel_hit.json()["preview_png_base64"])) > 50

    sel_miss = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/select-region",
        json={"plate_id": navy_plate["id"], "seed_x": 16, "seed_y": 2, "connectivity": 8},
    )
    assert sel_miss.status_code == 200
    assert sel_miss.json()["matched"] is False

    # Op #1: Brush stroke on Gold plate (auto-forks Rev #2 working draft cleanly)
    op1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/edits",
        json={
            "plate_id": gold_plate["id"],
            "operation_type": "brush",
            "parameters": {"size": 3, "points": [[5, 3], [10, 3]]},
        },
    )
    assert op1.status_code == 200, op1.text
    h1 = op1.json()
    draft_id = h1["separation_set"]["id"]
    assert draft_id != base_id
    assert h1["is_working_draft"] is True
    assert h1["has_unsaved_edits"] is True
    assert h1["unsaved_edit_count"] == 1
    assert h1["can_undo"] is True
    assert h1["can_redo"] is False

    draft_gold = next(
        p for p in h1["separation_set"]["plates"] if p["colour_hex"].upper() == "#B89A58"
    )
    draft_navy = next(
        p for p in h1["separation_set"]["plates"] if p["colour_hex"].upper() == "#18366F"
    )
    mask_after_op1 = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_gold['id']}/mask"
    ).content
    assert _decode_mask_bytes(mask_after_op1)[3, 7]

    # Op #2: Erase middle of that stroke
    op2 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits",
        json={
            "plate_id": draft_gold["id"],
            "operation_type": "erase",
            "parameters": {"size": 3, "points": [[7, 3], [8, 3]]},
        },
    )
    assert op2.status_code == 200
    mask_after_op2 = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_gold['id']}/mask"
    ).content
    assert not _decode_mask_bytes(mask_after_op2)[3, 7]

    # Op #3: Reassign inner Navy box island (20, 6) to Gold plate
    op3 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits",
        json={
            "plate_id": draft_navy["id"],
            "operation_type": "recolour_region",
            "parameters": {
                "source_plate_id": draft_navy["id"],
                "target_plate_id": draft_gold["id"],
                "seed_x": 20,
                "seed_y": 6,
                "connectivity": 8,
            },
        },
    )
    assert op3.status_code == 200
    gold_after_op3 = _decode_mask_bytes(
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_gold['id']}/mask"
        ).content
    )
    navy_after_op3 = _decode_mask_bytes(
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_navy['id']}/mask"
        ).content
    )
    assert gold_after_op3[6, 20]
    assert not navy_after_op3[6, 20]

    # Undo Op #3 -> restores exact op2 state
    undo1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits/undo"
    )
    assert undo1.status_code == 200
    u1_data = undo1.json()
    assert u1_data["can_undo"] is True
    assert u1_data["can_redo"] is True
    assert u1_data["active_sequence_number"] == 2
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_gold['id']}/mask"
        ).content
        == mask_after_op2
    )

    # Redo Op #3 -> restores exact pixel equality with op3
    redo1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits/redo"
    )
    assert redo1.status_code == 200
    assert redo1.json()["active_sequence_number"] == 3
    gold_after_redo = _decode_mask_bytes(
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/plates/{draft_gold['id']}/mask"
        ).content
    )
    assert np.array_equal(gold_after_redo, gold_after_op3)

    # Reload persists authoritative history & active working draft
    reloaded = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    assert reloaded["active_separation_set"]["id"] == draft_id
    assert reloaded["active_separation_set"]["has_unsaved_edits"] is True
    reloaded_hist = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits"
    ).json()
    assert len(reloaded_hist["operations"]) == 3

    # Generated baseline Rev #1 stayed 100% untouched byte-for-byte
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/plates/{navy_plate['id']}/mask"
        ).content
        == orig_navy_png
    )
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/plates/{gold_plate['id']}/mask"
        ).content
        == orig_gold_png
    )

    # Save edits as committed Rev #2 cleanly
    saved = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/save-revision",
        json={"notes": "Closed inside box and cleaned stripe"},
    )
    assert saved.status_code == 200
    sdata = saved.json()
    assert sdata["has_unsaved_edits"] is False
    assert sdata["is_working_draft"] is False
    assert len(sdata["operations"]) == 3

    # Editing saved Rev #2 forks Rev #3 so Rev #2 remains preserved
    op_rev3 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits",
        json={
            "plate_id": draft_gold["id"],
            "operation_type": "update_swatch",
            "parameters": {"name": "Rich Gold", "colour_hex": "#C8A44D"},
        },
    )
    assert op_rev3.status_code == 200
    assert op_rev3.json()["separation_set"]["id"] != draft_id
    assert op_rev3.json()["separation_set"]["revision_number"] == base_set["revision_number"] + 2


def test_phase9_merge_split_discard_rbac_and_production_gate(
    editor_env: dict[str, Any],
    sensitive_editor_env: dict[str, Any],
) -> None:
    client: TestClient = editor_env["client"]
    org_id: str = editor_env["org1_id"]
    org2_id: str = editor_env["org2_id"]
    _login(client, "prepress@edit.test")

    job_id, _, base_set = _bootstrap_baseline_separation(client, org_id)
    base_id = base_set["id"]
    navy = next(p for p in base_set["plates"] if p["colour_hex"].upper() == "#18366F")
    gold = next(p for p in base_set["plates"] if p["colour_hex"].upper() == "#B89A58")

    # 1. Production-sensitive morphology blocked cleanly when gate flag is false
    blocked_prev = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/morphology-preview",
        json={"plate_id": navy["id"], "operation": "dilate", "radius_px": 1},
    )
    assert blocked_prev.status_code == 409
    assert blocked_prev.json()["error"]["code"] == "PRODUCTION_SENSITIVE_OP_DISABLED"

    blocked_apply = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/edits",
        json={
            "plate_id": navy["id"],
            "operation_type": "morphology",
            "parameters": {"operation": "dilate", "radius_px": 1},
        },
    )
    assert blocked_apply.status_code == 409
    assert blocked_apply.json()["error"]["code"] == "PRODUCTION_SENSITIVE_OP_DISABLED"

    # 2. Failed invalid edit does not corrupt history or create dirty state
    invalid_edit = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/edits",
        json={
            "plate_id": navy["id"],
            "operation_type": "brush",
            "parameters": {"size": 999, "points": [[5, 5]]},
        },
    )
    assert invalid_edit.status_code == 400
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/edits"
        ).json()["operations"]
        == []
    )

    # 3. Merge both plates -> draft has 1 plate; Undo restores both plates intact!
    merged = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{base_id}/edits",
        json={
            "plate_id": gold["id"],
            "operation_type": "merge_plates",
            "parameters": {"source_plate_id": navy["id"], "target_plate_id": gold["id"]},
        },
    )
    assert merged.status_code == 200
    mdata = merged.json()
    draft_id = mdata["separation_set"]["id"]
    assert mdata["separation_set"]["plate_count"] == 1

    undone_merge = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits/undo"
    )
    assert undone_merge.status_code == 200
    assert undone_merge.json()["separation_set"]["plate_count"] == 2

    # 4. Split Navy's enclosed inner island into 3rd plate
    draft_navy = next(
        p
        for p in undone_merge.json()["separation_set"]["plates"]
        if p["colour_hex"].upper() == "#18366F"
    )
    split_res = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits",
        json={
            "plate_id": draft_navy["id"],
            "operation_type": "split_plate",
            "parameters": {
                "split_mode": "stray_islands",
                "new_plate_name": "Inner Window",
                "new_colour_hex": "#2A7B6F",
            },
        },
    )
    assert split_res.status_code == 200
    assert split_res.json()["separation_set"]["plate_count"] == 3

    # 5. Viewer RBAC & Cross-org tenant isolation
    _login(client, "viewer@edit.test")
    assert (
        client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits"
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/edits",
            json={
                "plate_id": draft_navy["id"],
                "operation_type": "rename_plate",
                "parameters": {"name": "Blocked"},
            },
        ).status_code
        == 403
    )

    _login(client, "outsider@outside.test")
    assert (
        client.get(
            f"/api/v1/organizations/{org2_id}/jobs/{job_id}/separation-sets/{draft_id}/edits"
        ).status_code
        == 404
    )

    # 6. Prepress discards uncommitted draft cleanly -> reverts active set to Rev #1
    _login(client, "prepress@edit.test")
    discarded = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_id}/discard-draft"
    )
    assert discarded.status_code == 200
    assert discarded.json()["active_separation_set"]["id"] == base_id

    # 7. When configuration enables sensitive morphology ops, preview & apply succeed cleanly
    sclient: TestClient = sensitive_editor_env["client"]
    s_org_id: str = sensitive_editor_env["org1_id"]
    _login(sclient, "prepress@edit.test")
    s_job_id, _, s_base_set = _bootstrap_baseline_separation(sclient, s_org_id, name="Sensitive")
    s_navy = next(p for p in s_base_set["plates"] if p["colour_hex"].upper() == "#18366F")
    mprev = sclient.post(
        f"/api/v1/organizations/{s_org_id}/jobs/{s_job_id}/separation-sets/{s_base_set['id']}/morphology-preview",
        json={"plate_id": s_navy["id"], "operation": "dilate", "radius_px": 1},
    )
    assert mprev.status_code == 200
    assert mprev.json()["pixel_count"] > 0

    mapply = sclient.post(
        f"/api/v1/organizations/{s_org_id}/jobs/{s_job_id}/separation-sets/{s_base_set['id']}/edits",
        json={
            "plate_id": s_navy["id"],
            "operation_type": "morphology",
            "parameters": {"operation": "dilate", "radius_px": 1},
        },
    )
    assert mapply.status_code == 200
    assert mapply.json()["operations"][0]["operation_type"] == "morphology"
