"""Validation and serialization schemas for separations, plates, and edit operations."""

import uuid
from typing import Any

from pydantic import Field, model_validator

from app.core.enums import EditOperationType, MaskRepresentation
from app.schemas.common import (
    EntityReadMixin,
    HexColor,
    RgbChannel,
    StrictInputSchema,
    validate_hex_matches_rgb,
)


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
    """Serialized plate metadata."""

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


class SeparationSetRead(EntityReadMixin):
    """Serialized separation set with aligned plate records."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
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
