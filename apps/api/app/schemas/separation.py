"""Validation and serialization schemas for separations, plates, and edit operations."""

import json
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.enums import (
    AnalysisMode,
    EditOperationType,
    MaskRepresentation,
    RevisionStatus,
)
from app.schemas.common import (
    EntityReadMixin,
    HexColor,
    RgbChannel,
    StrictInputSchema,
    validate_hex_matches_rgb,
)
from app.schemas.processing import ProcessingRunRead, RevisionRead
from app.schemas.workspace import ArtworkAssetRead


class PlateCreate(StrictInputSchema):
    """Input schema for plate metadata within a separation set."""

    palette_entry_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=128)
    colour_hex: HexColor
    rgb_r: RgbChannel
    rgb_g: RgbChannel
    rgb_b: RgbChannel
    canvas_width: int = Field(gt=0)
    canvas_height: int = Field(gt=0)
    origin_x: int = 0
    origin_y: int = 0
    is_visible: bool = True
    sort_order: int = 0
    swatch_metadata_json: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def verify_color_consistency(self) -> "PlateCreate":
        validate_hex_matches_rgb(self.colour_hex, self.rgb_r, self.rgb_g, self.rgb_b)
        return self


class PlateRead(EntityReadMixin):
    """Serialized aligned separation plate metadata (`SRS FR-SEP-001..009`)."""

    organization_id: uuid.UUID
    separation_set_id: uuid.UUID
    palette_entry_id: uuid.UUID | None = None
    mask_asset_id: uuid.UUID | None = None
    name: str
    colour_hex: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    is_visible: bool
    sort_order: int
    swatch_metadata_json: dict[str, Any]


class SeparationSetCreate(StrictInputSchema):
    """Input schema for registering a separation set."""

    job_id: uuid.UUID
    revision_id: uuid.UUID
    palette_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    canvas_width: int = Field(gt=0)
    canvas_height: int = Field(gt=0)
    origin_x: int = 0
    origin_y: int = 0
    mask_representation: MaskRepresentation = MaskRepresentation.BINARY
    algorithm_name: str = Field(min_length=1, max_length=128)
    algorithm_version: str = Field(min_length=1, max_length=64)
    settings_json: dict[str, Any] = Field(default_factory=dict)


class SeparationSetSummaryRead(EntityReadMixin):
    """Compact revision summary of a generated separation set."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    revision_number: int | None = None
    revision_status: RevisionStatus | None = None
    palette_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    composite_preview_asset_id: uuid.UUID | None = None
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    mask_representation: MaskRepresentation
    algorithm_name: str
    algorithm_version: str
    settings_json: dict[str, Any]
    plate_count: int = 0
    visible_plate_count: int = 0
    is_working_draft: bool = False
    is_baseline: bool = True
    has_unsaved_edits: bool = False
    unsaved_edit_count: int = 0
    can_undo: bool = False
    can_redo: bool = False
    baseline_revision_id: uuid.UUID | None = None
    validation_summary: dict[str, Any] | None = None


class SeparationSetRead(EntityReadMixin):
    """Serialized separation set with aligned plate records."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    revision_number: int | None = None
    revision_status: RevisionStatus | None = None
    palette_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    composite_preview_asset_id: uuid.UUID | None = None
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    mask_representation: MaskRepresentation
    algorithm_name: str
    algorithm_version: str
    settings_json: dict[str, Any]
    plate_count: int = 0
    visible_plate_count: int = 0
    is_working_draft: bool = False
    is_baseline: bool = True
    has_unsaved_edits: bool = False
    unsaved_edit_count: int = 0
    can_undo: bool = False
    can_redo: bool = False
    baseline_revision_id: uuid.UUID | None = None
    validation_summary: dict[str, Any] | None = None
    plates: list[PlateRead] = Field(default_factory=list)


class EditOperationCreate(StrictInputSchema):
    """Input schema for recording an authoritative separation edit operation."""

    revision_id: uuid.UUID
    plate_id: uuid.UUID | None = None
    operation_type: EditOperationType
    sequence_number: int = Field(ge=1)
    parameters_json: dict[str, Any] = Field(default_factory=dict)


class EditOperationRead(EntityReadMixin):
    """Serialized edit history operation."""

    organization_id: uuid.UUID
    revision_id: uuid.UUID
    plate_id: uuid.UUID | None = None
    operation_type: EditOperationType
    sequence_number: int
    is_undone: bool
    parameters_json: dict[str, Any]
    snapshot_asset_id: uuid.UUID | None = None
    created_by_id: uuid.UUID | None = None


ProcessingScale = Literal["auto", 1, 2, 3, 4]


def _default_processing_scales() -> list[ProcessingScale]:
    return ["auto", 1, 2, 3, 4]


class SeparationConfigRead(BaseModel):
    """Configured Phase 8/9 separation engine & plate editor constraints."""

    matching_rules: list[Literal["exact_rgb", "nearest_cielab"]]
    default_alpha_threshold: int
    max_image_pixels: int
    max_image_dimension_px: int
    supported_mask_representation: MaskRepresentation
    supported_mask_representations: list[MaskRepresentation] = Field(
        default_factory=lambda: [MaskRepresentation.BINARY, MaskRepresentation.GRAYSCALE]
    )
    supported_min_speckle_px: list[int] = Field(default_factory=lambda: [0, 2, 4, 8, 16])
    default_min_speckle_px: int = 4
    limits_provisional: bool = True
    max_brush_size_px: int = 256
    max_morph_radius_px: int = 5
    supported_processing_scales: list[ProcessingScale] = Field(
        default_factory=_default_processing_scales
    )
    max_working_megapixels: float = 12.0
    enable_production_sensitive_ops: bool = False
    snapshot_interval: int = 5


