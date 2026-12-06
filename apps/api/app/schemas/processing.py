"""Validation and serialization schemas for revisions, processing runs, and palettes."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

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
from app.schemas.workspace import ArtworkAssetRead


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


class AnalysisConfigRead(BaseModel):
    """Configured colour analysis constraints and provisional defaults."""

    max_exact_colours: int
    default_target_colours: int
    min_target_colours: int
    max_target_colours: int
    default_ignore_transparent: bool
    alpha_threshold: int


class AnalysisStartRequest(StrictInputSchema):
    """Parameters to enqueue deterministic artwork colour analysis on a job."""

    mode: AnalysisMode = AnalysisMode.EXACT
    target_colour_count: int | None = Field(default=None, ge=1, le=256)
    strategy: Literal["auto", "spot_graphic", "photographic"] = "auto"
    auto_colour_count: bool = False
    perceptual_grouping: bool = False
    exact_grouping_max_plates: int = Field(default=32, ge=8, le=64)
    source_asset_id: uuid.UUID | None = None
    ignore_transparent: bool | None = None
    ignore_border_background: bool = False
    respect_locked_colours: bool = True
    palette_name: str | None = Field(default=None, min_length=1, max_length=128)
    revision_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("mode", mode="before")
    @classmethod
    def _normalize_mode_case(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("palette_name", "idempotency_key", mode="before")
    @classmethod
    def _empty_optional_text_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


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
    source_asset_id: uuid.UUID | None = None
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
    """Input schema for creating a palette swatch entry."""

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


class PaletteEntryUpdateRequest(StrictInputSchema):
    """Partial update payload for renaming, adjusting colour, selecting, or locking a swatch."""

    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    hex_value: HexColor | None = None
    rgb_r: RgbChannel | None = None
    rgb_g: RgbChannel | None = None
    rgb_b: RgbChannel | None = None
    is_selected: bool | None = None
    is_locked: bool | None = None

    @model_validator(mode="after")
    def validate_colour_fields(self) -> "PaletteEntryUpdateRequest":
        rgb_values = (self.rgb_r, self.rgb_g, self.rgb_b)
        has_any_rgb = any(value is not None for value in rgb_values)
        has_all_rgb = all(value is not None for value in rgb_values)

        if has_any_rgb and not has_all_rgb:
            raise ValueError("Provide all three RGB channels (rgb_r, rgb_g, rgb_b) together.")

        if self.hex_value is not None and has_all_rgb:
            assert self.rgb_r is not None and self.rgb_g is not None and self.rgb_b is not None
            validate_hex_matches_rgb(self.hex_value, self.rgb_r, self.rgb_g, self.rgb_b)

        return self


class PaletteEntryAddRequest(StrictInputSchema):
    """Pin an eyedropper or error-heatmap hotspot colour directly as a locked palette plate."""

    hex_value: HexColor
    rgb_r: RgbChannel | None = None
    rgb_g: RgbChannel | None = None
    rgb_b: RgbChannel | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    is_locked: bool = True

    @field_validator("display_name", mode="before")
    @classmethod
    def _empty_add_name_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_add_colour(self) -> "PaletteEntryAddRequest":
        rgb_values = (self.rgb_r, self.rgb_g, self.rgb_b)
        has_any_rgb = any(value is not None for value in rgb_values)
        has_all_rgb = all(value is not None for value in rgb_values)
        if has_any_rgb and not has_all_rgb:
            raise ValueError("Provide all three RGB channels (rgb_r, rgb_g, rgb_b) together.")
        if has_all_rgb:
            assert self.rgb_r is not None and self.rgb_g is not None and self.rgb_b is not None
            validate_hex_matches_rgb(self.hex_value, self.rgb_r, self.rgb_g, self.rgb_b)
        return self


class PaletteUpdateRequest(StrictInputSchema):
    """Update palette name or confirmation state."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    is_confirmed: bool | None = None


class PaletteEntriesMergeRequest(StrictInputSchema):
    """Explicitly confirmed merge of two or more swatches into a single swatch."""

    entry_ids: list[uuid.UUID] = Field(min_length=2)
    target_entry_id: uuid.UUID | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    confirm: bool = False

    @field_validator("display_name", mode="before")
    @classmethod
    def _empty_display_name_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_merge_targets(self) -> "PaletteEntriesMergeRequest":
        deduped = list(dict.fromkeys(self.entry_ids))
        if len(deduped) < 2:
            raise ValueError("Select at least two distinct palette entries to merge.")
        if self.target_entry_id is not None and self.target_entry_id not in deduped:
            raise ValueError("target_entry_id must be one of the selected entry_ids.")
        return self


class PaletteReorderRequest(StrictInputSchema):
    """Exact permutation of entry IDs specifying new display/separation order."""

    entry_ids: list[uuid.UUID] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> "PaletteReorderRequest":
        if len(set(self.entry_ids)) != len(self.entry_ids):
            raise ValueError("entry_ids must not contain duplicates.")
        return self


