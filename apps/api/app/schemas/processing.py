"""Validation and serialization schemas for revisions, processing runs, and palettes."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from app.core.enums import (
    AnalysisMode,
    ProcessingStatus,
    ProcessingTaskType,
    RevisionStatus,
)
from app.schemas.common import (
    EntityReadMixin,
    HexColor,
    RgbChannel,
    Sha256Hex,
    StrictInputSchema,
    validate_hex_matches_rgb,
)


class RevisionCreate(StrictInputSchema):
    """Input schema for saving/forking a job revision."""

    job_id: uuid.UUID
    parent_revision_id: uuid.UUID | None = None
    source_asset_id: uuid.UUID | None = None
    source_checksum_sha256: Sha256Hex | None = None
    algorithm_name: str | None = Field(default=None, max_length=128)
    algorithm_version: str | None = Field(default=None, max_length=64)
    settings_json: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=4000)


class RevisionRead(EntityReadMixin):
    """Serialized revision state."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_number: int
    parent_revision_id: uuid.UUID | None = None
    source_asset_id: uuid.UUID | None = None
    source_checksum_sha256: str | None = None
    status: RevisionStatus
    algorithm_name: str | None = None
    algorithm_version: str | None = None
    settings_json: dict[str, Any]
    notes: str | None = None
    is_locked: bool
    created_by_id: uuid.UUID | None = None
    approved_by_id: uuid.UUID | None = None
    approved_at: datetime | None = None


class ProcessingRunCreate(StrictInputSchema):
    """Input schema for queueing an asynchronous processing run."""

    job_id: uuid.UUID
    revision_id: uuid.UUID | None = None
    task_type: ProcessingTaskType
    algorithm_name: str = Field(min_length=1, max_length=128)
    algorithm_version: str = Field(min_length=1, max_length=64)
    settings_json: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ProcessingRunRead(EntityReadMixin):
    """Serialized asynchronous task status record."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID | None = None
    task_type: ProcessingTaskType
    status: ProcessingStatus
    algorithm_name: str
    algorithm_version: str
    settings_json: dict[str, Any]
    progress_percent: int | None = None
    progress_stage: str | None = None
    retry_count: int
    error_code: str | None = None
    error_message: str | None = None
    created_by_id: uuid.UUID | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class PaletteEntryCreate(StrictInputSchema):
    """Input schema for creating or updating a palette swatch entry."""

    entry_key: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    hex_value: HexColor
    rgb_r: RgbChannel
    rgb_g: RgbChannel
    rgb_b: RgbChannel
    pixel_count: int = Field(default=0, ge=0)
    coverage_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    origin_mode: AnalysisMode = AnalysisMode.EXACT
    is_selected: bool = True
    is_locked: bool = False
    sort_order: int = 0

    @model_validator(mode="after")
    def verify_color_consistency(self) -> "PaletteEntryCreate":
        validate_hex_matches_rgb(self.hex_value, self.rgb_r, self.rgb_g, self.rgb_b)
        return self


class PaletteEntryRead(EntityReadMixin):
    """Serialized palette colour entry."""

    organization_id: uuid.UUID
    palette_id: uuid.UUID
    entry_key: str
    display_name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    pixel_count: int
    coverage_percent: float
    origin_mode: AnalysisMode
    is_selected: bool
    is_locked: bool
    sort_order: int


class PaletteRead(EntityReadMixin):
    """Serialized palette with entries."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    analysis_mode: AnalysisMode
    target_colour_count: int | None = None
    total_pixels: int
    entries: list[PaletteEntryRead] = Field(default_factory=list)
