"""Project, job, and immutable artwork asset metadata models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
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
    AssetType,
    JobStatus,
    PreviewStatus,
    ProjectStatus,
    StorageBackendType,
    WorkflowType,
)
from app.db.base import Base, JSONDict, TimestampMixin, UUIDPrimaryKeyMixin, str_enum

if TYPE_CHECKING:
    from app.models.identity import Organization, User
    from app.models.processing import Palette, ProcessingRun, Revision
    from app.models.quality import Export, PreflightReport
    from app.models.separation import SeparationSet


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Organization-scoped textile preparation project."""

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_projects_org_id_id"),
        Index("ix_projects_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    customer_reference: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[ProjectStatus] = mapped_column(
        str_enum(ProjectStatus, length=32),
        nullable=False,
        default=ProjectStatus.ACTIVE,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    organization: Mapped["Organization"] = relationship(back_populates="projects")
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])
    jobs: Mapped[list["Job"]] = relationship(
        back_populates="project",
        foreign_keys="[Job.organization_id, Job.project_id]",
        cascade="all, delete-orphan",
        overlaps="organization,jobs",
    )


class Job(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual production artwork job belonging to a project and organization."""

    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_jobs_org_project",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_jobs_org_id_id"),
        Index("ix_jobs_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    customer_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    workflow_type: Mapped[WorkflowType] = mapped_column(
        str_enum(WorkflowType, length=64),
        nullable=False,
        default=WorkflowType.COLOUR_LAYERS,
    )
    status: Mapped[JobStatus] = mapped_column(
        str_enum(JobStatus, length=32),
        nullable=False,
        default=JobStatus.DRAFT,
    )
    # Pointer IDs avoid circular table FKs while preserving lookup ergonomics.
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    organization: Mapped["Organization"] = relationship(
        back_populates="jobs",
        foreign_keys=[organization_id],
        overlaps="project,jobs",
    )
    project: Mapped["Project"] = relationship(
        back_populates="jobs",
        foreign_keys=[organization_id, project_id],
        overlaps="organization,jobs",
    )
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])
    assigned_to: Mapped["User | None"] = relationship(foreign_keys=[assigned_to_id])
    assets: Mapped[list["ArtworkAsset"]] = relationship(
        back_populates="job",
        foreign_keys="[ArtworkAsset.organization_id, ArtworkAsset.job_id]",
        cascade="all, delete-orphan",
        overlaps="revisions,processing_runs,palettes,separation_sets,preflight_reports,exports",
    )
    revisions: Mapped[list["Revision"]] = relationship(
        back_populates="job",
        foreign_keys="[Revision.organization_id, Revision.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets",
    )
    processing_runs: Mapped[list["ProcessingRun"]] = relationship(
        back_populates="job",
        foreign_keys="[ProcessingRun.organization_id, ProcessingRun.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets,revisions",
    )
    palettes: Mapped[list["Palette"]] = relationship(
        back_populates="job",
        foreign_keys="[Palette.organization_id, Palette.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets,revisions,processing_runs",
    )
    separation_sets: Mapped[list["SeparationSet"]] = relationship(
        back_populates="job",
        foreign_keys="[SeparationSet.organization_id, SeparationSet.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets,revisions,processing_runs,palettes",
    )
    preflight_reports: Mapped[list["PreflightReport"]] = relationship(
        back_populates="job",
        foreign_keys="[PreflightReport.organization_id, PreflightReport.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets,revisions,processing_runs,palettes,separation_sets",
    )
    exports: Mapped[list["Export"]] = relationship(
        back_populates="job",
        foreign_keys="[Export.organization_id, Export.job_id]",
        cascade="all, delete-orphan",
        overlaps="assets,revisions,processing_runs,palettes,separation_sets,preflight_reports",
    )


class ArtworkAsset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Metadata and private storage key for source artwork and derived image/export assets."""

    __tablename__ = "artwork_assets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_artwork_assets_org_job",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_artwork_assets_org_id_id"),
        UniqueConstraint("organization_id", "storage_key", name="uq_artwork_assets_org_key"),
        CheckConstraint("file_size_bytes > 0", name="file_size_positive"),
        CheckConstraint("width IS NULL OR width > 0", name="width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="height_positive"),
        CheckConstraint(
            "detected_unique_colours IS NULL OR detected_unique_colours >= 0",
            name="detected_unique_colours_non_negative",
        ),
        CheckConstraint("length(checksum_sha256) = 64", name="checksum_sha256_len"),
        Index("ix_artwork_assets_org_job_type", "organization_id", "job_id", "asset_type"),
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
    asset_type: Mapped[AssetType] = mapped_column(
        str_enum(AssetType, length=64),
        nullable=False,
    )
    storage_backend: Mapped[StorageBackendType] = mapped_column(
        str_enum(StorageBackendType, length=32),
        nullable=False,
        default=StorageBackendType.LOCAL,
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    colour_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    has_alpha: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    embedded_dpi_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    embedded_dpi_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    embedded_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDict, nullable=False, default=dict
    )
    detected_unique_colours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_immutable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    preview_asset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    preview_status: Mapped[PreviewStatus] = mapped_column(
        str_enum(PreviewStatus, length=32),
        nullable=False,
        default=PreviewStatus.NOT_APPLICABLE,
    )
    preview_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    job: Mapped["Job"] = relationship(
        back_populates="assets",
        foreign_keys=[organization_id, job_id],
        overlaps="revisions,processing_runs,palettes,separation_sets,preflight_reports,exports",
    )
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])