class PaletteEntryRead(EntityReadMixin):
    """Serialized palette colour entry with multi-space colorimetry & studio ink reference."""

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
    hue_family: str | None = None
    cmyk: list[int] | None = None
    lab_l: float | None = None
    lab_a: float | None = None
    lab_b: float | None = None
    lch_c: float | None = None
    lch_h: float | None = None
    reference_code: str | None = None
    reference_name: str | None = None
    reference_delta_e: float | None = None


class PixelSampleRead(BaseModel):
    """Exact ICC-normalized pixel colour sample, 5x5 loupe patch & closest active swatch."""

    pixel_x: int
    pixel_y: int
    image_width: int
    image_height: int
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    cmyk: list[int] | None = None
    alpha: int
    suggested_name: str
    hue_family: str
    lab_l: float
    lab_a: float
    lab_b: float
    lch_c: float | None = None
    lch_h: float | None = None
    reference_code: str | None = None
    reference_name: str | None = None
    reference_delta_e: float | None = None
    loupe_grid: list[list[str]] = Field(default_factory=list)
    nearest_swatch_id: str | None = None
    nearest_swatch_key: str | None = None
    nearest_swatch_name: str | None = None
    nearest_swatch_hex: str | None = None
    nearest_delta_e: float | None = None


class PlateMetricRead(BaseModel):
    """Per-plate colour separation metrics on aligned preview geometry."""

    plate_index: int
    swatch_id: str
    entry_key: str
    display_name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    cmyk: list[int]
    hue_family: str
    reference_code: str
    reference_name: str
    reference_delta_e: float
    is_selected: bool
    pixel_count: int
    coverage_percent: float
    island_count: int
    speckle_count: int
    bounding_box: list[int] | None = None


class QualityIssueRead(BaseModel):
    code: str
    severity: Literal["info", "warning", "error"]
    message: str
    recommendation: str | None = None


class CompositeValidationRead(BaseModel):
    is_valid: bool
    quality_status: Literal["passed", "warning", "failed"]
    active_plate_count: int = 0
    expected_plate_count: int | None = None
    opaque_source_pixels: int = 0
    covered_opaque_pixels: int = 0
    missing_opaque_pixels: int = 0
    unexpected_transparent_holes: int = 0
    unexpected_composite_colors: int = 0
    invalid_alpha_pixels: int = 0
    plate_composite_desync_pixels: int = 0
    total_speckle_count: int = 0
    excessive_speckles: bool = False
    fractured_plate_count: int = 0
    mean_delta_e: float = 0.0
    p95_delta_e: float = 0.0
    max_delta_e: float = 0.0
    coverage_within_tolerance_percent: float = 100.0
    recommended_target_colours: int | None = None
    issues: list[QualityIssueRead] = Field(default_factory=list)


class PalettePlateInventoryRead(BaseModel):
    """Full separation plate contact-sheet inventory including optional white underbase coverage."""

    image_width: int
    image_height: int
    preview_width: int
    preview_height: int
    analyzed_pixels: int
    underbase_pixel_count: int
    underbase_coverage_percent: float
    plates: list[PlateMetricRead]
    mean_delta_e: float = 0.0
    p95_delta_e: float = 0.0
    coverage_within_tolerance_percent: float = 100.0
    worst_hotspot_x_norm: float | None = None
    worst_hotspot_y_norm: float | None = None
    worst_hotspot_hex: str | None = None
    worst_hotspot_delta_e: float | None = None
    validation: CompositeValidationRead | None = None


class PaletteRead(EntityReadMixin):
    """Serialized palette with ordered entries and reproducible analysis parameters."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    source_asset_id: uuid.UUID | None = None
    name: str
    analysis_mode: AnalysisMode
    algorithm_name: str
    algorithm_version: str
    settings_json: dict[str, Any]
    source_checksum_sha256: str | None = None
    target_colour_count: int | None = None
    ignore_transparent: bool
    total_pixels: int
    analyzed_pixels: int
    transparent_pixels: int
    unique_colour_count: int
    is_confirmed: bool
    confirmed_at: datetime | None = None
    confirmed_by_id: uuid.UUID | None = None
    entries: list[PaletteEntryRead] = Field(default_factory=list)
    quality_status: Literal["passed", "warning", "failed"] = "passed"
    mean_delta_e: float = 0.0
    p95_delta_e: float = 0.0
    coverage_within_tolerance_percent: float = 100.0
    recommended_target_colours: int | None = None
    quality_warnings: list[str] = Field(default_factory=list)


class JobAnalysisStateRead(BaseModel):
    """Full job-level colour analysis state: source metadata, runs, palettes, and config."""

    job_id: uuid.UUID
    source_asset: ArtworkAssetRead | None = None
    detected_unique_colours: int | None = None
    exceeds_exact_limit: bool = False
    latest_run: ProcessingRunRead | None = None
    recent_runs: list[ProcessingRunRead] = Field(default_factory=list)
    latest_palette: PaletteRead | None = None
    palettes: list[PaletteRead] = Field(default_factory=list)
    config: AnalysisConfigRead
