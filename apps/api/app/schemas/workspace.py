"""Validation and serialization schemas for projects, jobs, activity, and asset metadata."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.core.enums import (
    AssetType,
    JobStatus,
    OrgRole,
    PreviewStatus,
    ProjectStatus,
    StorageBackendType,
    WorkflowType,
)
from app.schemas.common import EntityReadMixin, SafeFilename, Sha256Hex, StrictInputSchema


def _clean_required_text(value: str, field_label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be blank.")
    return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class UserSummaryRead(BaseModel):
    """Minimal user identity summary for ownership, assignment, and activity attribution."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str


class AssigneeOptionRead(BaseModel):
    """Organization member eligible for job assignment."""

    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    full_name: str
    email: str
    role_key: OrgRole
    role_name: str


class ProjectCreate(StrictInputSchema):
    """Input schema for creating an organization-scoped project."""

    name: str = Field(min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _clean_required_text(value, "Project name")

    @field_validator("customer_reference", "description")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class ProjectUpdate(StrictInputSchema):
    """Input schema for updating project details or archiving/restoring a project."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: ProjectStatus | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_required_text(value, "Project name")

    @field_validator("customer_reference", "description")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class ProjectRead(EntityReadMixin):
    """Serialized project record."""

    organization_id: uuid.UUID
    name: str
    customer_reference: str | None = None
    description: str | None = None
    status: ProjectStatus
    created_by_id: uuid.UUID | None = None


class ProjectSummaryRead(ProjectRead):
    """Project record enriched with creator identity and aggregated job counts."""

    created_by: UserSummaryRead | None = None
    job_count: int = 0
    active_job_count: int = 0
    needs_review_count: int = 0
    approved_or_exported_count: int = 0
    last_job_activity_at: datetime | None = None


class PaginatedProjectsResponse(BaseModel):
    """Paginated organization projects list."""

    model_config = ConfigDict(from_attributes=True)

    items: list[ProjectSummaryRead]
    total: int
    page: int
    page_size: int
    total_pages: int


class JobCreate(StrictInputSchema):
    """Input schema for creating a production job within a project."""

    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    workflow_type: WorkflowType = WorkflowType.COLOUR_LAYERS
    notes: str | None = Field(default=None, max_length=2000)
    assigned_to_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _clean_required_text(value, "Job name")

    @field_validator("customer_reference", "notes")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class JobCreateInProject(StrictInputSchema):
    """Route body schema for creating a job inside a path-specified project."""

    name: str = Field(min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    workflow_type: WorkflowType = WorkflowType.COLOUR_LAYERS
    notes: str | None = Field(default=None, max_length=2000)
    assigned_to_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _clean_required_text(value, "Job name")

    @field_validator("customer_reference", "notes")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class JobUpdateRequest(StrictInputSchema):
    """Input schema for updating job details, assignee, or validated status transition."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    workflow_type: WorkflowType | None = None
    notes: str | None = Field(default=None, max_length=2000)
    assigned_to_id: uuid.UUID | None = None
    status: JobStatus | None = None
    status_reason: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_required_text(value, "Job name")

    @field_validator("customer_reference", "notes", "status_reason")
    @classmethod
    def _validate_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class JobRead(EntityReadMixin):
    """Serialized production job record."""

    organization_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    customer_reference: str | None = None
    workflow_type: WorkflowType
    status: JobStatus
    notes: str | None = None
    source_asset_id: uuid.UUID | None = None
    current_revision_id: uuid.UUID | None = None
    created_by_id: uuid.UUID | None = None
    assigned_to_id: uuid.UUID | None = None


class ArtworkAssetInternalCreate(StrictInputSchema):
    """Internal service schema for persisting verified asset metadata."""

    job_id: uuid.UUID
    asset_type: AssetType
    storage_backend: StorageBackendType = StorageBackendType.LOCAL
    storage_key: str = Field(min_length=1, max_length=512)
    original_filename: SafeFilename
    mime_type: str = Field(min_length=3, max_length=128)
    file_size_bytes: int = Field(gt=0)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    colour_mode: str | None = Field(default=None, max_length=32)
    has_alpha: bool | None = None
    embedded_dpi_x: float | None = Field(default=None, gt=0)
    embedded_dpi_y: float | None = Field(default=None, gt=0)
    embedded_metadata_json: dict[str, Any] = Field(default_factory=dict)
    checksum_sha256: Sha256Hex
    is_immutable: bool = True


class ArtworkAssetRead(EntityReadMixin):
    """Public metadata view for an artwork/derived asset (never exposes storage_key)."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    asset_type: AssetType
    original_filename: str
    mime_type: str
    file_size_bytes: int
    width: int | None = None
    height: int | None = None
    colour_mode: str | None = None
    has_alpha: bool | None = None
    embedded_dpi_x: float | None = None
    embedded_dpi_y: float | None = None
    embedded_metadata: dict[str, Any] = Field(
        default_factory=dict, validation_alias="embedded_metadata_json"
    )
    detected_unique_colours: int | None = None
    checksum_sha256: str
    is_immutable: bool
    preview_asset_id: uuid.UUID | None = None
    preview_status: PreviewStatus = PreviewStatus.NOT_APPLICABLE
    preview_error: str | None = None
    is_active: bool = True
    created_by_id: uuid.UUID | None = None

    @field_validator("embedded_metadata", mode="before")
    @classmethod
    def _default_embedded_metadata(cls, value: object) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    @field_validator("preview_status", mode="before")
    @classmethod
    def _default_preview_status(cls, value: object) -> object:
        return PreviewStatus.NOT_APPLICABLE if value is None else value

    @field_validator("is_active", mode="before")
    @classmethod
    def _default_is_active(cls, value: object) -> object:
        return True if value is None else value

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pixel_count(self) -> int | None:
        """Total decoded pixel count derived from verified image dimensions."""
        if self.width is not None and self.height is not None:
            return self.width * self.height
        return None


class UploadConfigRead(BaseModel):
    """Configured upload constraints and provisional intake defaults exposed safely to clients."""

    model_config = ConfigDict(from_attributes=True)

    allowed_formats: list[str]
    allowed_extensions: list[str]
    max_upload_size_mb: int
    max_upload_size_bytes: int
    max_image_pixels: int
    max_image_dimension_px: int
    thumbnail_max_size_px: int
    limits_provisional: bool = True


JobProgress = Literal["new", "colours_confirmed", "screens_ready", "exported"]


class JobSummaryRead(JobRead):
    """Production job enriched with project context, owner/assignee, and role transitions."""

    project_name: str
    project_status: ProjectStatus
    created_by: UserSummaryRead | None = None
    assigned_to: UserSummaryRead | None = None
    asset_count: int = 0
    allowed_next_statuses: list[JobStatus] = Field(default_factory=list)
    # How far the design has got in the Studio, independent of the review status:
    # new -> colours_confirmed -> screens_ready -> exported. None where not computed.
    progress: JobProgress | None = None


class JobDetailRead(JobSummaryRead):
    """Detailed job view including linked sanitized artwork asset metadata."""

    source_asset: ArtworkAssetRead | None = None
    assets: list[ArtworkAssetRead] = Field(default_factory=list)
    preserved_source_assets: list[ArtworkAssetRead] = Field(default_factory=list)


class ProjectDetailRead(ProjectSummaryRead):
    """Detailed project view including its jobs."""

    jobs: list[JobSummaryRead] = Field(default_factory=list)


class PaginatedJobsResponse(BaseModel):
    """Paginated workspace jobs list."""

    model_config = ConfigDict(from_attributes=True)

    items: list[JobSummaryRead]
    total: int
    page: int
    page_size: int
    total_pages: int


class ActivityEventRead(BaseModel):
    """Human-readable workspace/project/job activity record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    actor_name: str | None = None
    actor_email: str | None = None
    actor_type: str
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    outcome: str
    metadata_json: dict[str, Any]
    created_at: datetime


class DashboardStatusCounts(BaseModel):
    """Real database-backed project and job counts for an organization."""

    model_config = ConfigDict(from_attributes=True)

    total_projects: int
    active_projects: int
    archived_projects: int
    total_jobs: int
    jobs_by_status: dict[str, int]


class DashboardSummaryResponse(BaseModel):
    """Workspace dashboard payload backed by real database queries."""

    model_config = ConfigDict(from_attributes=True)

    counts: DashboardStatusCounts
    recent_projects: list[ProjectSummaryRead]
    recent_jobs: list[JobSummaryRead]
    awaiting_review_jobs: list[JobSummaryRead]
    recent_activity: list[ActivityEventRead]
