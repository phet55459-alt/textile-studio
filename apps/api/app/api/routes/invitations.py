"""Organization invitation create, list, revoke, preview, and accept routes."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import (
    AuthContext,
    TenantContext,
    require_permission,
    verify_csrf_protection,
)
from app.api.routes.auth import build_current_user_response
from app.core.config import Settings, get_settings
from app.core.enums import (
    AuditAction,
    InvitationStatus,
    MembershipStatus,
    PermissionCode,
)
from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.rate_limit import rate_limit
from app.core.security import generate_opaque_token, hash_token
from app.db.seed import seed_role_catalog
from app.db.session import get_db
from app.models.identity import (
    OrganizationInvitation,
    OrganizationMembership,
    User,
)
from app.schemas.auth import (
    CurrentUserResponse,
    InvitationAcceptRequest,
    InvitationCreateRequest,
    InvitationCreateResponse,
    InvitationPreviewResponse,
    InvitationRead,
)
from app.services.audit import record_audit_event
from app.services.notifications.invitations import get_invitation_notifier

router = APIRouter(tags=["invitations"])


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _to_invitation_read(inv: OrganizationInvitation) -> InvitationRead:
    return InvitationRead(
        id=inv.id,
        organization_id=inv.organization_id,
        email=inv.email,
        role_key=inv.role.key,
        role_name=inv.role.name,
        status=inv.status,
        expires_at=inv.expires_at,
        created_at=inv.created_at,
    )


@router.get(
    "/organizations/{organization_id}/invitations",
    response_model=list[InvitationRead],
)
def list_invitations(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.MEMBER_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
) -> list[InvitationRead]:
    """List workspace invitations (Owner/Admin only)."""
    rows = db.scalars(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.organization_id == tenant.organization.id)
        .options(selectinload(OrganizationInvitation.role))
        .order_by(OrganizationInvitation.created_at.desc())
    ).all()
    return [_to_invitation_read(inv) for inv in rows]


@router.post(
    "/organizations/{organization_id}/invitations",
    response_model=InvitationCreateResponse,
    status_code=201,
    dependencies=[
        Depends(
            rate_limit(
                "admin:invite",
                limit_attr="processing_rate_limit_requests",
                window_attr="processing_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def create_invitation(
    payload: InvitationCreateRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.MEMBER_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> InvitationCreateResponse:
    """Create and dispatch a workspace invitation via the development-safe notifier."""
    normalized_email = payload.email.lower()
    existing_member = db.scalar(
        select(OrganizationMembership)
        .join(User, OrganizationMembership.user_id == User.id)
        .where(
            OrganizationMembership.organization_id == tenant.organization.id,
            User.email == normalized_email,
            OrganizationMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if existing_member is not None:
        raise ConflictError(
            code="ALREADY_MEMBER",
            message="This user is already an active member of the organization.",
        )

    pending_invites = db.scalars(
        select(OrganizationInvitation).where(
            OrganizationInvitation.organization_id == tenant.organization.id,
            OrganizationInvitation.email == normalized_email,
            OrganizationInvitation.status == InvitationStatus.PENDING,
        )
    ).all()
    for stale_inv in pending_invites:
        stale_inv.status = InvitationStatus.REVOKED

    roles = seed_role_catalog(db)
    role = roles[payload.role_key]
    raw_token = generate_opaque_token(24)
    now = datetime.now(UTC)
    inv = OrganizationInvitation(
        organization_id=tenant.organization.id,
        email=normalized_email,
        role_id=role.id,
        token_hash=hash_token(raw_token),
        status=InvitationStatus.PENDING,
        invited_by_user_id=tenant.auth.user.id,
        expires_at=now + timedelta(hours=settings.invitation_ttl_hours),
    )
    inv.role = role
    db.add(inv)
    db.flush()

    notifier = get_invitation_notifier()
    notifier.send_invitation(
        recipient_email=normalized_email,
        organization_name=tenant.organization.name,
        role_name=role.name,
        raw_token=raw_token,
    )

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.USER_INVITED,
        entity_type="organization_invitation",
        entity_id=inv.id,
        metadata={"invited_email": normalized_email, "role_key": role.key.value},
    )
    db.commit()
    db.refresh(inv)

    dev_token = raw_token if settings.app_env in ("development", "test") else None
    return InvitationCreateResponse(
        invitation=_to_invitation_read(inv),
        delivery_channel=notifier.delivery_channel,
        dev_accept_token=dev_token,
    )


@router.delete("/organizations/{organization_id}/invitations/{invitation_id}")
def revoke_invitation(
    invitation_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.MEMBER_MANAGE))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    """Revoke a pending organization invitation."""
    inv = db.scalar(
        select(OrganizationInvitation).where(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.organization_id == tenant.organization.id,
        )
    )
    if inv is None:
        raise NotFoundError(message="Invitation was not found.")
    if inv.status == InvitationStatus.PENDING:
        inv.status = InvitationStatus.REVOKED
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.PERMISSION_CHANGED,
            entity_type="organization_invitation",
            entity_id=inv.id,
            metadata={"event": "invitation_revoked"},
        )
        db.commit()
    return {"status": "revoked"}


@router.get("/invitations/preview", response_model=InvitationPreviewResponse)
def preview_invitation(
    token: str = Query(min_length=16, max_length=256),
    db: Session = Depends(get_db),  # noqa: B008
) -> InvitationPreviewResponse:
    """Return safe invitation summary for /accept-invitation without accepting it yet."""
    inv = db.scalar(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.token_hash == hash_token(token))
        .options(
            selectinload(OrganizationInvitation.organization),
            selectinload(OrganizationInvitation.role),
        )
    )
    if inv is None:
        raise NotFoundError(message="Invitation link is invalid or expired.")

    effective_status = inv.status
    if effective_status == InvitationStatus.PENDING and _ensure_utc(inv.expires_at) <= datetime.now(
        UTC
    ):
        effective_status = InvitationStatus.EXPIRED

    return InvitationPreviewResponse(
        organization_name=inv.organization.name,
        email=inv.email,
        role_name=inv.role.name,
        status=effective_status,
        expires_at=inv.expires_at,
    )


@router.post(
    "/invitations/accept",
    response_model=CurrentUserResponse,
    dependencies=[Depends(rate_limit("auth:invitation_accept"))],
)
def accept_invitation(
    payload: InvitationAcceptRequest,
    auth: Annotated[AuthContext, Depends(verify_csrf_protection)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUserResponse:
    """Accept an invitation token for the matching authenticated user email."""
    inv = db.scalar(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.token_hash == hash_token(payload.token))
        .options(selectinload(OrganizationInvitation.role))
    )
    if inv is None:
        raise NotFoundError(message="Invitation link is invalid or expired.")

    now = datetime.now(UTC)
    if inv.status != InvitationStatus.PENDING:
        raise BadRequestError(
            code="INVITATION_NOT_PENDING",
            message="This invitation has already been used or revoked.",
        )
    if _ensure_utc(inv.expires_at) <= now:
        inv.status = InvitationStatus.EXPIRED
        db.commit()
        raise BadRequestError(
            code="INVITATION_EXPIRED",
            message="This invitation has expired.",
        )
    if auth.user.email.lower() != inv.email.lower():
        raise ForbiddenError(
            code="INVITATION_EMAIL_MISMATCH",
            message="Sign in with the invited email address to accept this invitation.",
        )

    membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == inv.organization_id,
            OrganizationMembership.user_id == auth.user.id,
        )
    )
    if membership is None:
        membership = OrganizationMembership(
            organization_id=inv.organization_id,
            user_id=auth.user.id,
            role_id=inv.role_id,
            status=MembershipStatus.ACTIVE,
            invited_by_user_id=inv.invited_by_user_id,
        )
        db.add(membership)
        db.flush()
    else:
        membership.role_id = inv.role_id
        membership.status = MembershipStatus.ACTIVE

    inv.status = InvitationStatus.ACCEPTED
    inv.accepted_by_user_id = auth.user.id
    inv.accepted_at = now

    if auth.session is not None:
        auth.session.active_organization_id = inv.organization_id

    record_audit_event(
        db,
        organization_id=inv.organization_id,
        actor_user_id=auth.user.id,
        action=AuditAction.PERMISSION_CHANGED,
        entity_type="organization_membership",
        entity_id=membership.id,
        metadata={"event": "invitation_accepted", "role_key": inv.role.key.value},
    )
    db.commit()

    return build_current_user_response(
        user=auth.user,
        active_organization_id=inv.organization_id,
        db=db,
        settings=settings,
    )
