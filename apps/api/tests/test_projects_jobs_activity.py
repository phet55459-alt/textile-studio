"""Integration and RBAC tests for Phase 5 projects, jobs, dashboard, activity, and demo seed."""

import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    AssetType,
    AuthProvider,
    JobStatus,
    MembershipStatus,
    OrgRole,
    ProjectStatus,
    WorkflowType,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.seed_demo import seed_demo_projects_and_jobs
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import (
    ArtworkAsset,
    Base,
    Organization,
    OrganizationMembership,
    Revision,
    User,
)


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
    membership = OrganizationMembership(
        organization_id=org.id,
        user_id=user.id,
        role_id=roles[role_key].id,
        status=MembershipStatus.ACTIVE,
    )
    session.add(membership)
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
def workspace_env(
    tmp_path: Path,
) -> Generator[
    tuple[FastAPI, sessionmaker[Session], str, dict[str, Organization], dict[str, User]],
    None,
    None,
]:
    get_rate_limiter().reset()
    db_file = tmp_path / "phase5_test.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    password = "Phase5TestPassword123!"
    pw_hash = hash_password(password)

    with session_factory() as s:
        seed_role_catalog(s)
        org_a = Organization(name="Atelier Alpha", slug="atelier-alpha")
        org_b = Organization(name="Atelier Beta", slug="atelier-beta")
        s.add_all([org_a, org_b])
        s.flush()

        users = {
            "owner_a": _create_member(
                s,
                org=org_a,
                email="owner@alpha.test",
                full_name="Alpha Owner",
                role_key=OrgRole.OWNER_ADMIN,
                password_hash=pw_hash,
            ),
            "designer_a": _create_member(
                s,
                org=org_a,
                email="designer@alpha.test",
                full_name="Alpha Designer",
                role_key=OrgRole.DESIGNER,
                password_hash=pw_hash,
            ),
            "operator_a": _create_member(
                s,
                org=org_a,
                email="operator@alpha.test",
                full_name="Alpha Operator",
                role_key=OrgRole.PREPRESS_OPERATOR,
                password_hash=pw_hash,
            ),
            "reviewer_a": _create_member(
                s,
                org=org_a,
                email="reviewer@alpha.test",
                full_name="Alpha Reviewer",
                role_key=OrgRole.REVIEWER_APPROVER,
                password_hash=pw_hash,
            ),
            "viewer_a": _create_member(
                s,
                org=org_a,
                email="viewer@alpha.test",
                full_name="Alpha Viewer",
                role_key=OrgRole.VIEWER,
                password_hash=pw_hash,
            ),
            "owner_b": _create_member(
                s,
                org=org_b,
                email="owner@beta.test",
                full_name="Beta Owner",
                role_key=OrgRole.OWNER_ADMIN,
                password_hash=pw_hash,
            ),
        }
        s.commit()

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    yield app, session_factory, password, {"a": org_a, "b": org_b}, users

    engine.dispose()
    get_rate_limiter().reset()


