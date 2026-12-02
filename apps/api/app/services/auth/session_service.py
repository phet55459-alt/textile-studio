"""Session lifecycle, token rotation, user sync, and workspace membership helpers."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.enums import (
    ROLE_PERMISSION_MATRIX,
    MembershipStatus,
    OrganizationStatus,
)
from app.core.errors import UnauthorizedError
from app.core.security import generate_opaque_token, hash_token
from app.models.identity import (
    AuthSession,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.schemas.auth import MembershipSummaryRead
from app.services.auth.provider import AuthenticatedIdentity


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def sync_authenticated_user(session: Session, identity: AuthenticatedIdentity) -> User:
    """Find or provision the local User row linked to an authenticated identity."""
    user: User | None = None
    if identity.external_subject:
        user = session.scalar(
            select(User).where(User.external_subject == identity.external_subject)
        )
    if user is None:
        user = session.scalar(select(User).where(User.email == identity.email.lower()))

    if user is None:
        user = User(
            email=identity.email.lower(),
            full_name=identity.full_name,
            password_hash=None,
            auth_provider=identity.provider,
            external_subject=identity.external_subject,
            is_active=True,
        )
        session.add(user)
        session.flush()
    else:
        if not user.is_active:
            raise UnauthorizedError(
                code="ACCOUNT_DISABLED",
                message="This user account is inactive.",
            )
        if identity.external_subject and user.external_subject != identity.external_subject:
            user.external_subject = identity.external_subject
            user.auth_provider = identity.provider
        if identity.full_name and not user.full_name:
            user.full_name = identity.full_name
        session.flush()

    return user


def resolve_active_memberships(session: Session, user_id: uuid.UUID) -> list[MembershipSummaryRead]:
    """Load all ACTIVE memberships in ACTIVE organizations for a user."""
    stmt = (
        select(OrganizationMembership)
        .join(Organization, OrganizationMembership.organization_id == Organization.id)
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE,
            Organization.status == OrganizationStatus.ACTIVE,
        )
        .options(
            selectinload(OrganizationMembership.organization),
            selectinload(OrganizationMembership.role).selectinload(Role.permissions),
        )
        .order_by(Organization.name.asc())
    )
    rows = session.scalars(stmt).all()
    summaries: list[MembershipSummaryRead] = []
    for membership in rows:
        db_perms = sorted(
            {perm.permission for perm in membership.role.permissions},
            key=lambda p: p.value,
        )
        if not db_perms:
            db_perms = list(ROLE_PERMISSION_MATRIX.get(membership.role.key, ()))
        summaries.append(
            MembershipSummaryRead(
                membership_id=membership.id,
                organization_id=membership.organization.id,
                organization_name=membership.organization.name,
                organization_slug=membership.organization.slug,
                organization_status=membership.organization.status,
                role_key=membership.role.key,
                role_name=membership.role.name,
                status=membership.status,
                permissions=db_perms,
            )
        )
    return summaries


def pick_active_organization_id(
    memberships: list[MembershipSummaryRead],
    preferred_org_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Resolve a valid active organization ID strictly from verified memberships."""
    valid_ids = {m.organization_id for m in memberships}
    if preferred_org_id is not None and preferred_org_id in valid_ids:
        return preferred_org_id
    if len(memberships) == 1:
        return memberships[0].organization_id
    return None


def create_auth_session(
    session: Session,
    *,
    user: User,
    active_organization_id: uuid.UUID | None,
    settings: Settings,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[AuthSession, str, str, str]:
    """Create a server-tracked AuthSession and return raw cookie tokens."""
    now = datetime.now(UTC)
    raw_access = generate_opaque_token(32)
    raw_refresh = generate_opaque_token(32)
    raw_csrf = generate_opaque_token(24)

    auth_session = AuthSession(
        user_id=user.id,
        active_organization_id=active_organization_id,
        auth_provider=user.auth_provider,
        access_token_hash=hash_token(raw_access),
        refresh_token_hash=hash_token(raw_refresh),
        csrf_token_hash=hash_token(raw_csrf),
        access_expires_at=now + timedelta(minutes=settings.session_access_ttl_minutes),
        refresh_expires_at=now + timedelta(days=settings.session_refresh_ttl_days),
        last_seen_at=now,
        user_agent=user_agent[:255] if user_agent else None,
        ip_address=ip_address[:64] if ip_address else None,
    )
    session.add(auth_session)
    session.flush()
    return auth_session, raw_access, raw_refresh, raw_csrf


def rotate_auth_session(
    session: Session,
    *,
    raw_refresh_token: str,
    settings: Settings,
) -> tuple[AuthSession, User, str, str, str]:
    """Rotate refresh/access/CSRF tokens or revoke all user sessions on token replay."""
    now = datetime.now(UTC)
    refresh_hash = hash_token(raw_refresh_token)
    auth_session = session.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == refresh_hash)
    )
    if auth_session is None:
        raise UnauthorizedError(
            code="SESSION_EXPIRED",
            message="Your session has expired. Sign in again.",
        )

    if auth_session.revoked_at is not None:
        # Refresh token replay detected: revoke all active sessions for this user.
        revoke_user_sessions(session, user_id=auth_session.user_id)
        session.commit()
        raise UnauthorizedError(
            code="SESSION_REVOKED",
            message="Your session is no longer valid. Sign in again.",
        )

    if _ensure_utc(auth_session.refresh_expires_at) <= now:
        auth_session.revoked_at = now
        session.commit()
        raise UnauthorizedError(
            code="SESSION_EXPIRED",
            message="Your session has expired. Sign in again.",
        )

    user = session.get(User, auth_session.user_id)
    if user is None or not user.is_active:
        auth_session.revoked_at = now
        session.commit()
        raise UnauthorizedError(
            code="ACCOUNT_DISABLED",
            message="Your session is no longer valid. Sign in again.",
        )

    # Rotate tokens by revoking old session row and issuing a fresh linked session.
    auth_session.revoked_at = now
    memberships = resolve_active_memberships(session, user.id)
    next_org_id = pick_active_organization_id(memberships, auth_session.active_organization_id)

    new_session, raw_access, raw_refresh, raw_csrf = create_auth_session(
        session,
        user=user,
        active_organization_id=next_org_id,
        settings=settings,
        user_agent=auth_session.user_agent,
        ip_address=auth_session.ip_address,
    )
    return new_session, user, raw_access, raw_refresh, raw_csrf


def revoke_session(session: Session, auth_session: AuthSession) -> None:
    """Revoke a specific AuthSession immediately."""
    if auth_session.revoked_at is None:
        auth_session.revoked_at = datetime.now(UTC)
        session.flush()


def revoke_user_sessions(
    session: Session,
    *,
    user_id: uuid.UUID,
    organization_id: uuid.UUID | None = None,
) -> None:
    """Revoke all active sessions for a user (optionally scoped to an active org)."""
    now = datetime.now(UTC)
    stmt = (
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if organization_id is not None:
        stmt = stmt.where(AuthSession.active_organization_id == organization_id)
    session.execute(stmt)
    session.flush()
