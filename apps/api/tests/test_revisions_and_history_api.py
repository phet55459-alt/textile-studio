"""Integration tests for Phase 12 revision lineage, immutability, restore, activity, and RBAC."""

import io
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import AuditAction, AuthProvider, MembershipStatus, OrgRole, RevisionStatus
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import Base, Organization, OrganizationMembership, Revision, User
from app.services.storage.backend import LocalStorageBackend


def _make_png_bytes(
    top_rgba: tuple[int, int, int, int], width: int = 24, height: int = 16
) -> bytes:
    img = Image.new("RGBA", (width, height))
    for y in range(height):
        for x in range(width):
            if y < height // 2:
                img.putpixel((x, y), top_rgba)
            elif y < (height * 3) // 4:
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


def _login(app: FastAPI, email: str, password: str) -> tuple[TestClient, str]:
    client = TestClient(app)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    csrf = client.cookies.get("ts_csrf")
    assert csrf is not None
    return client, csrf


@pytest.fixture()
def rev_env(
    tmp_path: Path,
) -> Generator[
    tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], LocalStorageBackend],
    None,
    None,
]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase12_test.db"
    storage_dir = tmp_path / "private_storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)

    password = "Phase12Password!"
    pw_hash = hash_password(password)
    with sf() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Atelier Alpha", slug="atelier-alpha")
        org_b = Organization(name="Atelier Beta", slug="atelier-beta")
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

    yield app, sf, password, {"a": org_a, "b": org_b}, storage

    engine.dispose()
    get_rate_limiter().reset()


