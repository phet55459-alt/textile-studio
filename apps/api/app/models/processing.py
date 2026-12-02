"""Revision, asynchronous processing run, palette, and palette entry models."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import (
    AnalysisMode,
    ProcessingStatus,
    ProcessingTaskType,
    RevisionStatus,
)
from app.db.base import Base, JSONDict, TimestampMixin, UUIDPrimaryKeyMixin, str_enum

if TYPE_CHECKING:
    from app.models.identity import User
    from app.models.quality import Approval, Export, PreflightReport
    from app.models.separation import EditOperation, SeparationSet
    from app.models.workspace import ArtworkAsset, Job


class Revision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Traceable saved state of job settings, separation state, and edits."""

    __tablename__ = "revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_revisions_org_job",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_revisions_org_id_id"),
        UniqueConstraint("job_id", "revision_number", name="uq_revisions_job_number"),
        CheckConstraint("revision_number >= 1", name="revision_number_positive"),
        Index("ix_revisions_org_status", "organization_id", "status"),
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
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("revisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="RESTRICT"),
        nullable=True,
    )
    source_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[RevisionStatus] = mapped_column(
        str_enum(RevisionStatus, length=32),
        nullable=False,
        default=RevisionStatus.DRAFT,
    )
    algorithm_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    algorithm_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped["Job"] = relationship(
        back_populates="revisions",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,processing_runs,palettes,separation_sets,preflight_reports,exports",
    )
    parent_revision: Mapped["Revision | None"] = relationship(
        remote_side="Revision.id",
        foreign_keys=[parent_revision_id],
    )
    source_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[source_asset_id])
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])
    approved_by: Mapped["User | None"] = relationship(foreign_keys=[approved_by_id])
    separation_sets: Mapped[list["SeparationSet"]] = relationship(
        back_populates="revision",
        foreign_keys="[SeparationSet.organization_id, SeparationSet.revision_id]",
        cascade="all, delete-orphan",
        overlaps="job,separation_sets,preflight_reports,exports,edit_operations,approvals",
    )
    edit_operations: Mapped[list["EditOperation"]] = relationship(
        back_populates="revision",
        foreign_keys="[EditOperation.organization_id, EditOperation.revision_id]",
        cascade="all, delete-orphan",
        overlaps="separation_sets",
    )
    preflight_reports: Mapped[list["PreflightReport"]] = relationship(
        back_populates="revision",
        foreign_keys="[PreflightReport.organization_id, PreflightReport.revision_id]",
        cascade="all, delete-orphan",
        overlaps="job,preflight_reports,separation_sets",
    )
    exports: Mapped[list["Export"]] = relationship(
        back_populates="revision",
        foreign_keys="[Export.organization_id, Export.revision_id]",
        overlaps="job,exports,separation_sets",
    )
    approvals: Mapped[list["Approval"]] = relationship(
        back_populates="revision",
        foreign_keys="[Approval.organization_id, Approval.revision_id]",
        cascade="all, delete-orphan",
        overlaps="separation_sets",
    )


class ProcessingRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Asynchronous processing task record for analysis, separation, preflight, and export."""

    __tablename__ = "processing_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_processing_runs_org_job",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_processing_runs_org_id_id"),
        UniqueConstraint(
            "organization_id",
            "task_type",
            "idempotency_key",
            name="uq_processing_runs_idempotency",
        ),
        CheckConstraint(
            "progress_percent IS NULL OR (progress_percent >= 0 AND progress_percent <= 100)",
            name="progress_range",
        ),
        CheckConstraint("retry_count >= 0", name="retry_count_non_negative"),
        Index("ix_processing_runs_org_status", "organization_id", "status"),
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
    revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("revisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_type: Mapped[ProcessingTaskType] = mapped_column(
        str_enum(ProcessingTaskType, length=64),
        nullable=False,
    )
    status: Mapped[ProcessingStatus] = mapped_column(
        str_enum(ProcessingStatus, length=32),
        nullable=False,
        default=ProcessingStatus.QUEUED,
    )
    algorithm_name: Mapped[str] = mapped_column(String(128), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    progress_percent: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    progress_stage: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped["Job"] = relationship(
        back_populates="processing_runs",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,revisions,palettes,separation_sets,preflight_reports,exports",
    )
    revision: Mapped["Revision | None"] = relationship(foreign_keys=[revision_id])
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])


class Palette(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Colour palette produced by colour analysis or user selection."""

    __tablename__ = "palettes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_palettes_org_job",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_palettes_org_id_id"),
        CheckConstraint(
            "target_colour_count IS NULL OR target_colour_count >= 1",
            name="target_colour_count_positive",
        ),
        CheckConstraint("total_pixels >= 0", name="total_pixels_non_negative"),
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
    revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("revisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("processing_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="Extracted Palette")
    analysis_mode: Mapped[AnalysisMode] = mapped_column(
        str_enum(AnalysisMode, length=32),
        nullable=False,
        default=AnalysisMode.EXACT,
    )
    algorithm_name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="deterministic_exact_histogram"
    )
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0.0")
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    source_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_colour_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ignore_transparent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_pixels: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    analyzed_pixels: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    transparent_pixels: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    unique_colour_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    job: Mapped["Job"] = relationship(
        back_populates="palettes",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,revisions,processing_runs,separation_sets,preflight_reports,exports",
    )
    revision: Mapped["Revision | None"] = relationship(foreign_keys=[revision_id])
    processing_run: Mapped["ProcessingRun | None"] = relationship(foreign_keys=[processing_run_id])
    entries: Mapped[list["PaletteEntry"]] = relationship(
        back_populates="palette",
        foreign_keys="[PaletteEntry.organization_id, PaletteEntry.palette_id]",
        cascade="all, delete-orphan",
    )


class PaletteEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual colour swatch and coverage metadata within a palette."""

    __tablename__ = "palette_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "palette_id"],
            ["palettes.organization_id", "palettes.id"],
            name="fk_palette_entries_org_palette",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_palette_entries_org_id_id"),
        UniqueConstraint("palette_id", "entry_key", name="uq_palette_entries_key"),
        CheckConstraint("rgb_r >= 0 AND rgb_r <= 255", name="rgb_r_range"),
        CheckConstraint("rgb_g >= 0 AND rgb_g <= 255", name="rgb_g_range"),
        CheckConstraint("rgb_b >= 0 AND rgb_b <= 255", name="rgb_b_range"),
        CheckConstraint("pixel_count >= 0", name="pixel_count_non_negative"),
        CheckConstraint(
            "coverage_percent >= 0.0 AND coverage_percent <= 100.0",
            name="coverage_percent_range",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    palette_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    entry_key: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    hex_value: Mapped[str] = mapped_column(String(7), nullable=False)
    rgb_r: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rgb_g: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rgb_b: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    pixel_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    coverage_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    origin_mode: Mapped[AnalysisMode] = mapped_column(
        str_enum(AnalysisMode, length=32),
        nullable=False,
        default=AnalysisMode.EXACT,
    )
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    palette: Mapped["Palette"] = relationship(
        back_populates="entries",
        foreign_keys=[organization_id, palette_id],
    )
