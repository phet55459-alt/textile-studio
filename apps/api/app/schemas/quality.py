"""Validation and serialization schemas for preflight reports, exports, and approvals."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.enums import (
    ApprovalDecision,
    ExportFormat,
    PreflightStatus,
    ProcessingStatus,
)
from app.schemas.common import EntityReadMixin, StrictInputSchema
from app.schemas.processing import RevisionRead


class PreflightRunRequest(StrictInputSchema):
    """Optional configuration parameters for evaluating revision structural preflight."""

    target_dpi: float | None = Field(default=None, ge=36.0, le=2400.0)
    # Rotary screen circumference (mm), e.g. 640 / 819 / 914 / 1018; enables PF-SCREEN-001.
    screen_circumference_mm: float | None = Field(default=None, ge=300.0, le=2000.0)
    # None -> server default (PREFLIGHT_CHECK_REPEAT_SEAMS); placement prints should skip it.
    check_repeat_seams: bool | None = None


class PreflightCheckItem(StrictInputSchema):
    """Structured individual preflight check result."""

    check_id: str = Field(min_length=1, max_length=64)
    status: PreflightStatus
    message: str = Field(min_length=1, max_length=1000)
    plate_id: uuid.UUID | None = None
    affected_asset: str | None = Field(default=None, max_length=128)
    recommended_action: str | None = Field(default=None, max_length=500)
    blocks_export: bool = False


class PreflightReportRead(EntityReadMixin):
    """Serialized preflight report attached to a revision."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    revision_number: int | None = None
    processing_run_id: uuid.UUID | None = None
    overall_status: PreflightStatus
    error_count: int
    warning_count: int
    has_blocking_errors: bool
    checks_json: dict[str, Any]
    checks: list[PreflightCheckItem] = Field(default_factory=list)
    disclaimer: str = (
        "Generic structural preflight checks only; not physical press-quality certification."
    )
    report_asset_id: uuid.UUID | None = None
    created_by_id: uuid.UUID | None = None


class ExportFormatCapabilityRead(BaseModel):
    """Advertised export deliverable option and whether customer spec enables it."""

    format_key: str
    label: str
    description: str
    enabled: bool
    disabled_reason: str | None = None