class SeparationStartRequest(StrictInputSchema):
    """Parameters to enqueue an asynchronous colour separation run on a confirmed palette."""

    palette_id: uuid.UUID | None = None
    matching_rule: Literal["exact_rgb", "nearest_cielab"] | None = None
    mask_representation: MaskRepresentation | None = None
    min_speckle_px: int | None = Field(default=None, ge=0, le=32)
    tolerance_delta_e: float | None = Field(default=None, ge=0.0, le=100.0)
    ignore_transparent: bool | None = None
    alpha_threshold: int | None = Field(default=None, ge=1, le=255)
    # Artwork cleanup & detail controls (rotary spot core). None = automatic per file.
    denoise: Literal["auto", "off", "light", "medium", "strong"] | None = None
    jpeg_repair: Literal["auto", "on", "off"] | None = None
    smoothing: float | None = Field(default=None, ge=0.0, le=3.0)
    detail_recovery: bool | None = None
    # Working resolution of the screens: "auto" (rebuild web-size art at 2-4x), or 1-4.
    processing_scale: Literal["auto"] | Annotated[int, Field(ge=1, le=4)] | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class PlateUpdateRequest(StrictInputSchema):
    """Update visibility or name of a generated plate in an unlocked separation revision."""

    is_visible: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "PlateUpdateRequest":
        if self.is_visible is None and self.name is None:
            raise ValueError("Provide at least one plate field to update (is_visible or name).")
        return self


class JobSeparationStateRead(BaseModel):
    """Hydrated separation state, confirmed palette reference, runs, and generated plate sets."""

    job_id: uuid.UUID
    source_asset: ArtworkAssetRead | None = None
    confirmed_palette_id: uuid.UUID | None = None
    confirmed_palette_analysis_mode: AnalysisMode | None = None
    latest_run: ProcessingRunRead | None = None
    recent_runs: list[ProcessingRunRead]
    active_separation_set: SeparationSetRead | None = None
    separation_sets: list[SeparationSetSummaryRead]
    revisions: list[RevisionRead]
    config: SeparationConfigRead


class PlateEditApplyRequest(StrictInputSchema):
    """Validated Phase 9 separation plate edit operation request."""

    plate_id: uuid.UUID | None = None
    operation_type: Literal[
        "brush",
        "erase",
        "fill",
        "recolour_region",
        "merge_plates",
        "split_plate",
        "rename_plate",
        "update_swatch",
        "morphology",
        "lasso",
        "cleanup",
        "smooth",
    ]
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def validate_parameters_bounds(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Bound polyline stroke lengths and JSON parameter size cleanly."""
        points = value.get("points")
        if isinstance(points, list) and len(points) > 4096:
            raise ValueError("Single brush/erase stroke cannot exceed 4096 vertices.")
        try:
            encoded_len = len(json.dumps(value, separators=(",", ":")))
        except TypeError as exc:
            raise ValueError("Edit operation parameters must be JSON-serializable.") from exc
        if encoded_len > 262_144:
            raise ValueError("Edit operation parameters exceed maximum 256 KB limit.")
        return value


class SelectRegionRequest(StrictInputSchema):
    """Coordinate seed input for connected-region inspection on an active plate mask."""

    plate_id: uuid.UUID
    seed_x: int = Field(ge=0)
    seed_y: int = Field(ge=0)
    connectivity: Literal[4, 8] = 8


class BoundingBoxRead(BaseModel):
    """Aligned bounding box inside the separation canvas coordinate system."""

    x: int
    y: int
    width: int
    height: int


class SelectRegionResponse(BaseModel):
    """Result of connected-component selection on the active plate."""

    matched: bool
    plate_id: uuid.UUID
    seed_x: int
    seed_y: int
    connectivity: Literal[4, 8]
    pixel_count: int
    bounding_box: BoundingBoxRead | None = None
    preview_png_base64: str | None = None
    reason: str | None = None


class MorphologyPreviewRequest(StrictInputSchema):
    """Request to preview a config-gated morphological operation on a plate mask."""

    plate_id: uuid.UUID
    operation: Literal["dilate", "erode", "open", "close"]
    radius_px: int = Field(ge=1, le=20)


class MorphologyPreviewResponse(BaseModel):
    """Preview payload for explicit geometry-altering morphology (`TAD §8.4`)."""

    plate_id: uuid.UUID
    operation: Literal["dilate", "erode", "open", "close"]
    radius_px: int
    pixel_count: int
    coverage_percent: float
    preview_png_base64: str


class SaveRevisionRequest(StrictInputSchema):
    """Finalize current unsaved edits into a committed named revision snapshot."""

    notes: str | None = Field(default=None, max_length=2000)


class EditHistoryStateRead(BaseModel):
    """Authoritative edit operation stack + active separation set state."""

    separation_set: SeparationSetRead
    operations: list[EditOperationRead]
    can_undo: bool
    can_redo: bool
    has_unsaved_edits: bool
    unsaved_edit_count: int
    active_sequence_number: int
    is_working_draft: bool
    is_baseline: bool
    baseline_revision_id: uuid.UUID | None = None
