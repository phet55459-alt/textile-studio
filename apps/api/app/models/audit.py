"""Immutable organization-scoped audit/activity event model."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import AuditAction, AuditActorType, AuditOutcome
from app.db.base import Base, JSONDict, UUIDPrimaryKeyMixin, str_enum, utcnow

if TYPE_CHECKING:
    from app.models.identity import Organization, User


class AuditEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only audit trail for security-sensitive and production-critical events."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_org_created", "organization_id", "created_at"),
        Index("ix_audit_events_entity", "organization_id", "entity_type", "entity_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_type: Mapped[AuditActorType] = mapped_column(
        str_enum(AuditActorType, length=32),
        nullable=False,
        default=AuditActorType.USER,
    )
    action: Mapped[AuditAction] = mapped_column(
        str_enum(AuditAction, length=64),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    outcome: Mapped[AuditOutcome] = mapped_column(
        str_enum(AuditOutcome, length=32),
        nullable=False,
        default=AuditOutcome.SUCCESS,
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        index=True,
    )

    organization: Mapped["Organization"] = relationship(back_populates="audit_events")
    actor_user: Mapped["User | None"] = relationship(foreign_keys=[actor_user_id])
