"""Validation and serialization schemas for projects, jobs, and asset metadata."""

import uuid

from pydantic import Field

from app.core.enums import (
    AssetType,
    JobStatus,
    ProjectStatus,
    StorageBackendType,
    WorkflowType,
)
from app.schemas.common import EntityReadMixin, SafeFilename, Sha256Hex, StrictInputSchema


class ProjectCreate(StrictInputSchema):
    """Input schema for creating an organization-scoped project."""

    name: str = Field(min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class ProjectRead(EntityReadMixin):
    """Serialized project record."""

    organization_id: uuid.UUID
    name: str
    customer_reference: str | None = None
    description: str | None = None
    status: ProjectStatus
    created_by_id: uuid.UUID | None = None


class JobCreate(StrictInputSchema):
    """Input schema for creating a production job within a project."""

    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    customer_reference: str | None = Field(default=None, max_length=120)
    workflow_type: WorkflowType = WorkflowType.COLOUR_LAYERS


class JobRead(EntityReadMixin):
    """Serialized production job record."""

    organization_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    customer_reference: str | None = None
    workflow_type: WorkflowType
    status: JobStatus
    source_asset_id: uuid.UUID | None = None
    current_revision_id: uuid.UUID | None = None
    created_by_id: uuid.UUID | None = None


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
    checksum_sha256: str
    is_immutable: bool
    created_by_id: uuid.UUID | None = None
