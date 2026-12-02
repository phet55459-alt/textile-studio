"""Tests for 5-role RBAC permissions, invitations, member revocation, and cross-tenant denial."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import (
    ROLE_PERMISSION_MATRIX,
    InvitationStatus,
    OrgRole,
    PermissionCode,
)
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import (
    AuditEvent,
    Base,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    User,
)
from app.services.notifications.invitations import get_invitation_notifier


@pytest.fixture()
def rbac_env(
    tmp_path: Path,
) -> Generator[
    tuple[
        TestClient,
        sessionmaker[Session],
        dict[str, str],
        dict[str, Organization],
        dict[str, User],
    ],
    None,
    None,
]:
    get_rate_limiter().reset()
    get_invitation_notifier().sent.clear()
    db_file = tmp_path / "rbac_test.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    orgs: dict[str, Organization] = {}
    users: dict[str, User] = {}

    with session_factory() as s:
        roles = seed_role_catalog(s)
        org_a = Organization(name="Org Alpha", slug="org-alpha")
        org_b = Organization(name="Org Beta", slug="org-beta")
        s.add_all([org_a, org_b])
        s.flush()

        role_accounts = (
            ("owner", "owner@a.test", OrgRole.OWNER_ADMIN, org_a),
            ("designer", "designer@a.test", OrgRole.DESIGNER, org_a),
            ("operator", "operator@a.test", OrgRole.PREPRESS_OPERATOR, org_a),
            ("reviewer", "reviewer@a.test", OrgRole.REVIEWER_APPROVER, org_a),
            ("viewer", "viewer@a.test", OrgRole.VIEWER, org_a),
            ("owner_b", "owner@b.test", OrgRole.OWNER_ADMIN, org_b),
        )
        for key, email, role_key, target_org in role_accounts:
            user = User(
                email=email,
                full_name=f"User {key}",
                password_hash=hash_password("Password123!"),
                is_active=True,
            )
            s.add(user)
            s.flush()
            s.add(
                OrganizationMembership(
                    organization_id=target_org.id,
                    user_id=user.id,
                    role_id=roles[role_key].id,
                )
            )
            users[key] = user
        s.commit()
        orgs["a"] = org_a
        orgs["b"] = org_b

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=100,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        yield client, session_factory, {"password": "Password123!"}, orgs, users

    engine.dispose()
    get_rate_limiter().reset()


def _login_client(app: object, email: str, password: str) -> tuple[TestClient, str]:
    c = TestClient(app)  # type: ignore[arg-type]
    resp = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    csrf = c.cookies.get("ts_csrf")
    assert csrf is not None
    return c, csrf


def test_role_matrix_permissions_and_admin_endpoints(
    rbac_env: tuple[
        TestClient,
        sessionmaker[Session],
        dict[str, str],
        dict[str, Organization],
        dict[str, User],
    ],
) -> None:
    base_client, _sf, creds, orgs, _users = rbac_env
    org_a_id = str(orgs["a"].id)

    expected_roles = {
        "owner@a.test": OrgRole.OWNER_ADMIN,
        "designer@a.test": OrgRole.DESIGNER,
        "operator@a.test": OrgRole.PREPRESS_OPERATOR,
        "reviewer@a.test": OrgRole.REVIEWER_APPROVER,
        "viewer@a.test": OrgRole.VIEWER,
    }

    for email, role_key in expected_roles.items():
        c, csrf = _login_client(base_client.app, email, creds["password"])
        me = c.get("/api/v1/me").json()
        assert me["active_organization"]["role_key"] == role_key.value
        assert set(me["active_organization"]["permissions"]) == {
            p.value for p in ROLE_PERMISSION_MATRIX[role_key]
        }

        # Every active member role can view organization overview
        overview = c.get(f"/api/v1/organizations/{org_a_id}/overview")
        assert overview.status_code == 200

        # Admin-only endpoints: settings, members, invitations, audit
        settings_get = c.get(f"/api/v1/organizations/{org_a_id}/settings")
        settings_patch = c.patch(
            f"/api/v1/organizations/{org_a_id}/settings",
            json={"name": "Renamed"},
            headers={"X-CSRF-Token": csrf},
        )
        members_get = c.get(f"/api/v1/organizations/{org_a_id}/members")
        audit_get = c.get(f"/api/v1/organizations/{org_a_id}/audit-events")

        if role_key == OrgRole.OWNER_ADMIN:
            assert settings_get.status_code == 200
            assert settings_patch.status_code == 200
            assert members_get.status_code == 200
            assert audit_get.status_code == 200
        else:
            assert settings_get.status_code == 403
            assert settings_patch.status_code == 403
            assert members_get.status_code == 403
            assert audit_get.status_code == 403


def test_cross_organization_access_is_denied(
    rbac_env: tuple[
        TestClient,
        sessionmaker[Session],
        dict[str, str],
        dict[str, Organization],
        dict[str, User],
    ],
) -> None:
    base_client, _sf, creds, orgs, _users = rbac_env
    org_b_id = str(orgs["b"].id)

    owner_a, csrf_a = _login_client(base_client.app, "owner@a.test", creds["password"])
    owner_b, _ = _login_client(base_client.app, "owner@b.test", creds["password"])

    # Discover Org B's member ID legitimately via Owner B
    members_b = owner_b.get(f"/api/v1/organizations/{org_b_id}/members").json()
    target_b_member_id = members_b[0]["membership_id"]

    # Owner A tries reading and mutating Org B -> all must return 403
    assert owner_a.get(f"/api/v1/organizations/{org_b_id}/overview").status_code == 403
    assert owner_a.get(f"/api/v1/organizations/{org_b_id}/settings").status_code == 403
    assert (
        owner_a.patch(
            f"/api/v1/organizations/{org_b_id}/settings",
            json={"name": "Hijacked"},
            headers={"X-CSRF-Token": csrf_a},
        ).status_code
        == 403
    )
    assert owner_a.get(f"/api/v1/organizations/{org_b_id}/members").status_code == 403
    assert (
        owner_a.patch(
            f"/api/v1/organizations/{org_b_id}/members/{target_b_member_id}",
            json={"role_key": "viewer"},
            headers={"X-CSRF-Token": csrf_a},
        ).status_code
        == 403
    )
    assert (
        owner_a.delete(
            f"/api/v1/organizations/{org_b_id}/members/{target_b_member_id}",
            headers={"X-CSRF-Token": csrf_a},
        ).status_code
        == 403
    )
    assert (
        owner_a.post(
            f"/api/v1/organizations/{org_b_id}/invitations",
            json={"email": "spy@evil.test", "role_key": "owner_admin"},
            headers={"X-CSRF-Token": csrf_a},
        ).status_code
        == 403
    )
    assert owner_a.get(f"/api/v1/organizations/{org_b_id}/audit-events").status_code == 403

    # Owner A tries switching active session to Org B -> 403
    switch_resp = owner_a.post(
        "/api/v1/organizations/select",
        json={"organization_id": org_b_id},
        headers={"X-CSRF-Token": csrf_a},
    )
    assert switch_resp.status_code == 403


def test_self_role_elevation_blocked_and_member_removal_revokes_access(
    rbac_env: tuple[
        TestClient,
        sessionmaker[Session],
        dict[str, str],
        dict[str, Organization],
        dict[str, User],
    ],
) -> None:
    base_client, session_factory, creds, orgs, users = rbac_env
    org_a_id = str(orgs["a"].id)

    owner_a, csrf_owner = _login_client(base_client.app, "owner@a.test", creds["password"])
    designer_a, _ = _login_client(base_client.app, "designer@a.test", creds["password"])

    members = owner_a.get(f"/api/v1/organizations/{org_a_id}/members").json()
    owner_membership = next(m for m in members if m["user_id"] == str(users["owner"].id))
    designer_membership = next(m for m in members if m["user_id"] == str(users["designer"].id))

    # Owner cannot change own role
    self_patch = owner_a.patch(
        f"/api/v1/organizations/{org_a_id}/members/{owner_membership['membership_id']}",
        json={"role_key": "viewer"},
        headers={"X-CSRF-Token": csrf_owner},
    )
    assert self_patch.status_code == 403
    assert self_patch.json()["error"]["code"] == "SELF_ROLE_CHANGE_FORBIDDEN"

    # Designer cannot change own role
    designer_csrf = designer_a.cookies.get("ts_csrf")
    assert designer_csrf is not None
    des_patch = designer_a.patch(
        f"/api/v1/organizations/{org_a_id}/members/{designer_membership['membership_id']}",
        json={"role_key": "owner_admin"},
        headers={"X-CSRF-Token": designer_csrf},
    )
    assert des_patch.status_code == 403

    # Designer currently has overview access
    assert designer_a.get(f"/api/v1/organizations/{org_a_id}/overview").status_code == 200

    # Owner removes Designer -> Designer's existing session must be revoked immediately
    del_resp = owner_a.delete(
        f"/api/v1/organizations/{org_a_id}/members/{designer_membership['membership_id']}",
        headers={"X-CSRF-Token": csrf_owner},
    )
    assert del_resp.status_code == 200

    assert designer_a.get("/api/v1/me").status_code == 401
    assert designer_a.get(f"/api/v1/organizations/{org_a_id}/overview").status_code == 401

    with session_factory() as s:
        events = s.scalars(
            select(AuditEvent).where(AuditEvent.organization_id == orgs["a"].id)
        ).all()
        assert len(events) >= 1


def test_invitation_create_preview_accept_and_mismatch_guards(
    rbac_env: tuple[
        TestClient,
        sessionmaker[Session],
        dict[str, str],
        dict[str, Organization],
        dict[str, User],
    ],
) -> None:
    base_client, session_factory, creds, orgs, _users = rbac_env
    org_a_id = str(orgs["a"].id)

    owner_a, csrf_owner = _login_client(base_client.app, "owner@a.test", creds["password"])

    # Invite new prepress operator
    inv_resp = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/invitations",
        json={"email": "newop@a.test", "role_key": "prepress_operator"},
        headers={"X-CSRF-Token": csrf_owner},
    )
    assert inv_resp.status_code == 201
    raw_token = inv_resp.json()["dev_accept_token"]
    assert raw_token
    assert len(get_invitation_notifier().sent) == 1

    # Preview invitation
    preview = base_client.get(f"/api/v1/invitations/preview?token={raw_token}")
    assert preview.status_code == 200
    assert preview.json()["organization_name"] == "Org Alpha"
    assert preview.json()["status"] == "pending"

    # Wrong user cannot accept someone else's invitation
    designer_a, csrf_des = _login_client(base_client.app, "designer@a.test", creds["password"])
    wrong_accept = designer_a.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"X-CSRF-Token": csrf_des},
    )
    assert wrong_accept.status_code == 403
    assert wrong_accept.json()["error"]["code"] == "INVITATION_EMAIL_MISMATCH"

    # Matching invited user registers without org and accepts invitation
    invitee_client = TestClient(base_client.app)
    reg = invitee_client.post(
        "/api/v1/auth/register",
        json={
            "email": "newop@a.test",
            "full_name": "New Operator",
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201
    inv_csrf = invitee_client.cookies.get("ts_csrf")
    assert inv_csrf

    accept = invitee_client.post(
        "/api/v1/invitations/accept",
        json={"token": raw_token},
        headers={"X-CSRF-Token": inv_csrf},
    )
    assert accept.status_code == 200
    me_body = accept.json()
    assert me_body["active_organization_id"] == org_a_id
    assert me_body["active_organization"]["role_key"] == "prepress_operator"
    assert PermissionCode.PROFILE_MANAGE.value in me_body["active_organization"]["permissions"]

    # Expired invitation cannot be accepted
    inv2 = owner_a.post(
        f"/api/v1/organizations/{org_a_id}/invitations",
        json={"email": "late@a.test", "role_key": "viewer"},
        headers={"X-CSRF-Token": csrf_owner},
    )
    late_token = inv2.json()["dev_accept_token"]
    with session_factory() as s:
        row = s.scalar(
            select(OrganizationInvitation).where(OrganizationInvitation.email == "late@a.test")
        )
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(hours=1)
        s.commit()

    preview_expired = base_client.get(f"/api/v1/invitations/preview?token={late_token}")
    assert preview_expired.status_code == 200
    assert preview_expired.json()["status"] == InvitationStatus.EXPIRED.value
