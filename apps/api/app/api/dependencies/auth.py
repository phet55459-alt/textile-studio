"""FastAPI authentication, CSRF verification, tenant isolation, and RBAC dependencies."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.core.enums import (
    ROLE_PERMISSION_MATRIX,
    MembershipStatus,
    OrganizationStatus,
    PermissionCode,
)
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import hash_token, verify_token_hash
from app.db.session import get_db
from app.models.identity import (
    AuthSession,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.schemas.auth import MembershipSummaryRead
from app.services.auth.provider import get_auth_provider
from app.services.auth.session_service import (
    pick_active_organization_id,
    resolve_active_memberships,
    sync_authenticated_user,
)

ACCESS_COOKIE_NAME = "ts_access"
REFRESH_COOKIE_NAME = "ts_refresh"
CSRF_COOKIE_NAME = "ts_csrf"
_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class AuthContext:
    """Verified caller identity, session, and active memberships."""

    user: User
    session: AuthSession | None
    auth_method: Literal["cookie", "bearer"]
    memberships: list[MembershipSummaryRead]
    active_organization_id: uuid.UUID | None
    active_membership: MembershipSummaryRead | None


@dataclass(frozen=True)
class TenantContext:
    """Verified organization boundary, membership, and resolved DB permissions."""

    auth: AuthContext
    organization: Organization
    membership: OrganizationMembership
    role: Role
    permissions: frozenset[PermissionCode]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def get_current_auth_context(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthContext:
    """Authenticate caller from HTTP-only session cookie or verified Supabase Bearer token."""
    raw_access = request.cookies.get(ACCESS_COOKIE_NAME)
    if raw_access:
        now = datetime.now(UTC)
        token_hash = hash_token(raw_access)
        auth_session = db.scalar(
            select(AuthSession).where(AuthSession.access_token_hash == token_hash)
        )
        if auth_session is None:
            raise UnauthorizedError(
                code="SESSION_EXPIRED",
                message="Your session has expired. Sign in again.",
            )
        if (
            auth_session.revoked_at is not None
            or _ensure_utc(auth_session.access_expires_at) <= now
        ):
            raise UnauthorizedError(
                code="SESSION_EXPIRED",
                message="Your session has expired. Sign in again.",
            )
        user = db.get(User, auth_session.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(
                code="SESSION_EXPIRED",
                message="Your session is no longer active.",
            )

        memberships = resolve_active_memberships(db, user.id)
        active_org_id = pick_active_organization_id(
            memberships, auth_session.active_organization_id
        )
        if auth_session.active_organization_id != active_org_id:
            auth_session.active_organization_id = active_org_id
        auth_session.last_seen_at = now
        db.commit()

        active_membership = next(
            (m for m in memberships if m.organization_id == active_org_id), None
        )
        return AuthContext(
            user=user,
            session=auth_session,
            auth_method="cookie",
            memberships=memberships,
            active_organization_id=active_org_id,
            active_membership=active_membership,
        )

    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer ") and settings.auth_provider == "supabase":
        bearer_token = auth_header[7:].strip()
        if not bearer_token:
            raise UnauthorizedError(code="UNAUTHORIZED", message="Authentication is required.")
        provider = get_auth_provider(settings=settings, session=db)
        identity = provider.verify_access_token(bearer_token)
        user = sync_authenticated_user(db, identity)
        db.commit()
        memberships = resolve_active_memberships(db, user.id)

        requested_org_header = request.headers.get("X-Organization-ID")
        preferred_org_id: uuid.UUID | None = None
        if requested_org_header:
            try:
                preferred_org_id = uuid.UUID(requested_org_header)
            except ValueError:
                preferred_org_id = None
        active_org_id = pick_active_organization_id(memberships, preferred_org_id)
        active_membership = next(
            (m for m in memberships if m.organization_id == active_org_id), None
        )
        return AuthContext(
            user=user,
            session=None,
            auth_method="bearer",
            memberships=memberships,
            active_organization_id=active_org_id,
            active_membership=active_membership,
        )

    raise UnauthorizedError(code="UNAUTHORIZED", message="Authentication is required.")


def verify_csrf_protection(
    request: Request,
    auth: Annotated[AuthContext, Depends(get_current_auth_context)],
) -> AuthContext:
    """Enforce double-submit + session-bound CSRF verification on cookie mutations."""
    if auth.auth_method == "cookie" and request.method in _MUTATION_METHODS:
        csrf_header = request.headers.get("X-CSRF-Token")
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        if (
            not csrf_header
            or not csrf_cookie
            or auth.session is None
            or csrf_header != csrf_cookie
            or not verify_token_hash(csrf_header, auth.session.csrf_token_hash)
        ):
            raise ForbiddenError(
                code="CSRF_FAILED",
                message="Invalid or missing CSRF token.",
            )
    return auth


def get_tenant_context(
    organization_id: uuid.UUID,
    auth: Annotated[AuthContext, Depends(verify_csrf_protection)],
    db: Annotated[Session, Depends(get_db)],
) -> TenantContext:
    """Enforce organization membership & active status for path-scoped organization routes."""
    membership = db.scalar(
        select(OrganizationMembership)
        .join(Organization, OrganizationMembership.organization_id == Organization.id)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == auth.user.id,
            OrganizationMembership.status == MembershipStatus.ACTIVE,
            Organization.status == OrganizationStatus.ACTIVE,
        )
        .options(
            selectinload(OrganizationMembership.organization),
            selectinload(OrganizationMembership.role).selectinload(Role.permissions),
        )
    )
    if membership is None:
        # Uniform 403 avoids disclosing whether another tenant organization_id exists.
        raise ForbiddenError(
            code="ORGANIZATION_ACCESS_DENIED",
            message="You do not have permission to access this organization.",
        )

    perms = frozenset(p.permission for p in membership.role.permissions)
    if not perms:
        perms = frozenset(ROLE_PERMISSION_MATRIX.get(membership.role.key, ()))

    return TenantContext(
        auth=auth,
        organization=membership.organization,
        membership=membership,
        role=membership.role,
        permissions=perms,
    )


def require_permission(
    permission: PermissionCode,
) -> Callable[[TenantContext], TenantContext]:
    """Dependency factory enforcing an explicit RBAC PermissionCode within the tenant."""

    def _checker(
        tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    ) -> TenantContext:
        if permission not in tenant.permissions:
            raise ForbiddenError(
                code="PERMISSION_DENIED",
                message="You do not have permission to perform this action.",
            )
        return tenant

    return _checker
