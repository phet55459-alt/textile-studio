"""Organization selection, workspace administration, RBAC member management, and audit routes."""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import (
    AuthContext,
    TenantContext,
    get_current_auth_context,
    require_permission,
    verify_csrf_protection,
)
from app.api.routes.auth import build_current_user_response
from app.core.config import Settings, get_settings
from app.core.enums import AuditAction, MembershipStatus, OrgRole, PermissionCode
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.db.seed import seed_role_catalog
from app.db.session import get_db
from app.models.audit import AuditEvent
from app.models.identity import Organization, OrganizationMembership, Role
from app.schemas.audit import AuditEventRead
from app.schemas.auth import (
    CurrentUserResponse,
    MembershipSummaryRead,
    OrganizationCreateRequest,
    OrganizationMemberDetailRead,
    OrganizationSettingsUpdateRequest,
    SelectOrganizationRequest,
    UpdateMemberRoleRequest,
    WorkspaceOverviewResponse,
)
from app.schemas.identity import OrganizationRead
from app.services.audit import record_audit_event
from app.services.auth.session_service import revoke_user_sessions

router = APIRouter(tags=["organizations"])


def _generate_unique_slug(db: Session, name: str, requested_slug: str | None) -> str:
    if requested_slug:
        existing = db.scalar(select(Organization.id).where(Organization.slug == requested_slug))
        if existing is not None:
            raise ConflictError(
                code="SLUG_TAKEN",
                message="An organization with this slug already exists.",
            )
        return requested_slug

    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if len(base) < 2:
        base = "workspace"
    return f"{base[:90]}-{uuid.uuid4().hex[:6]}"


@router.get("/organizations", response_model=list[MembershipSummaryRead])
def list_user_organizations(
    auth: Annotated[AuthContext, Depends(get_current_auth_context)],
) -> list[MembershipSummaryRead]:
    """Return active organizations the authenticated user belongs to."""
    return auth.memberships


@router.post("/organizations", response_model=CurrentUserResponse, status_code=201)
def create_organization(
    payload: OrganizationCreateRequest,
    auth: Annotated[AuthContext, Depends(verify_csrf_protection)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUserResponse:
    """Create a new workspace owned by the authenticated user and make it active."""
    roles = seed_role_catalog(db)
    slug = _generate_unique_slug(db, payload.name, payload.slug)
    org = Organization(name=payload.name, slug=slug)
    db.add(org)
    db.flush()

    db.add(
        OrganizationMembership(
            organization_id=org.id,
            user_id=auth.user.id,
            role_id=roles[OrgRole.OWNER_ADMIN].id,
            status=MembershipStatus.ACTIVE,
        )
    )
    if auth.session is not None:
        auth.session.active_organization_id = org.id

    record_audit_event(
        db,
        organization_id=org.id,
        actor_user_id=auth.user.id,
        action=AuditAction.SETTINGS_CHANGED,
        entity_type="organization",
        entity_id=org.id,
        metadata={"event": "organization_created"},
    )
    db.commit()

    return build_current_user_response(
        user=auth.user,
        active_organization_id=org.id,
        db=db,
        settings=settings,
    )


@router.post("/organizations/select", response_model=CurrentUserResponse)
def select_organization(
    payload: SelectOrganizationRequest,
    auth: Annotated[AuthContext, Depends(verify_csrf_protection)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUserResponse:
    """Switch active organization after verifying active server-side membership."""
    is_member = any(m.organization_id == payload.organization_id for m in auth.memberships)
    if not is_member:
        raise ForbiddenError(
            code="ORGANIZATION_ACCESS_DENIED",
            message="You do not have access to this organization.",
        )

    if auth.session is not None:
        auth.session.active_organization_id = payload.organization_id
        db.add(auth.session)
        db.commit()

    return build_current_user_response(
        user=auth.user,
        active_organization_id=payload.organization_id,
        db=db,
        settings=settings,
    )


@router.get(
    "/organizations/{organization_id}/overview",
    response_model=WorkspaceOverviewResponse,
)
def get_workspace_overview(
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_DASHBOARD_VIEW))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceOverviewResponse:
    """Return permission-filtered organization overview for the dashboard."""
    member_count: int | None = None
    audit_count: int | None = None

    if PermissionCode.MEMBER_MANAGE in tenant.permissions:
        member_count = db.scalar(
            select(func.count(OrganizationMembership.id)).where(
                OrganizationMembership.organization_id == tenant.organization.id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
            )
        )
    if PermissionCode.AUDIT_VIEW in tenant.permissions:
        audit_count = db.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.organization_id == tenant.organization.id,
            )
        )

    return WorkspaceOverviewResponse(
        organization=OrganizationRead.model_validate(tenant.organization),
        role_key=tenant.role.key,
        permissions=sorted(tenant.permissions, key=lambda p: p.value),
        member_count=member_count,
        recent_audit_count=audit_count,
        notes={
            "projects_status": "Planned in next build phase",
            "tenant_isolation": "Enforced server-side",
        },
    )


@router.get("/organizations/{organization_id}/settings", response_model=OrganizationRead)
def get_organization_settings(
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_SETTINGS_MANAGE))
    ],
) -> OrganizationRead:
    """Return organization workspace settings (Owner/Admin only)."""
    return OrganizationRead.model_validate(tenant.organization)