def test_phase12_sequential_revision_history_metadata_and_immutability(
    rev_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], LocalStorageBackend
    ],
) -> None:
    app, sf, password, orgs, _ = rev_env
    org_id = str(orgs["a"].id)
    client, csrf = _login(app, "prepress@alpha.test", password)

    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Lineage Silk Project"},
        headers={"X-CSRF-Token": csrf},
    )
    assert proj.status_code == 201
    proj_id = proj.json()["id"]

    job = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
        json={"name": "Medallion Motif"},
        headers={"X-CSRF-Token": csrf},
    )
    assert job.status_code == 201
    job_id = job.json()["id"]

    # Rev 1: initial job revision
    state1 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").json()
    assert [r["revision_number"] for r in state1["revisions"]] == [1]
    assert state1["revisions"][0]["change_type"] == "job_created"
    assert state1["revisions"][0]["is_current"] is True
    assert state1["revisions"][0]["is_latest"] is True
    assert state1["revisions"][0]["created_by"]["email"] == "prepress@alpha.test"

    # Rev 2: initial upload
    up1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("motif_v1.png", _make_png_bytes((24, 54, 111, 255)), "image/png")},
        headers={"X-CSRF-Token": csrf},
    )
    assert up1.status_code == 201
    asset1_id = up1.json()["source_asset"]["id"]

    # Rev 3: replacement artwork preserves Rev 2 asset reference & checksum intact
    up2 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("motif_v2.png", _make_png_bytes((150, 32, 48, 255)), "image/png")},
        headers={"X-CSRF-Token": csrf},
    )
    assert up2.status_code == 201
    asset2_id = up2.json()["source_asset"]["id"]
    assert asset2_id != asset1_id

    state3 = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").json()
    assert [r["revision_number"] for r in state3["revisions"]] == [3, 2, 1]
    rev3, rev2, rev1 = state3["revisions"]
    assert rev3["change_type"] == "artwork_replaced"
    assert rev3["source_asset_id"] == asset2_id
    assert rev3["source_filename"] == "motif_v2.png"
    assert rev3["is_current"] is True
    assert rev2["change_type"] == "artwork_uploaded"
    assert rev2["source_asset_id"] == asset1_id
    assert rev2["source_filename"] == "motif_v1.png"
    assert rev2["source_checksum_sha256"] != rev3["source_checksum_sha256"]
    assert rev2["is_current"] is False
    assert rev1["source_asset_id"] is None

    # Rev 4: colour analysis + confirmed palette creates revision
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

    # Rev 5: separation generation
    sep = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={"matching_rule": "exact_rgb"},
        headers={"X-CSRF-Token": csrf},
    )
    assert sep.status_code == 202
    sep_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    sep_set = sep_state["active_separation_set"]
    sep_set_id = sep_set["id"]
    rev5_id = sep_set["revision_id"]

    # Rev 6 draft: erase edit creates uncommitted working draft (not restorable!)
    first_plate = sep_set["plates"][0]
    brush = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set_id}/edits",
        json={
            "plate_id": first_plate["id"],
            "operation_type": "erase",
            "parameters": {"points": [[1, 1]], "size": 3},
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert brush.status_code == 200
    draft_sep_set_id = brush.json()["separation_set"]["id"]
    rev6_id = brush.json()["separation_set"]["revision_id"]
    assert rev6_id != rev5_id

    draft_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").json()
    assert draft_state["has_working_draft"] is True
    assert draft_state["latest_revision_id"] == rev5_id
    rev6_item = draft_state["revisions"][0]
    assert rev6_item["id"] == rev6_id
    assert rev6_item["is_working_draft"] is True
    assert rev6_item["has_unsaved_edits"] is True
    assert rev6_item["can_restore"] is False

    # Restoring uncommitted draft must fail with 409
    bad_restore = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev6_id}/restore",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad_restore.status_code == 409
    assert bad_restore.json()["error"]["code"] == "CANNOT_RESTORE_WORKING_DRAFT"

    # Save Rev 6 edits -> finalizes Rev 6 cleanly
    save_edit = client.post(
        (
            f"/api/v1/organizations/{org_id}/jobs/{job_id}"
            f"/separation-sets/{draft_sep_set_id}/save-revision"
        ),
        json={"notes": "Trimmed stray pixel on plate 1"},
        headers={"X-CSRF-Token": csrf},
    )
    assert save_edit.status_code == 200

    # Preflight + Export + Download on Rev 6
    pf = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev6_id}/preflight",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert pf.status_code == 201

    exp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports",
        json={
            "revision_id": rev6_id,
            "export_format": "zip_bundle",
            "preflight_report_id": pf.json()["id"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert exp.status_code == 202
    exp_id = exp.json()["id"]

    link = client.post(
        f"/api/v1/organizations/{org_id}/exports/{exp_id}/download-link",
        headers={"X-CSRF-Token": csrf},
    )
    assert link.status_code == 200
    dl = client.get(link.json()["download_url"])
    assert dl.status_code == 200

    # Inspect Rev 6 detail
    detail6 = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev6_id}"
    )
    assert detail6.status_code == 200
    d6 = detail6.json()
    assert d6["revision"]["revision_number"] == 6
    assert d6["revision"]["change_type"] == "plate_edits_saved"
    assert d6["revision"]["is_working_draft"] is False
    assert d6["revision"]["preflight_count"] == 1
    assert d6["revision"]["latest_preflight_status"] == "pass"
    assert d6["revision"]["export_count"] == 1
    assert d6["revision"]["latest_export_format"] == "zip_bundle"
    assert d6["revision"]["latest_export_status"] == "succeeded"
    assert d6["source_asset"]["id"] == asset2_id
    assert d6["palette"]["colour_count"] == 3
    assert len(d6["plates"]) == 3
    assert len(d6["edit_operations"]) == 1

    # Verify activity events capture preflight_run + export_created + export_downloaded
    activity = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/activity").json()
    actions = {ev["action"] for ev in activity}
    assert AuditAction.PREFLIGHT_RUN.value in actions
    assert AuditAction.EXPORT_CREATED.value in actions
    assert AuditAction.EXPORT_DOWNLOADED.value in actions
    assert AuditAction.REVISION_SAVED.value in actions

    # Approve/lock Rev 6 directly in DB and confirm locked flags expose accurately
    with sf() as s:
        row6 = s.scalar(select(Revision).where(Revision.id == uuid.UUID(rev6_id)))
        assert row6 is not None
        row6.status = RevisionStatus.APPROVED
        row6.is_locked = True
        s.commit()

    locked_detail = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev6_id}"
    ).json()
    assert locked_detail["revision"]["status"] == "approved"
    assert locked_detail["revision"]["is_locked"] is True