def test_project_crud_search_filter_sort_pagination_and_activity(
    workspace_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], dict[str, User]
    ],
) -> None:
    app, _sf, password, orgs, _users = workspace_env
    org_a_id = str(orgs["a"].id)

    designer, d_csrf = _login(app, "designer@alpha.test", password)
    owner, o_csrf = _login(app, "owner@alpha.test", password)
    reviewer, r_csrf = _login(app, "reviewer@alpha.test", password)
    viewer, v_csrf = _login(app, "viewer@alpha.test", password)

    # Initial real dashboard counts are zero (never fabricated)
    dash_empty = designer.get(f"/api/v1/organizations/{org_a_id}/dashboard")
    assert dash_empty.status_code == 200
    assert dash_empty.json()["counts"]["total_projects"] == 0
    assert dash_empty.json()["counts"]["total_jobs"] == 0

    # Viewer and Reviewer cannot create projects
    for client, csrf in ((viewer, v_csrf), (reviewer, r_csrf)):
        denied = client.post(
            f"/api/v1/organizations/{org_a_id}/projects",
            json={"name": "Disallowed"},
            headers={"X-CSRF-Token": csrf},
        )
        assert denied.status_code == 403

    # Designer creates 3 projects and Owner creates 1 archived project
    created_ids: list[str] = []
    for idx, (name, ref, desc) in enumerate(
        [
            ("Alpine Silk Scarves", "REF-101", "Printed square scarves"),
            ("Brocade Evening Cushion", "REF-202", "Gold jacquard textiles"),
            ("Coastal Linen Drapery", "REF-303", "Botanical wide-width linen"),
            ("Dusk Velvet Tapestry", "REF-404", "Heavy upholstery Velvet"),
        ]
    ):
        client, csrf = (owner, o_csrf) if idx == 3 else (designer, d_csrf)
        resp = client.post(
            f"/api/v1/organizations/{org_a_id}/projects",
            json={"name": name, "customer_reference": ref, "description": desc},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 201, resp.text
        created_ids.append(resp.json()["id"])

    # Edit & archive fourth project
    edit_resp = designer.patch(
        f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}",
        json={"description": "Archived seasonal upholstery velvet", "status": "archived"},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["status"] == ProjectStatus.ARCHIVED.value

    # Creating job in an archived project must be blocked with 400 PROJECT_ARCHIVED
    blocked_job = designer.post(
        f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}/jobs",
        json={"name": "Should Fail"},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert blocked_job.status_code == 400
    assert blocked_job.json()["error"]["code"] == "PROJECT_ARCHIVED"

    # Search q + status filter + sorting + pagination
    search_resp = viewer.get(f"/api/v1/organizations/{org_a_id}/projects?q=scarves")
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] == 1
    assert search_resp.json()["items"][0]["name"] == "Alpine Silk Scarves"

    active_page1 = viewer.get(
        f"/api/v1/organizations/{org_a_id}/projects?status=active&sort=name_asc&page=1&page_size=2"
    )
    assert active_page1.status_code == 200
    body1 = active_page1.json()
    assert body1["total"] == 3
    assert body1["total_pages"] == 2
    assert [p["name"] for p in body1["items"]] == [
        "Alpine Silk Scarves",
        "Brocade Evening Cushion",
    ]

    active_page2 = viewer.get(
        f"/api/v1/organizations/{org_a_id}/projects?status=active&sort=name_asc&page=2&page_size=2"
    )
    assert active_page2.status_code == 200
    assert [p["name"] for p in active_page2.json()["items"]] == ["Coastal Linen Drapery"]

    # Restore fourth project and inspect activity timeline
    restore_resp = designer.patch(
        f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}",
        json={"status": "active"},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["status"] == ProjectStatus.ACTIVE.value

    act_resp = viewer.get(f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}/activity")
    assert act_resp.status_code == 200
    actions = [ev["action"] for ev in act_resp.json()]
    assert "project_created" in actions
    assert "project_updated" in actions
    assert "project_archived" in actions
    assert "project_restored" in actions

    # Designer cannot delete project (Owner/Admin only), Owner succeeds
    assert (
        designer.delete(
            f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}",
            headers={"X-CSRF-Token": d_csrf},
        ).status_code
        == 403
    )
    del_resp = owner.delete(
        f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}",
        headers={"X-CSRF-Token": o_csrf},
    )
    assert del_resp.status_code == 200
    assert (
        owner.get(f"/api/v1/organizations/{org_a_id}/projects/{created_ids[3]}").status_code == 404
    )


