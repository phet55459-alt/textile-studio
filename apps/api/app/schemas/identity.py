"""Validation and serialization schemas for users, organizations, roles, and memberships."""

import uuid
from typing import Any

from pydantic import Field, model_validator

from app.core.enums import (
    AuthProvider,
    MembershipStatus,
    OrganizationStatus,
    OrgRole,
    PermissionCode,
)
from app.schemas.common import (
    EntityReadMixin,
    NormalizedEmail,
    OrmReadSchema,
    SlugStr,
    StrictInputSchema,
)


class OrganizationSettingsSchema(StrictInputSchema):
    """Configurable organization policy flags & profile defaults (training stays off)."""

    allow_self_approval: bool = False
    ai_training_opt_in: bool = False
    default_timezone: str = Field(default="UTC", min_length=1, max_length=64)
    workspace_notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def reject_unimplemented_ai_training_opt_in(self) -> "OrganizationSettingsSchema":
        if self.ai_training_opt_in:
            raise ValueError(
                "AI artwork training is not implemented; training opt-in must remain disabled."
            )
        return self


class UserCreate(StrictInputSchema):
    """Input schema for user provisioning."""

    email: NormalizedEmail
    full_name: str = Field(min_length=1, max_length=200)
    auth_provider: AuthProvider = AuthProvider.LOCAL
    external_subject: str | None = Field(default=None, max_length=255)


class UserRead(EntityReadMixin):
    """Public user profile schema (never exposes password_hash)."""

    email: str
    full_name: str
    auth_provider: AuthProvider
    is_active: bool


class OrganizationCreate(StrictInputSchema):
    """Input schema for creating an organization workspace."""

    name: str = Field(min_length=2, max_length=200)
    slug: SlugStr
    settings_json: OrganizationSettingsSchema = Field(default_factory=OrganizationSettingsSchema)


class OrganizationRead(EntityReadMixin):
    """Serialized organization workspace record."""

    name: str
    slug: str
    status: OrganizationStatus
    settings_json: dict[str, Any]


class RolePermissionRead(OrmReadSchema):
    """Serialized permission granted to a role."""

    id: uuid.UUID
    permission: PermissionCode


class RoleRead(EntityReadMixin):
    """Serialized RBAC role with its granted permissions."""

    key: OrgRole
    name: str
    description: str
    is_system: bool
    permissions: list[RolePermissionRead] = Field(default_factory=list)


class MembershipCreate(StrictInputSchema):
    """Input schema for assigning a user to an organization with a specific role."""

    user_id: uuid.UUID
    role_key: OrgRole
    status: MembershipStatus = MembershipStatus.ACTIVE


class MembershipRead(EntityReadMixin):
    """Serialized organization membership."""

    organization_id: uuid.UUID
    user_id: uuid.UUID
    role_id: uuid.UUID
    status: MembershipStatus
    invited_by_user_id: uuid.UUID | None = None