def test_phase12_non_destructive_restore_preserves_later_history_and_rbac(
    rev_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], LocalStorageBackend
    ],
) -> None:
    app, _, password, orgs, _ = rev_env
    org_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)
    client, csrf = _login(app, "prepress@alpha.test", password)
    viewer_client, viewer_csrf = _login(app, "viewer@alpha.test", password)
    other_client, other_csrf = _login(app, "owner@beta.test", password)

    proj_id = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Restore Lineage Project"},
        headers={"X-CSRF-Token": csrf},
    ).json()["id"]
    job_id = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
        json={"name": "Brocade Repeat"},
        headers={"X-CSRF-Token": csrf},
    ).json()["id"]

    # Rev 2: source v1
    up1 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("brocade_v1.png", _make_png_bytes((24, 54, 111, 255)), "image/png")},
        headers={"X-CSRF-Token": csrf},
    ).json()
    asset1_id = up1["source_asset"]["id"]

    # Rev 3: source v2 replacement
    up2 = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork?replace=true",
        files={"file": ("brocade_v2.png", _make_png_bytes((150, 32, 48, 255)), "image/png")},
        headers={"X-CSRF-Token": csrf},
    ).json()
    asset2_id = up2["source_asset"]["id"]

    # Rev 4: confirm palette; Rev 5: separate v2
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
            json={"mode": "exact"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 202
    )
    palette_id = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()[
        "latest_palette"
    ]["id"]
    assert (
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{palette_id}",
            json={"is_confirmed": True},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
            json={"matching_rule": "exact_rgb"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 202
    )

    state_before = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").json()
    by_num = {r["revision_number"]: r for r in state_before["revisions"]}
    rev2_id = by_num[2]["id"]
    rev5_id = by_num[5]["id"]
    rev5_sep_id = by_num[5]["separation_set_id"]

    # Save an edit on Rev 5 so Rev 6 is an explicit later revision in history
    first_plate_id = client.get(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations"
    ).json()["active_separation_set"]["plates"][0]["id"]
    rename_resp = client.patch(
        (
            f"/api/v1/organizations/{org_id}/jobs/{job_id}"
            f"/separation-sets/{rev5_sep_id}/plates/{first_plate_id}"
        ),
        json={"name": "Custom Renamed Plate"},
        headers={"X-CSRF-Token": csrf},
    )
    assert rename_resp.status_code == 200

    brush_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{rev5_sep_id}/edits",
        json={
            "plate_id": first_plate_id,
            "operation_type": "erase",
            "parameters": {"points": [[0, 0]], "size": 3},
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert brush_resp.status_code == 200
    draft_sep_id = brush_resp.json()["separation_set"]["id"]
    assert (
        client.post(
            (
                f"/api/v1/organizations/{org_id}/jobs/{job_id}"
                f"/separation-sets/{draft_sep_id}/save-revision"
            ),
            json={"notes": "Later plate edit"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 200
    )

    # Restore Rev 5 non-destructively -> creates Rev 7 without deleting Rev 6!
    restore_resp = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev5_id}/restore",
        json={"notes": "Roll back to clean separation"},
        headers={"X-CSRF-Token": csrf},
    )
    assert restore_resp.status_code == 201
    restored = restore_resp.json()
    assert restored["source_revision_id"] == rev5_id
    assert restored["source_revision_number"] == 5
    assert restored["restored_revision"]["revision_number"] == 7
    assert restored["restored_revision"]["parent_revision_id"] == rev5_id
    assert restored["restored_revision"]["change_type"] == "revision_restored"
    assert restored["restored_revision"]["is_current"] is True
    assert restored["restored_revision"]["is_latest"] is True
    assert restored["restored_revision"]["separation_set_id"] != rev5_sep_id

    revs_after = restored["revisions_state"]["revisions"]
    assert [r["revision_number"] for r in revs_after] == [7, 6, 5, 4, 3, 2, 1]
    rev6_after = next(r for r in revs_after if r["revision_number"] == 6)
    assert rev6_after["change_type"] == "plate_edits_saved"
    assert rev6_after["edit_operation_count"] == 1
    assert rev6_after["is_current"] is False
    assert rev6_after["is_latest"] is False

    # Active separation set switched to Rev 7 cleanly
    sep_after = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    assert sep_after["active_separation_set"]["revision_id"] == restored["restored_revision"]["id"]
    assert len(sep_after["active_separation_set"]["plates"]) == 3

    # Restoring artwork-only Rev 2 re-activates source_asset v1 -> Rev 8, keeping Rev 1..7 intact
    restore_art = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev2_id}/restore",
        json={"notes": "Switch back to motif v1"},
        headers={"X-CSRF-Token": csrf},
    )
    assert restore_art.status_code == 201
    assert restore_art.json()["restored_revision"]["revision_number"] == 8
    job_now = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}").json()
    assert job_now["source_asset"]["id"] == asset1_id
    assert asset2_id != asset1_id

    # Activity feed has revision_restored trace
    acts = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/activity").json()
    assert any(ev["action"] == AuditAction.REVISION_RESTORED.value for ev in acts)

    # RBAC: Viewer can inspect but cannot restore
    assert (
        viewer_client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").status_code
        == 200
    )
    assert (
        viewer_client.get(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev5_id}"
        ).status_code
        == 200
    )
    assert (
        viewer_client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev5_id}/restore",
            json={},
            headers={"X-CSRF-Token": viewer_csrf},
        ).status_code
        == 403
    )

    # Cross-tenant isolation: Org B owner cannot read or restore Org A revisions
    assert (
        other_client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions").status_code
        in (403, 404)
    )
    assert (
        other_client.get(f"/api/v1/organizations/{org_b_id}/jobs/{job_id}/revisions").status_code
        == 404
    )
    assert (
        other_client.post(
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{rev5_id}/restore",
            json={},
            headers={"X-CSRF-Token": other_csrf},
        ).status_code
        in (403, 404)
    )