class ExportCreate(StrictInputSchema):
    """Input schema for requesting an export package for a specific revision."""

    revision_id: uuid.UUID
    export_format: ExportFormat
    preflight_report_id: uuid.UUID | None = None
    settings_json: dict[str, Any] = Field(default_factory=dict)
    warning_acknowledged: bool = False
    include_png_plates: bool = True
    include_composite: bool = True
    include_psd_layered: bool = False
    psd_include_background: bool = False
    # Layered PSD also carries one named spot channel per ink (print-ready Photoshop file).
    psd_spot_channels: bool = True
    include_psd_multichannel: bool = False
    psd_spot_solidity: int = Field(default=85, ge=1, le=100)
    psd_spot_channel_mode: Literal["multichannel", "rgb_plus_spot"] = "multichannel"
    # Print-ready PSD layers get smooth (anti-aliased) edges for viewing; each layer at
    # 50 % is still exactly its screen, and spot channels / TIFFs always stay hard.
    psd_soft_layer_edges: bool = True
    include_tiff_screens: bool = False
    tiff_compression: Literal["group4", "lzw", "none"] = "group4"
    tiff_polarity: Literal["ink_black", "ink_white"] = "ink_black"
    trap_px: int = Field(default=0, ge=0, le=16)
    # Production resolution for every deliverable (dpi at the artwork's print size);
    # omitted uses the server default (EXPORT_DEFAULT_OUTPUT_DPI, 300).
    output_dpi: float | None = Field(default=None, ge=72.0, le=2540.0)
    # Keep the separation's native pixel grid instead (no resampling).
    native_resolution: bool = False
    # Source resolution to assume instead of the file's embedded dpi (fixes print size for
    # files saved without, or with a wrong, resolution).
    source_dpi_override: float | None = Field(default=None, ge=10.0, le=2540.0)
    include_json_manifest: bool = True
    include_csv_manifest: bool = True
    include_zip_bundle: bool = True
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ExportRead(EntityReadMixin):
    """Serialized export record (never leaks storage paths)."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    revision_number: int | None = None
    preflight_report_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    export_format: ExportFormat
    status: ProcessingStatus
    package_asset_id: uuid.UUID | None = None
    manifest_asset_id: uuid.UUID | None = None
    algorithm_version: str | None = None
    settings_json: dict[str, Any]
    warning_acknowledged: bool
    created_by_id: uuid.UUID | None = None
    completed_at: datetime | None = None
    progress_percent: int | None = None
    progress_stage: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    retry_count: int = 0
    primary_filename: str | None = None
    mime_type: str | None = None
    file_size_bytes: int | None = None
    checksum_sha256: str | None = None
    deliverable_files_count: int | None = None
    manifest_summary: dict[str, Any] | None = None
    download_available: bool = False
    retryable: bool = False


class ExportDownloadLinkRead(BaseModel):
    """Short-lived backend-authorized download link metadata (`SRS FR-EXP-008/009`)."""

    export_id: uuid.UUID
    download_url: str
    filename: str
    mime_type: str
    file_size_bytes: int
    checksum_sha256: str
    expires_at: datetime
    expires_in_seconds: int


class ExportSizeEstimateRead(BaseModel):
    """Pre-export calculated geometry, RAM budget, and format safety check."""

    output_dpi: float | None = None
    native_resolution: bool = False
    source_dpi_override: float | None = None
    output_width: int
    output_height: int
    output_dpi_x: float
    output_dpi_y: float
    megapixels: float
    estimated_peak_ram_mb: int
    estimated_file_bytes: int
    fits_psd_v1: bool
    allowed: bool
    error_code: str | None = None
    blocking_reason: str | None = None
    recommendation: str | None = None


class ExportResolutionInputsRead(BaseModel):
    """
    What decides an export's pixel size, so the UI can show the output size, print size and
    file weight for every resolution before anything is rendered (mirrors
    `engines.separation.resolution.plan_output_resolution`).
    """

    revision_id: uuid.UUID
    canvas_width: int
    canvas_height: int
    # Canvas pixels per artwork pixel when the screens were rebuilt at a working resolution.
    source_pixel_scale: float = 1.0
    embedded_dpi_x: float | None = None
    embedded_dpi_y: float | None = None
    assumed_source_dpi: float
    max_output_megapixels: float
    max_output_bytes: int = 2_000_000_000
    worker_memory_mb: int = 1024
    psd_max_dimension_px: int = 30_000
    export_enable_psb: bool = False
    default_output_dpi: float


class ExportSizePreviewRead(BaseModel):
    """Calculated output dimensions and memory guards for Original / 300 / 600 / 1200 dpi."""

    revision_id: uuid.UUID
    plate_count: int
    export_format: ExportFormat
    source_dpi_override: float | None = None
    estimates: list[ExportSizeEstimateRead] = Field(default_factory=list)


class JobExportStateRead(BaseModel):
    """Complete job preflight & export workflow state for workspace UI."""

    job_id: uuid.UUID
    current_revision_id: uuid.UUID | None = None
    revisions: list[RevisionRead] = Field(default_factory=list)
    active_separation_set_id: uuid.UUID | None = None
    has_unsaved_editor_changes: bool = False
    is_working_draft: bool = False
    latest_preflight: PreflightReportRead | None = None
    preflight_reports: list[PreflightReportRead] = Field(default_factory=list)
    capabilities: list[ExportFormatCapabilityRead] = Field(default_factory=list)
    exports: list[ExportRead] = Field(default_factory=list)
    resolution_inputs: ExportResolutionInputsRead | None = None


class ApprovalCreate(StrictInputSchema):
    """Input schema for recording a revision review decision."""

    revision_id: uuid.UUID
    decision: ApprovalDecision
    notes: str | None = Field(default=None, max_length=4000)


class ApprovalRead(EntityReadMixin):
    """Serialized revision approval record."""

    organization_id: uuid.UUID
    revision_id: uuid.UUID
    submitted_by_id: uuid.UUID | None = None
    reviewer_id: uuid.UUID | None = None
    decision: ApprovalDecision
    notes: str | None = None
    decided_at: datetime | None = None