def test_job_workflow_transitions_assignee_rbac_assets_and_dashboard(
    workspace_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], dict[str, User]
    ],
) -> None:
    app, sf, password, orgs, users = workspace_env
    org_a_id = str(orgs["a"].id)

    owner, o_csrf = _login(app, "owner@alpha.test", password)
    designer, d_csrf = _login(app, "designer@alpha.test", password)
    operator, op_csrf = _login(app, "operator@alpha.test", password)
    reviewer, r_csrf = _login(app, "reviewer@alpha.test", password)
    viewer, v_csrf = _login(app, "viewer@alpha.test", password)

    proj = designer.post(
        f"/api/v1/organizations/{org_a_id}/projects",
        json={"name": "Monsoon Prints", "customer_reference": "MON-26"},
        headers={"X-CSRF-Token": d_csrf},
    ).json()
    project_id = proj["id"]

    # Assignees endpoint lists only active Org A members (never Org B owner)
    assignees = designer.get(f"/api/v1/organizations/{org_a_id}/assignees").json()
    assignee_ids = {a["user_id"] for a in assignees}
    assert str(users["owner_b"].id) not in assignee_ids
    assert str(users["operator_a"].id) in assignee_ids

    # Assigning cross-org member is rejected
    bad_assign = designer.post(
        f"/api/v1/organizations/{org_a_id}/projects/{project_id}/jobs",
        json={
            "name": "Bad Assignee Job",
            "assigned_to_id": str(users["owner_b"].id),
        },
        headers={"X-CSRF-Token": d_csrf},
    )
    assert bad_assign.status_code == 400
    assert bad_assign.json()["error"]["code"] == "INVALID_ASSIGNEE"

    # Designer creates job assigned to Operator
    job_resp = designer.post(
        f"/api/v1/organizations/{org_a_id}/projects/{project_id}/jobs",
        json={
            "name": "Lotus Repeat Master",
            "customer_reference": "LOT-01",
            "workflow_type": WorkflowType.SPOT_CHANNELS.value,
            "notes": "Prepare 12-inch repeat tile.",
            "assigned_to_id": str(users["operator_a"].id),
        },
        headers={"X-CSRF-Token": d_csrf},
    )
    assert job_resp.status_code == 201, job_resp.text
    job = job_resp.json()
    job_id = job["id"]
    assert job["status"] == JobStatus.DRAFT.value
    assert job["current_revision_id"] is not None
    assert job["assigned_to"]["full_name"] == "Alpha Operator"

    # Verify initial Revision(1) persisted
    with sf() as s:
        rev = s.scalar(select(Revision).where(Revision.job_id == uuid.UUID(job_id)))
        assert rev is not None
        assert rev.revision_number == 1

        # Insert an artwork asset record to test ArtworkAssetRead omits storage_key
        asset = ArtworkAsset(
            organization_id=orgs["a"].id,
            job_id=uuid.UUID(job_id),
            asset_type=AssetType.SOURCE_ORIGINAL,
            storage_key="private/internal/org-a/lotus.tif",
            original_filename="lotus_master.tif",
            mime_type="image/tiff",
            file_size_bytes=4096,
            checksum_sha256="c" * 64,
            is_immutable=True,
            created_by_id=users["designer_a"].id,
        )
        s.add(asset)
        s.commit()

    # Invalid transition draft -> approved fails with 400
    invalid_tx = reviewer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"status": "approved"},
        headers={"X-CSRF-Token": r_csrf},
    )
    assert invalid_tx.status_code == 400
    assert invalid_tx.json()["error"]["code"] == "INVALID_STATUS_TRANSITION"

    # Valid workflow: draft -> processing -> needs_review
    assert (
        operator.patch(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
            json={"status": "processing"},
            headers={"X-CSRF-Token": op_csrf},
        ).status_code
        == 200
    )
    assert (
        operator.patch(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
            json={"status": "needs_review"},
            headers={"X-CSRF-Token": op_csrf},
        ).status_code
        == 200
    )

    # Dashboard awaiting review reflects real count = 1
    dash_review = reviewer.get(f"/api/v1/organizations/{org_a_id}/dashboard").json()
    assert dash_review["counts"]["total_projects"] == 1
    assert dash_review["counts"]["total_jobs"] == 1
    assert dash_review["counts"]["jobs_by_status"]["needs_review"] == 1
    assert len(dash_review["awaiting_review_jobs"]) == 1

    # Designer cannot approve a needs_review job (REVIEW_DECIDE required -> 403)
    designer_approve = designer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"status": "approved"},
        headers={"X-CSRF-Token": d_csrf},
    )
    assert designer_approve.status_code == 403

    # Reviewer cannot edit job metadata fields (-> 403), CAN approve status!
    reviewer_edit = reviewer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"name": "Unauthorized Rename"},
        headers={"X-CSRF-Token": r_csrf},
    )
    assert reviewer_edit.status_code == 403

    reviewer_approve = reviewer.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"status": "approved", "status_reason": "Repeat seam verified."},
        headers={"X-CSRF-Token": r_csrf},
    )
    assert reviewer_approve.status_code == 200
    assert reviewer_approve.json()["status"] == "approved"

    # Viewer cannot mutate job
    assert (
        viewer.patch(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
            json={"status": "archived"},
            headers={"X-CSRF-Token": v_csrf},
        ).status_code
        == 403
    )

    # Operator exports approved job, Owner unassigns assignee and checks sanitized detail + activity
    assert (
        operator.patch(
            f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
            json={"status": "exported"},
            headers={"X-CSRF-Token": op_csrf},
        ).status_code
        == 200
    )
    unassign_resp = owner.patch(
        f"/api/v1/organizations/{org_a_id}/jobs/{job_id}",
        json={"assigned_to_id": None, "notes": "Export package queued."},
        headers={"X-CSRF-Token": o_csrf},
    )
    assert unassign_resp.status_code == 200
    detail = unassign_resp.json()
    assert detail["assigned_to_id"] is None
    assert detail["asset_count"] == 1
    assert len(detail["assets"]) == 1
    assert detail["assets"][0]["original_filename"] == "lotus_master.tif"
    assert "storage_key" not in detail["assets"][0]

    # Viewer sees empty allowed_next_statuses; Owner sees archived & draft from exported
    viewer_detail = viewer.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}").json()
    assert viewer_detail["allowed_next_statuses"] == []
    assert set(detail["allowed_next_statuses"]) == {"archived", "draft"}

    job_act = viewer.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_id}/activity").json()
    assert any(ev["action"] == "job_status_changed" for ev in job_act)
    assert any(ev["action"] == "job_updated" for ev in job_act)
    assert any(ev["action"] == "job_created" for ev in job_act)


