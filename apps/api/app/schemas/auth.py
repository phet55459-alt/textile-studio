"""Authentication, session, workspace selection, member management, and invitation schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.core.enums import (
    InvitationStatus,
    MembershipStatus,
    OrganizationStatus,
    OrgRole,
    PermissionCode,
)
from app.schemas.common import NormalizedEmail, OrmReadSchema, SlugStr, StrictInputSchema
from app.schemas.identity import OrganizationRead, OrganizationSettingsSchema, UserRead


class LoginRequest(StrictInputSchema):
    """Email/password authentication payload."""

    email: NormalizedEmail
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(StrictInputSchema):
    """Self-registration payload when enabled by configuration."""

    email: NormalizedEmail
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=256)
    organization_name: str | None = Field(default=None, min_length=2, max_length=200)


class MembershipSummaryRead(OrmReadSchema):
    """Active user organization membership with role and effective permissions."""

    membership_id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    organization_slug: str
    organization_status: OrganizationStatus
    role_key: OrgRole
    role_name: str
    status: MembershipStatus
    permissions: list[PermissionCode]


class CurrentUserResponse(OrmReadSchema):
    """Authenticated user profile, workspace memberships, and active organization context."""

    user: UserRead
    active_organization_id: uuid.UUID | None = None
    active_organization: MembershipSummaryRead | None = None
    memberships: list[MembershipSummaryRead] = Field(default_factory=list)
    allow_self_registration: bool = True


class AuthActionResponse(OrmReadSchema):
    """Response returned after login, refresh, or org selection."""

    authenticated: bool
    session_expires_at: datetime
    me: CurrentUserResponse


class RegisterResponse(OrmReadSchema):
    """Response returned after self-registration."""

    authenticated: bool
    requires_email_confirmation: bool
    message: str
    me: CurrentUserResponse | None = None


class ResendConfirmationRequest(StrictInputSchema):
    """Request payload for resending a signup confirmation email."""

    email: NormalizedEmail


class ResendConfirmationResponse(OrmReadSchema):
    """Non-enumerating response returned after requesting a confirmation email resend."""

    sent: bool
    message: str


class AuthPublicConfigResponse(OrmReadSchema):
    """Non-secret authentication capabilities exposed to the web login/register UI."""

    auth_provider: str
    allow_self_registration: bool


class SelectOrganizationRequest(StrictInputSchema):
    """Switch active organization workspace for the current authenticated session."""

    organization_id: uuid.UUID


class OrganizationCreateRequest(StrictInputSchema):
    """Create a new workspace owned by the authenticated user."""

    name: str = Field(min_length=2, max_length=200)
    slug: SlugStr | None = None


class OrganizationSettingsUpdateRequest(StrictInputSchema):
    """Owner/Admin settings update payload."""

    name: str | None = Field(default=None, min_length=2, max_length=200)
    settings_json: OrganizationSettingsSchema | None = None


class OrganizationMemberDetailRead(OrmReadSchema):
    """Organization member row displayed to workspace admins."""

    membership_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role_key: OrgRole
    role_name: str
    status: MembershipStatus
    created_at: datetime


class UpdateMemberRoleRequest(StrictInputSchema):
    """Owner/Admin role reassignment request."""

    role_key: OrgRole


class InvitationCreateRequest(StrictInputSchema):
    """Owner/Admin workspace invitation request."""

    email: NormalizedEmail
    role_key: OrgRole = OrgRole.DESIGNER


class InvitationRead(OrmReadSchema):
    """Invitation metadata (never leaks raw invitation secret tokens after dispatch)."""

    id: uuid.UUID
    organization_id: uuid.UUID
    email: str
    role_key: OrgRole
    role_name: str
    status: InvitationStatus
    expires_at: datetime
    created_at: datetime


class InvitationCreateResponse(OrmReadSchema):
    """Response when creating an invitation; exposes preview_token only in dev/test mode."""

    invitation: InvitationRead
    delivery_channel: str
    dev_accept_token: str | None = None


class InvitationPreviewResponse(OrmReadSchema):
    """Safe metadata shown on /accept-invitation before accepting."""

    organization_name: str
    email: str
    role_name: str
    status: InvitationStatus
    expires_at: datetime


class InvitationAcceptRequest(StrictInputSchema):
    """Accept an organization invitation using its secret token."""

    token: str = Field(min_length=16, max_length=256)


class WorkspaceOverviewResponse(OrmReadSchema):
    """Role-filtered workspace capability & status summary for /dashboard."""

    organization: OrganizationRead
    role_key: OrgRole
    permissions: list[PermissionCode]
    member_count: int | None = None
    recent_audit_count: int | None = None
    notes: dict[str, Any] = Field(default_factory=dict)
