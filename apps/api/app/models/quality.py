"""Preflight report, export record, and revision approval models."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import (
    ApprovalDecision,
    ExportFormat,
    PreflightStatus,
    ProcessingStatus,
)
from app.db.base import (
    Base,
    JSONDict,
    TimestampMixin,
    UtcDateTime,
    UUIDPrimaryKeyMixin,
    str_enum,
)

if TYPE_CHECKING:
    from app.models.identity import User
    from app.models.processing import ProcessingRun, Revision
    from app.models.workspace import ArtworkAsset, Job


class PreflightReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structural preflight validation results tied to a specific revision."""

    __tablename__ = "preflight_reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_preflight_reports_org_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "revision_id"],
            ["revisions.organization_id", "revisions.id"],
            name="fk_preflight_reports_org_revision",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_preflight_reports_org_id_id"),
        CheckConstraint("error_count >= 0", name="error_count_non_negative"),
        CheckConstraint("warning_count >= 0", name="warning_count_non_negative"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("processing_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    overall_status: Mapped[PreflightStatus] = mapped_column(
        str_enum(PreflightStatus, length=32),
        nullable=False,
    )
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    has_blocking_errors: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checks_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    report_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    job: Mapped["Job"] = relationship(
        back_populates="preflight_reports",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,revisions,processing_runs,palettes,separation_sets,exports,revision,preflight_reports",
    )
    revision: Mapped["Revision"] = relationship(
        back_populates="preflight_reports",
        foreign_keys=[organization_id, revision_id],
        overlaps="job,preflight_reports,separation_sets,edit_operations,exports,approvals",
    )
    processing_run: Mapped["ProcessingRun | None"] = relationship(foreign_keys=[processing_run_id])
    report_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[report_asset_id])
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])


class Export(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Exported production package / manifest record linked to an exact revision."""

    __tablename__ = "exports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_exports_org_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "revision_id"],
            ["revisions.organization_id", "revisions.id"],
            name="fk_exports_org_revision",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id", name="uq_exports_org_id_id"),
        Index("ix_exports_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    preflight_report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("preflight_reports.id", ondelete="SET NULL"),
        nullable=True,
    )
    processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("processing_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    export_format: Mapped[ExportFormat] = mapped_column(
        str_enum(ExportFormat, length=64),
        nullable=False,
    )
    status: Mapped[ProcessingStatus] = mapped_column(
        str_enum(ProcessingStatus, length=32),
        nullable=False,
        default=ProcessingStatus.QUEUED,
    )
    package_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    manifest_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    algorithm_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    warning_acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    job: Mapped["Job"] = relationship(
        back_populates="exports",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,revisions,processing_runs,palettes,separation_sets,preflight_reports,revision,exports",
    )
    revision: Mapped["Revision"] = relationship(
        back_populates="exports",
        foreign_keys=[organization_id, revision_id],
        overlaps="job,exports,separation_sets,edit_operations,preflight_reports,approvals",
    )
    preflight_report: Mapped["PreflightReport | None"] = relationship(
        foreign_keys=[preflight_report_id]
    )
    processing_run: Mapped["ProcessingRun | None"] = relationship(foreign_keys=[processing_run_id])
    package_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[package_asset_id])
    manifest_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[manifest_asset_id])
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])


class Approval(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Revision-specific review submission and approval/rejection record."""

    __tablename__ = "approvals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "revision_id"],
            ["revisions.organization_id", "revisions.id"],
            name="fk_approvals_org_revision",
            ondelete="CASCADE",
        ),
        Index("ix_approvals_org_decision", "organization_id", "decision"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    submitted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision: Mapped[ApprovalDecision] = mapped_column(
        str_enum(ApprovalDecision, length=32),
        nullable=False,
        default=ApprovalDecision.PENDING,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)

    revision: Mapped["Revision"] = relationship(
        back_populates="approvals",
        foreign_keys=[organization_id, revision_id],
        overlaps="separation_sets,edit_operations,preflight_reports,exports",
    )
    submitted_by: Mapped["User | None"] = relationship(foreign_keys=[submitted_by_id])
    reviewer: Mapped["User | None"] = relationship(foreign_keys=[reviewer_id])