@router.patch("/organizations/{organization_id}/settings", response_model=OrganizationRead)
def update_organization_settings(
    payload: OrganizationSettingsUpdateRequest,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_SETTINGS_MANAGE))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> OrganizationRead:
    """Update organization name/policy settings (Owner/Admin only)."""
    org = db.get(Organization, tenant.organization.id)
    assert org is not None

    changed_fields: list[str] = []
    if payload.name is not None:
        org.name = payload.name
        changed_fields.append("name")
    if payload.settings_json is not None:
        org.settings_json = payload.settings_json.model_dump()
        changed_fields.append("settings_json")

    record_audit_event(
        db,
        organization_id=org.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.SETTINGS_CHANGED,
        entity_type="organization",
        entity_id=org.id,
        metadata={"changed_fields": changed_fields},
    )
    db.commit()
    db.refresh(org)
    return OrganizationRead.model_validate(org)


@router.get(
    "/organizations/{organization_id}/members",
    response_model=list[OrganizationMemberDetailRead],
)
def list_organization_members(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.MEMBER_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
) -> list[OrganizationMemberDetailRead]:
    """List organization memberships and roles (Owner/Admin only)."""
    rows = db.scalars(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == tenant.organization.id,
            OrganizationMembership.status != MembershipStatus.REMOVED,
        )
        .options(
            selectinload(OrganizationMembership.user),
            selectinload(OrganizationMembership.role),
        )
        .order_by(OrganizationMembership.created_at.asc())
    ).all()

    return [
        OrganizationMemberDetailRead(
            membership_id=m.id,
            user_id=m.user.id,
            email=m.user.email,
            full_name=m.user.full_name,
            role_key=m.role.key,
            role_name=m.role.name,
            status=m.status,
            created_at=m.created_at,
        )
        for m in rows
    ]


@router.patch(
    "/organizations/{organization_id}/members/{membership_id}",
    response_model=OrganizationMemberDetailRead,
)
def update_member_role(
    membership_id: uuid.UUID,
    payload: UpdateMemberRoleRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ROLE_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
) -> OrganizationMemberDetailRead:
    """Change a member's organization role (blocks self-role modification/elevation)."""
    target = db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.id == membership_id,
            OrganizationMembership.organization_id == tenant.organization.id,
            OrganizationMembership.status != MembershipStatus.REMOVED,
        )
        .options(
            selectinload(OrganizationMembership.user),
            selectinload(OrganizationMembership.role),
        )
    )
    if target is None:
        raise NotFoundError(message="Organization member was not found.")

    if target.user_id == tenant.auth.user.id:
        raise ForbiddenError(
            code="SELF_ROLE_CHANGE_FORBIDDEN",
            message="Users cannot modify or elevate their own role.",
        )

    roles = seed_role_catalog(db)
    new_role = roles[payload.role_key]
    old_role_key = target.role.key

    if old_role_key == OrgRole.OWNER_ADMIN and payload.role_key != OrgRole.OWNER_ADMIN:
        active_owner_count = db.scalar(
            select(func.count(OrganizationMembership.id))
            .join(Role, OrganizationMembership.role_id == Role.id)
            .where(
                OrganizationMembership.organization_id == tenant.organization.id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
                Role.key == OrgRole.OWNER_ADMIN,
            )
        )
        if (active_owner_count or 0) <= 1:
            raise ConflictError(
                code="LAST_OWNER_REQUIRED",
                message="An organization must retain at least one active Owner/Admin.",
            )

    target.role_id = new_role.id
    target.role = new_role
    # Revoke active sessions in this org so role changes take effect immediately.
    revoke_user_sessions(db, user_id=target.user_id, organization_id=tenant.organization.id)

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.ROLE_CHANGED,
        entity_type="organization_membership",
        entity_id=target.id,
        metadata={
            "target_user_id": str(target.user_id),
            "old_role": old_role_key.value,
            "new_role": payload.role_key.value,
        },
    )
    db.commit()
    db.refresh(target)

    return OrganizationMemberDetailRead(
        membership_id=target.id,
        user_id=target.user.id,
        email=target.user.email,
        full_name=target.user.full_name,
        role_key=new_role.key,
        role_name=new_role.name,
        status=target.status,
        created_at=target.created_at,
    )


@router.delete("/organizations/{organization_id}/members/{membership_id}")
def remove_organization_member(
    membership_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.MEMBER_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    """Remove an organization member and immediately revoke their access."""
    target = db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.id == membership_id,
            OrganizationMembership.organization_id == tenant.organization.id,
            OrganizationMembership.status != MembershipStatus.REMOVED,
        )
        .options(selectinload(OrganizationMembership.role))
    )
    if target is None:
        raise NotFoundError(message="Organization member was not found.")

    if target.role.key == OrgRole.OWNER_ADMIN:
        active_owner_count = db.scalar(
            select(func.count(OrganizationMembership.id))
            .join(Role, OrganizationMembership.role_id == Role.id)
            .where(
                OrganizationMembership.organization_id == tenant.organization.id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
                Role.key == OrgRole.OWNER_ADMIN,
            )
        )
        if (active_owner_count or 0) <= 1:
            raise ConflictError(
                code="LAST_OWNER_REQUIRED",
                message="Cannot remove the last active Owner/Admin from the organization.",
            )

    target.status = MembershipStatus.REMOVED
    revoke_user_sessions(db, user_id=target.user_id, organization_id=tenant.organization.id)

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.MEMBER_REMOVED,
        entity_type="organization_membership",
        entity_id=target.id,
        metadata={"removed_user_id": str(target.user_id)},
    )
    db.commit()
    return {"status": "removed"}


@router.get(
    "/organizations/{organization_id}/audit-events",
    response_model=list[AuditEventRead],
)
def list_organization_audit_events(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.AUDIT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AuditEventRead]:
    """List immutable organization audit events (Owner/Admin only)."""
    events = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.organization_id == tenant.organization.id)
        .order_by(AuditEvent.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [AuditEventRead.model_validate(ev) for ev in events]
