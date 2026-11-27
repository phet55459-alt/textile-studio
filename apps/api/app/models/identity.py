"""Identity, organization, membership, and RBAC role/permission models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import (
    AuthProvider,
    MembershipStatus,
    OrganizationStatus,
    OrgRole,
    PermissionCode,
)
from app.db.base import Base, JSONDict, TimestampMixin, UUIDPrimaryKeyMixin, str_enum

if TYPE_CHECKING:
    from app.models.audit import AuditEvent
    from app.models.workspace import Job, Project


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authenticated person using Textile Studio."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auth_provider: Mapped[AuthProvider] = mapped_column(
        str_enum(AuthProvider, length=32),
        nullable=False,
        default=AuthProvider.LOCAL,
    )
    external_subject: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="user",
        foreign_keys="OrganizationMembership.user_id",
        cascade="all, delete-orphan",
    )


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant workspace boundary owning projects, jobs, assets, and audit logs."""

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    status: Mapped[OrganizationStatus] = mapped_column(
        str_enum(OrganizationStatus, length=32),
        nullable=False,
        default=OrganizationStatus.ACTIVE,
    )
    settings_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDict,
        nullable=False,
        default=lambda: {"allow_self_approval": False, "ai_training_opt_in": False},
    )

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    projects: Mapped[list["Project"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    jobs: Mapped[list["Job"]] = relationship(
        back_populates="organization",
        foreign_keys="Job.organization_id",
        cascade="all, delete-orphan",
        overlaps="project,jobs",
    )
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
    )


class Role(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Named RBAC role catalog mapped to granular permissions."""

    __tablename__ = "roles"

    key: Mapped[OrgRole] = mapped_column(
        str_enum(OrgRole, length=64),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    permissions: Mapped[list["RolePermission"]] = relationship(
        back_populates="role",
        cascade="all, delete-orphan",
    )
    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="role",
    )


class RolePermission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Permission granted to a role in the RBAC matrix."""

    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission", name="uq_role_permissions_pair"),)

    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    permission: Mapped[PermissionCode] = mapped_column(
        str_enum(PermissionCode, length=64),
        nullable=False,
    )

    role: Mapped["Role"] = relationship(back_populates="permissions")


class OrganizationMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Organization-scoped membership linking a user and an organization role."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),
        Index("ix_org_memberships_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[MembershipStatus] = mapped_column(
        str_enum(MembershipStatus, length=32),
        nullable=False,
        default=MembershipStatus.ACTIVE,
    )
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped["Organization"] = relationship(back_populates="memberships")
    user: Mapped["User"] = relationship(
        back_populates="memberships",
        foreign_keys=[user_id],
    )
    role: Mapped["Role"] = relationship(back_populates="memberships")
    invited_by: Mapped["User | None"] = relationship(foreign_keys=[invited_by_user_id])