def test_cross_organization_project_and_job_isolation(
    workspace_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], dict[str, User]
    ],
) -> None:
    app, _sf, password, orgs, _users = workspace_env
    org_a_id = str(orgs["a"].id)
    org_b_id = str(orgs["b"].id)

    owner_a, csrf_a = _login(app, "owner@alpha.test", password)
    owner_b, csrf_b = _login(app, "owner@beta.test", password)

    proj_a = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/projects",
        json={"name": "Confidential Alpha Project"},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    job_a = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/projects/{proj_a['id']}/jobs",
        json={"name": "Confidential Alpha Job"},
        headers={"X-CSRF-Token": csrf_a},
    ).json()

    # Owner B calling Org A routes returns 403
    assert owner_b.get(f"/api/v1/organizations/{org_a_id}/projects").status_code == 403
    assert (
        owner_b.get(f"/api/v1/organizations/{org_a_id}/projects/{proj_a['id']}").status_code == 403
    )
    assert owner_b.get(f"/api/v1/organizations/{org_a_id}/jobs/{job_a['id']}").status_code == 403
    assert (
        owner_b.delete(
            f"/api/v1/organizations/{org_a_id}/projects/{proj_a['id']}",
            headers={"X-CSRF-Token": csrf_b},
        ).status_code
        == 403
    )

    # Owner B referencing Org A resource IDs inside Org B path gets 404 (no existence leak)
    assert (
        owner_b.get(f"/api/v1/organizations/{org_b_id}/projects/{proj_a['id']}").status_code == 404
    )
    assert owner_b.get(f"/api/v1/organizations/{org_b_id}/jobs/{job_a['id']}").status_code == 404
    assert (
        owner_b.get(
            f"/api/v1/organizations/{org_b_id}/projects/{proj_a['id']}/activity"
        ).status_code
        == 404
    )


def test_demo_seed_blocked_outside_development_and_labeled_in_development(
    workspace_env: tuple[
        FastAPI, sessionmaker[Session], str, dict[str, Organization], dict[str, User]
    ],
) -> None:
    _app, sf, _password, orgs, _users = workspace_env

    with sf() as s:
        with pytest.raises(PermissionError):
            seed_demo_projects_and_jobs(
                s,
                organization_slug=orgs["a"].slug,
                environment="production",
            )

        res1 = seed_demo_projects_and_jobs(
            s,
            organization_slug=orgs["a"].slug,
            environment="development",
        )
        assert res1["created_projects"] == 3
        assert res1["created_jobs"] == 4

        # Second run is idempotent
        res2 = seed_demo_projects_and_jobs(
            s,
            organization_slug=orgs["a"].slug,
            environment="development",
        )
        assert res2["created_projects"] == 0
        assert res2["created_jobs"] == 0
