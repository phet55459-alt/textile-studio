"""Pure Export Adapter & archive validator (`SRS FR-EXP-001..012`)."""

import csv
import gc
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol

import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray
from PIL import Image

from engines.separation.engine import (
    SeparationEngineError,
    decode_plate_mask_alpha_png,
    decode_plate_mask_png,
)
from engines.separation.psd_exporter import (
    PRINT_PSD_SPOT_SOLIDITY,
    PSD_COLOR_MODE_MULTICHANNEL,
    PSD_MAX_CLASSIC_BYTES,
    PSD_MAX_DIMENSION_PX,
    PSD_MIME_TYPE,
    PsdLayerSpec,
    SpotChannelMode,
    build_layered_rgb_psd,
    build_multichannel_spot_psd,
    build_print_ready_psd,
    inspect_psd_bytes,
)
from engines.separation.resolution import (
    DEFAULT_MAX_OUTPUT_MEGAPIXELS,
    RESAMPLE_METHOD_GUIDED,
    RESAMPLE_METHOD_SMOOTH,
    ResolutionPlan,
    ResolutionPlanError,
    plan_output_resolution,
    upscale_label_map,
    upscale_label_map_to_memmap,
    upscale_soft_mask,
)
from engines.separation.rotary import (
    TiffCompression,
    TiffPolarity,
    apply_trapping,
    encode_1bit_tiff,
    encode_1bit_tiff_to_file,
    labels_from_plate_masks,
    trap_order,
)

EXPORT_ENGINE_NAME = "textile_studio_export_orchestrator"
EXPORT_ENGINE_VERSION = "1.6.0"
TIFF_MIME_TYPE = "image/tiff"
MAX_TRAP_PX = 16
_MEMMAP_RESAMPLE_PIXELS = 16_000_000
_BASE_WORKER_RSS_MB = 480


@dataclass(frozen=True)
class ExportEstimate:
    """Deterministic pre-enqueue output geometry, RAM, and file-size safety check."""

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


def estimate_export_requirements(
    plan: ResolutionPlan,
    *,
    plate_count: int,
    export_format: str,
    include_psd_layered: bool = False,
    include_psd_multichannel: bool = False,
    include_tiff_screens: bool = False,
    include_png_plates: bool = False,
    max_output_megapixels: float = DEFAULT_MAX_OUTPUT_MEGAPIXELS,
    max_output_bytes: int = PSD_MAX_CLASSIC_BYTES,
    worker_memory_mb: int = 1024,
    enable_psb: bool = False,
) -> ExportEstimate:
    """Estimate output dimensions, peak RSS, and file size before enqueueing an export job."""
    w = int(plan.output_width)
    h = int(plan.output_height)
    px = w * h
    mp = round(px / 1_000_000.0, 2)
    k = max(1, int(plate_count))

    wants_psd = bool(
        export_format in ("psd_layered", "psd_multichannel")
        or include_psd_layered
        or include_psd_multichannel
    )
    wants_tiff = bool(export_format in ("tiff_plates", "tiff_screens") or include_tiff_screens)
    wants_png = bool(export_format in ("png_plates", "composite_preview") or include_png_plates)

    fits_psd_v1 = w <= PSD_MAX_DIMENSION_PX and h <= PSD_MAX_DIMENSION_PX

    wants_mc = bool(export_format == "psd_multichannel" or include_psd_multichannel)
    # Calibrated from isolated 2500x1794 (11-plate) benchmarks with disk-backed memmaps (>16 MP):
    #   - 77.9 MP psd_layered:      +941 MB peak RSS above idle (+570 MB private commit)
    #   - 77.9 MP psd_multichannel: +1,510 MB peak RSS above idle (+1,219 MB private commit)
    #   - 311 MP / 1.25 GP 1-bit TIFF streams via libvips (end RSS 69-133 MB).
    if px <= _MEMMAP_RESAMPLE_PIXELS:
        resample_overhead_mb = (px * 6) / 1_048_576.0
        codec_mb = (px * (4 if wants_psd else 2)) / 1_048_576.0
    elif wants_mc:
        resample_overhead_mb = 120.0 + (px * 4.0) / 1_048_576.0
        codec_mb = 150.0 + (px * 14.0) / 1_048_576.0
    elif wants_psd:
        resample_overhead_mb = 100.0 + (px * 3.0) / 1_048_576.0
        codec_mb = 100.0 + (px * 8.0) / 1_048_576.0
    else:
        resample_overhead_mb = 96.0 + (px * 0.6) / 1_048_576.0
        codec_mb = 120.0 + (px * 0.8) / 1_048_576.0

    # Conservative compressed size estimates (binary textile screens compress heavily).
    est_bytes = 0
    if wants_psd:
        per_channel_bytes = max(65_536, int(px * 0.08))
        if export_format == "psd_layered" or include_psd_layered:
            est_bytes += per_channel_bytes * (k + 4)
        if export_format == "psd_multichannel" or include_psd_multichannel:
            est_bytes += per_channel_bytes * k
    if wants_tiff:
        est_bytes += max(16_384, int(px * 0.015)) * k
    if wants_png:
        est_bytes += max(16_384, int(px * 0.02)) * k
    if est_bytes == 0:
        est_bytes = max(16_384, int(px * 0.04))

    est_ram_mb = round(_BASE_WORKER_RSS_MB + resample_overhead_mb + codec_mb)

    error_code: str | None = None
    blocking_reason: str | None = None
    recommendation: str | None = None

    if wants_psd and not fits_psd_v1 and not enable_psb:
        error_code = "PSD_DIMENSIONS_EXCEED_LIMIT"
        blocking_reason = (
            f"At {plan.target_dpi:.0f} dpi (source {plan.source_dpi_x:.0f} dpi), output would be "
            f"{w:,} x {h:,} px ({mp:.1f} MP), exceeding Adobe classic PSD (8BPS v1) limit of "
            f"{PSD_MAX_DIMENSION_PX:,} x {PSD_MAX_DIMENSION_PX:,} px."
        )
        recommendation = (
            "Enter the artwork's real source DPI / physical print size, switch to 1-bit TIFF "
            "engraving screens (BigTIFF), or choose a lower output DPI (e.g. Original or 300 dpi)."
        )
    elif px > max_output_megapixels * 1_000_000:
        error_code = "EXPORT_OUTPUT_TOO_LARGE"
        blocking_reason = (
            f"At {plan.target_dpi:.0f} dpi (source {plan.source_dpi_x:.0f} dpi), output would be "
            f"{w:,} x {h:,} px ({mp:.1f} MP), above the configured {max_output_megapixels:.0f} MP "
            "limit."
        )
        recommendation = (
            "Enter the artwork's real source DPI / print size or choose a lower output DPI."
        )
    elif wants_psd and est_bytes > min(max_output_bytes, PSD_MAX_CLASSIC_BYTES) and not enable_psb:
        error_code = "PSD_FILE_TOO_LARGE"
        blocking_reason = (
            f"Estimated PSD output ({est_bytes / 1_000_000:.0f} MB) exceeds the safe classic PSD "
            "file limit."
        )
        recommendation = (
            "Use 1-bit TIFF screens, enter a higher real source DPI, or choose a lower output DPI."
        )
    elif est_bytes > max_output_bytes:
        error_code = "EXPORT_FILE_TOO_LARGE"
        blocking_reason = (
            f"Estimated export size ({est_bytes / 1_000_000:.0f} MB) exceeds the configured "
            f"{max_output_bytes / 1_000_000:.0f} MB limit."
        )
        recommendation = "Choose a lower output DPI or enter the artwork's real source DPI."
    elif worker_memory_mb > 0 and est_ram_mb > int(worker_memory_mb * 0.92):
        error_code = "EXPORT_MEMORY_BUDGET_EXCEEDED"
        blocking_reason = (
            f"At {plan.target_dpi:.0f} dpi ({w:,} x {h:,} px, {mp:.1f} MP), estimated peak RAM "
            f"(~{est_ram_mb} MB) exceeds the configured worker budget ({worker_memory_mb} MB)."
        )
        recommendation = (
            "Choose Native or a lower DPI, enter the real source DPI / print size, export 1-bit "
            "TIFF screens, or allocate more RAM to the worker service."
        )

    return ExportEstimate(
        output_width=w,
        output_height=h,
        output_dpi_x=round(float(plan.output_dpi_x), 2),
        output_dpi_y=round(float(plan.output_dpi_y), 2),
        megapixels=mp,
        estimated_peak_ram_mb=est_ram_mb,
        estimated_file_bytes=est_bytes,
        fits_psd_v1=fits_psd_v1,
        allowed=error_code is None,
        error_code=error_code,
        blocking_reason=blocking_reason,
        recommendation=recommendation,
    )

SupportedDeliverableKind = Literal[
    "png_plates",
    "composite_preview",
    "psd_layered",
    "psd_multichannel",
    "tiff_screens",
    "json_manifest",
    "csv_manifest",
]


@dataclass(frozen=True)
class ExportFormatCapability:
    """Explicitly enabled or disabled deliverable format per SRS & CONF-05."""

    format_key: str
    label: str
    description: str
    enabled: bool
    disabled_reason: str | None = None
    is_option: bool = True


def get_export_format_capabilities(
    *,
    enable_psd_export: bool = True,
    enable_psd_multichannel_export: bool = True,
    enable_tiff_export: bool = True,
) -> list[ExportFormatCapability]:
    """Return approved MVP/R2 formats and explicitly gated/disabled future formats."""
    return [
        ExportFormatCapability(
            format_key="png_plates",
            label="Aligned PNG Plates",
            description=(
                "Individual black-on-white mask PNG and RGBA colour layer PNG for every plate, "
                "sharing identical canvas dimensions and (0, 0) registration."
            ),
            enabled=True,
        ),
        ExportFormatCapability(
            format_key="composite_preview",
            label="Composite Preview PNG",
            description="Aligned RGBA composite preview reconstructed strictly from saved plates.",
            enabled=True,
        ),
        ExportFormatCapability(
            format_key="psd_layered",
            label="Photoshop PSD (.psd)",
            description=(
                "Adobe Photoshop 8-bit RGB .psd at the production resolution with one named, "
                "hard-edged layer per ink (no seams or halos between neighbouring colours) and, "
                "by default, one named spot channel per ink holding exactly the screen to engrave."
            ),
            enabled=enable_psd_export,
            disabled_reason=(
                None
                if enable_psd_export
                else (
                    "Layered PSD export is disabled by server configuration "
                    "(ENABLE_PSD_EXPORT=false)."
                )
            ),
        ),
        ExportFormatCapability(
            format_key="json_manifest",
            label="JSON Manifest",
            description=(
                "Structured production metadata (job, revision, plates, colour values, dimensions, "
                "algorithm version, and timestamp)."
            ),
            enabled=True,
        ),
        ExportFormatCapability(
            format_key="csv_manifest",
            label="CSV Manifest",
            description="Spreadsheet-compatible per-plate metadata table.",
            enabled=True,
        ),
        ExportFormatCapability(
            format_key="zip_bundle",
            label="ZIP Package Bundle",
            description="Complete validated archive combining selected deliverables and manifests.",
            enabled=True,
        ),
        ExportFormatCapability(
            format_key="tiff_plates",
            label="1-bit TIFF Screens (engraving)",
            description=(
                "One 1-bit TIFF per rotary screen at the production resolution (e.g. 300 dpi), "
                "CCITT Group 4 / LZW / uncompressed, ink black-on-white or inverted, with "
                "optional trapping (lighter inks spread under darker ones)."
            ),
            enabled=enable_tiff_export,
            disabled_reason=(
                None
                if enable_tiff_export
                else (
                    "TIFF screen export is disabled by server configuration "
                    "(ENABLE_TIFF_EXPORT=false)."
                )
            ),
        ),
        ExportFormatCapability(
            format_key="psd_multichannel",
            label="Multichannel Spot-Channel PSD (.psd)",
            description=(
                "Adobe Photoshop Multichannel (ColorMode=7) .psd placing every separated "
                "production ink directly as a named Spot Ink Channel in the Channels panel "
                "(FR-EXP-012); generic spot channels, not a machine-ready RIP screen positive."
            ),
            enabled=enable_psd_multichannel_export,
            disabled_reason=(
                None
                if enable_psd_multichannel_export
                else (
                    "Multichannel spot-channel PSD export is disabled by server configuration "
                    "(ENABLE_PSD_MULTICHANNEL_EXPORT=false)."
                )
            ),
        ),
    ]


@dataclass(frozen=True)
class ExportPlateInput:
    """Immutable saved revision plate input passed to export adapters."""

    plate_id: str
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
    mask_png_bytes: bytes


@dataclass(frozen=True)
class RevisionExportRequestData:
    """Complete immutable revision context required by export adapters."""

    job_id: str
    project_name: str
    job_name: str
    revision_id: str
    revision_number: int
    source_checksum_sha256: str
    preflight_report_id: str | None
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    dpi_x: float | None
    dpi_y: float | None
    algorithm_name: str
    algorithm_version: str
    processing_settings: dict[str, Any]
    plates: list[ExportPlateInput]
    export_format: str
    include_png_plates: bool = True
    include_composite: bool = True
    include_psd_layered: bool = False
    include_psd_multichannel: bool = False
    include_json_manifest: bool = True
    include_csv_manifest: bool = True
    include_zip_bundle: bool = True
    psd_include_background: bool = False
    # Layered PSD: also write one named spot channel per ink (print-ready Photoshop file).
    psd_spot_channels: bool = False
    psd_spot_solidity: int = 85
    psd_spot_channel_mode: SpotChannelMode = "multichannel"
    # Print-ready PSD: anti-aliased layer edges for viewing (each layer at 50 % is still
    # exactly its screen; spot channels and TIFFs always stay hard).
    psd_soft_layer_edges: bool = True
    include_tiff_screens: bool = False
    tiff_compression: TiffCompression = "group4"
    tiff_polarity: TiffPolarity = "ink_black"
    # Trapping width in pixels applied to every production deliverable (0 = knock-out).
    trap_px: int = 0
    enable_psd_export: bool = True
    enable_psd_multichannel_export: bool = True
    enable_tiff_export: bool = True
    # Production resolution: every deliverable is rendered at this dpi at the artwork's
    # physical print size (None = the separation's native resolution).
    output_dpi: float | None = None
    # Source resolution to assume instead of the file's embedded dpi (sets print size).
    source_dpi_override: float | None = None
    # Canvas pixels per source pixel when the screens were rebuilt at a working resolution.
    source_pixel_scale: float = 1.0
    max_output_megapixels: float = DEFAULT_MAX_OUTPUT_MEGAPIXELS
    # Decoded source artwork (canvas-sized sRGB) used to place screen edges with
    # sub-pixel accuracy when resampling; optional.
    guide_rgb: NDArray[np.uint8] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class ExportDeliverableFile:
    """Single generated deliverable artifact verified in memory prior to storage."""

    archive_path: str
    mime_type: str
    content: bytes
    checksum_sha256: str
    width: int | None = None
    height: int | None = None
    kind: str = "deliverable"


@dataclass(frozen=True)
class ExportBuildContext:
    """Computed plate pixel counts and shared file lists available to manifest adapters."""

    request: RevisionExportRequestData
    exported_at_iso: str
    plate_stats: list[dict[str, Any]]
    generated_files: list[ExportDeliverableFile] = field(default_factory=list)
    output_resolution: dict[str, Any] | None = None
    # Reports the share of a long step that is done (0..1) under a stage name.
    progress: "ExportProgress | None" = None

    def report(self, stage: str, fraction: float) -> None:
        if self.progress is not None:
            self.progress(stage, max(0.0, min(1.0, fraction)))


#: Called as `progress(stage, fraction)`: `stage` names the step running, `fraction` is the
#: share of the whole export done so far (0..1).
ExportProgress = Callable[[str, float], None]

# Share of the whole export each step ends at (the PSD layers are the long part).
_P_RESAMPLED = 0.25
_P_STATS = 0.3
_P_DELIVERABLES = 0.85
_P_VERIFIED = 0.97


class ExportAdapter(Protocol):
    """Pluggable export format adapter operating on validated revision plate state."""

    format_key: str

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]: ...


def _wants_tiff(req: "RevisionExportRequestData") -> bool:
    return bool(req.include_tiff_screens or req.export_format == "tiff_plates")


def _slug_name(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return cleaned[:48] or "plate"


def _save_pil_png(
    img: Image.Image,
    *,
    dpi_x: float | None,
    dpi_y: float | None,
) -> bytes:
    out = io.BytesIO()
    if dpi_x is not None and dpi_y is not None and dpi_x > 0 and dpi_y > 0:
        img.save(out, format="PNG", compress_level=4, dpi=(float(dpi_x), float(dpi_y)))
    else:
        img.save(out, format="PNG", compress_level=4)
    return out.getvalue()


def _make_deliverable(
    archive_path: str,
    mime_type: str,
    content: bytes,
    *,
    width: int | None = None,
    height: int | None = None,
    kind: str,
) -> ExportDeliverableFile:
    return ExportDeliverableFile(
        archive_path=archive_path,
        mime_type=mime_type,
        content=content,
        checksum_sha256=hashlib.sha256(content).hexdigest(),
        width=width,
        height=height,
        kind=kind,
    )


class PngPlatesExportAdapter:
    """Renders aligned binary film mask PNG and RGBA colour layer PNG for every plate."""

    format_key = "png_plates"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        w, h = req.canvas_width, req.canvas_height
        files: list[ExportDeliverableFile] = []

        for idx, plate in enumerate(req.plates):
            mask_u8 = decode_plate_mask_alpha_png(
                plate.mask_png_bytes,
                expected_width=w,
                expected_height=h,
            )
            slug = f"{idx + 1:02d}_{_slug_name(plate.name)}"

            # Black-on-white mask PNG (0 = 100% ink, 255 = paper) preserving binary & soft alpha.
            mask_gray = (255 - mask_u8).astype(np.uint8)
            mask_img = Image.fromarray(mask_gray)
            try:
                mask_png = _save_pil_png(mask_img, dpi_x=req.dpi_x, dpi_y=req.dpi_y)
            finally:
                mask_img.close()
                del mask_gray
            mask_path = f"plates/{slug}_mask.png"

            # Encode tinted RGBA directly from already-decoded alpha mask
            rgba = np.zeros((h, w, 4), dtype=np.uint8)
            active = mask_u8 > 0
            if np.any(active):
                rgba[active, 0] = int(plate.rgb_r)
                rgba[active, 1] = int(plate.rgb_g)
                rgba[active, 2] = int(plate.rgb_b)
                rgba[active, 3] = mask_u8[active]
            del mask_u8, active
            colour_img = Image.fromarray(rgba)
            try:
                colour_png = _save_pil_png(colour_img, dpi_x=req.dpi_x, dpi_y=req.dpi_y)
            finally:
                colour_img.close()
                del rgba
            colour_path = f"plates/{slug}_colour.png"

            files.append(
                _make_deliverable(
                    mask_path,
                    "image/png",
                    mask_png,
                    width=w,
                    height=h,
                    kind="plate_mask_png",
                )
            )
            files.append(
                _make_deliverable(
                    colour_path,
                    "image/png",
                    colour_png,
                    width=w,
                    height=h,
                    kind="plate_colour_png",
                )
            )
            ctx.plate_stats[idx]["files"].extend([mask_path, colour_path])

        return files


class CompositePreviewExportAdapter:
    """Reconstructs aligned composite RGBA PNG strictly from saved plate masks."""

    format_key = "composite_preview"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        w, h = req.canvas_width, req.canvas_height
        comp_rgba = np.zeros((h, w, 4), dtype=np.uint8)
        comp_f: np.ndarray | None = None
        comp_a_f: np.ndarray | None = None
        ordered_plates = sorted(req.plates, key=lambda item: item.sort_order)
        for plate in reversed(ordered_plates):
            if not plate.is_visible:
                continue
            mask_u8 = decode_plate_mask_alpha_png(
                plate.mask_png_bytes,
                expected_width=w,
                expected_height=h,
            )
            has_soft = bool(np.any((mask_u8 > 0) & (mask_u8 < 255)))
            if has_soft and comp_f is None:
                comp_f = comp_rgba[:, :, :3].astype(np.float32)
                comp_a_f = comp_rgba[:, :, 3].astype(np.float32) / 255.0
            if comp_f is not None and comp_a_f is not None:
                af = (mask_u8.astype(np.float32) / 255.0)[:, :, None]
                lrgb = np.array([plate.rgb_r, plate.rgb_g, plate.rgb_b], dtype=np.float32)[
                    None, None, :
                ]
                comp_f = lrgb * af + comp_f * (1.0 - af)
                comp_a_f = af[:, :, 0] + comp_a_f * (1.0 - af[:, :, 0])
            elif np.any(mask_u8 > 0):
                comp_rgba[mask_u8 > 0] = [
                    int(plate.rgb_r),
                    int(plate.rgb_g),
                    int(plate.rgb_b),
                    255,
                ]
            del mask_u8
        if comp_f is not None and comp_a_f is not None:
            comp_rgba[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
            comp_rgba[:, :, 3] = np.clip(np.rint(comp_a_f * 255.0), 0, 255).astype(np.uint8)
            del comp_f, comp_a_f
        comp_img = Image.fromarray(comp_rgba)
        try:
            comp_png = _save_pil_png(comp_img, dpi_x=req.dpi_x, dpi_y=req.dpi_y)
        finally:
            comp_img.close()
            del comp_rgba
        return [
            _make_deliverable(
                "composite_preview.png",
                "image/png",
                comp_png,
                width=w,
                height=h,
                kind="composite_png",
            )
        ]


def _plate_specs_from_request(req: RevisionExportRequestData) -> list[PsdLayerSpec]:
    """Convert ordered export plates into PSD layer/channel specifications."""
    return [
        PsdLayerSpec(
            name=plate.name,
            colour_hex=plate.colour_hex,
            rgb_r=plate.rgb_r,
            rgb_g=plate.rgb_g,
            rgb_b=plate.rgb_b,
            is_visible=plate.is_visible,
            sort_order=plate.sort_order,
            mask_png_bytes=plate.mask_png_bytes,
        )
        for plate in req.plates
    ]


def _psd_deliverable_result(
    ctx: ExportBuildContext,
    *,
    archive_path: str,
    psd_bytes: bytes,
    kind: SupportedDeliverableKind,
) -> list[ExportDeliverableFile]:
    req = ctx.request
    for item in ctx.plate_stats:
        item["files"].append(archive_path)
    return [
        _make_deliverable(
            archive_path,
            PSD_MIME_TYPE,
            psd_bytes,
            width=req.canvas_width,
            height=req.canvas_height,
            kind=kind,
        )
    ]


class LayeredPsdExportAdapter:
    """Renders an Adobe Photoshop-compatible 8-bit Layered RGB PSD (`8BPS`)."""

    format_key = "psd_layered"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        if req.psd_spot_channels:
            ordered = sorted(req.plates, key=lambda p: p.sort_order)
            # With trapping the lighter ink spreads under the darker one, so the darker
            # layer has to sit above it for the file to look like the print.
            stack = (
                trap_order([(p.rgb_r, p.rgb_g, p.rgb_b) for p in ordered])
                if req.trap_px > 0
                else None
            )
            psd_bytes = build_print_ready_psd(
                canvas_width=req.canvas_width,
                canvas_height=req.canvas_height,
                plates=_plate_specs_from_request(req),
                dpi_x=req.dpi_x,
                dpi_y=req.dpi_y,
                layer_stack_top_to_bottom=stack,
                soft_layer_edges=req.psd_soft_layer_edges,
                progress=lambda f: ctx.report(
                    "building_photoshop_layers",
                    _P_STATS + f * (_P_DELIVERABLES - _P_STATS) * _psd_share(req),
                ),
            )
        else:
            psd_bytes = build_layered_rgb_psd(
                canvas_width=req.canvas_width,
                canvas_height=req.canvas_height,
                plates=_plate_specs_from_request(req),
                dpi_x=req.dpi_x,
                dpi_y=req.dpi_y,
                include_background_reference=req.psd_include_background,
            )
        slug = _slug_name(req.job_name)
        return _psd_deliverable_result(
            ctx,
            archive_path=f"{slug}_rev{req.revision_number}_layered.psd",
            psd_bytes=psd_bytes,
            kind="psd_layered",
        )


class MultichannelPsdExportAdapter:
    """Renders an 8-bit Multichannel / Spot-Channel PSD (`8BPS`) for Channels panel workflows."""

    format_key = "psd_multichannel"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        psd_bytes = build_multichannel_spot_psd(
            canvas_width=req.canvas_width,
            canvas_height=req.canvas_height,
            plates=_plate_specs_from_request(req),
            dpi_x=req.dpi_x,
            dpi_y=req.dpi_y,
            spot_solidity=req.psd_spot_solidity,
            spot_channel_mode=req.psd_spot_channel_mode,
        )
        slug = _slug_name(req.job_name)
        return _psd_deliverable_result(
            ctx,
            archive_path=f"{slug}_rev{req.revision_number}_multichannel_spot.psd",
            psd_bytes=psd_bytes,
            kind="psd_multichannel",
        )


class TiffScreensExportAdapter:
    """Renders one 1-bit TIFF per rotary screen (engraver input), aligned at (0, 0)."""

    format_key = "tiff_screens"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        w, h = req.canvas_width, req.canvas_height
        files: list[ExportDeliverableFile] = []
        with tempfile.TemporaryDirectory(prefix="ts_tiff_out_") as tmp_dir:
            for idx, plate in enumerate(req.plates):
                mask_u8 = decode_plate_mask_alpha_png(
                    plate.mask_png_bytes, expected_width=w, expected_height=h
                )
                if w * h > _MEMMAP_RESAMPLE_PIXELS:
                    out_tif = Path(tmp_dir) / f"screen_{idx:02d}.tif"
                    encode_1bit_tiff_to_file(
                        mask_u8,
                        out_tif,
                        dpi_x=req.dpi_x,
                        dpi_y=req.dpi_y,
                        compression=req.tiff_compression,
                        polarity=req.tiff_polarity,
                    )
                    tif = out_tif.read_bytes()
                    out_tif.unlink(missing_ok=True)
                else:
                    tif = encode_1bit_tiff(
                        mask_u8,
                        dpi_x=req.dpi_x,
                        dpi_y=req.dpi_y,
                        compression=req.tiff_compression,
                        polarity=req.tiff_polarity,
                    )
                del mask_u8
                path = f"screens/{idx + 1:02d}_{_slug_name(plate.name)}.tif"
                files.append(
                    _make_deliverable(
                        path, TIFF_MIME_TYPE, tif, width=w, height=h, kind="tiff_screen"
                    )
                )
                ctx.plate_stats[idx]["files"].append(path)
        return files


def _encode_mask_png(mask_u8: NDArray[np.uint8]) -> bytes:
    img = Image.fromarray(np.ascontiguousarray(mask_u8, dtype=np.uint8))
    try:
        out = io.BytesIO()
        img.save(out, format="PNG", compress_level=6)
        return out.getvalue()
    finally:
        img.close()


def _apply_trapping_to_plates(
    plates: list[ExportPlateInput], *, width: int, height: int, trap_px: int
) -> list[ExportPlateInput]:
    """Return plates whose masks carry `trap_px` of lighter-under-darker spread."""
    if trap_px <= 0 or len(plates) < 2:
        return plates
    rgbs = [(p.rgb_r, p.rgb_g, p.rgb_b) for p in plates]
    new_bytes: dict[int, bytes] = {}

    def _load(i: int) -> NDArray[np.uint8]:
        return decode_plate_mask_alpha_png(
            plates[i].mask_png_bytes, expected_width=width, expected_height=height
        )

    def _store(i: int, m: NDArray[np.uint8]) -> None:
        new_bytes[i] = _encode_mask_png(m)

    apply_trapping(None, rgbs, trap_px, load_mask=_load, store_mask=_store)
    return [
        replace(p, mask_png_bytes=new_bytes.get(i, p.mask_png_bytes)) for i, p in enumerate(plates)
    ]


def _psd_share(req: RevisionExportRequestData) -> float:
    """Share of the deliverable phase the print PSD takes (TIFFs and PNGs are quick)."""
    return 0.85 if (_wants_tiff(req) or req.include_png_plates) else 1.0


def _encode_plate_png_from_label_map(
    up: NDArray[np.int16] | np.memmap[Any, np.dtype[np.int16]],
    plate_index: int,
    *,
    out_w: int,
    out_h: int,
    tmp_dir: Path | None,
) -> tuple[bytes, int]:
    """Count ink pixels and encode one binary mask PNG without extra full-canvas heap copies."""
    if out_w * out_h <= _MEMMAP_RESAMPLE_PIXELS:
        sel = up == plate_index
        fg_count = int(np.count_nonzero(sel))
        m = np.where(sel, np.uint8(255), np.uint8(0))
        del sel
        png = _encode_mask_png(m)
        del m
        return png, fg_count

    fd, raw_name = tempfile.mkstemp(prefix="ts_msk_", suffix=".raw", dir=tmp_dir)
    os.close(fd)
    raw_path = Path(raw_name)
    fg_count = 0
    strip_h = max(64, min(512, 4_000_000 // max(1, out_w)))
    try:
        with raw_path.open("wb") as fh:
            for y0 in range(0, out_h, strip_h):
                y1 = min(out_h, y0 + strip_h)
                sel = up[y0:y1] == plate_index
                fg_count += int(np.count_nonzero(sel))
                fh.write(np.where(sel, np.uint8(255), np.uint8(0)).tobytes())
        prev_cache = pyvips.cache_get_max()
        pyvips.cache_set_max(0)
        try:
            v_img = pyvips.Image.rawload(str(raw_path), out_w, out_h, 1, access="sequential")
            try:
                png_bytes = bytes(v_img.write_to_buffer(".png", compression=6))
            finally:
                v_img.invalidate()
                del v_img
                gc.collect()
        finally:
            pyvips.cache_set_max(prev_cache)
        return png_bytes, fg_count
    finally:
        raw_path.unlink(missing_ok=True)


def _resample_plates_for_output(
    req: RevisionExportRequestData,
    plates: list[ExportPlateInput],
    plan: ResolutionPlan,
) -> tuple[list[ExportPlateInput], str, list[int] | None]:
    """
    Re-render every screen at the production resolution in one shared label map, so the
    screens stay mutually exclusive and in register (see `engines.separation.resolution`).
    Uses disk-backed memmaps above 16 MP so 300/600/1200 dpi exports stay bounded in RAM.
    """
    w, h = req.canvas_width, req.canvas_height
    out_w, out_h = plan.output_width, plan.output_height
    masks = [
        decode_plate_mask_alpha_png(p.mask_png_bytes, expected_width=w, expected_height=h)
        for p in plates
    ]
    binary = all(not np.any((m > 0) & (m < 255)) for m in masks)
    if binary:
        labels = labels_from_plate_masks(masks)
        del masks
        guide = req.guide_rgb
        if guide is not None and guide.shape[:2] != (h, w):
            guide = None
        use_memmap = (out_w * out_h) > _MEMMAP_RESAMPLE_PIXELS
        if use_memmap:
            with tempfile.TemporaryDirectory(prefix="ts_resamp_") as tmp_dir_s:
                tmp_dir = Path(tmp_dir_s)
                up_mm, lbl_path = upscale_label_map_to_memmap(
                    labels,
                    out_w,
                    out_h,
                    guide_rgb=guide,
                    ink_rgbs=[(p.rgb_r, p.rgb_g, p.rgb_b) for p in plates],
                    tmp_dir=tmp_dir,
                )
                del labels
                try:
                    counts: list[int] = [0] * len(plates)
                    new_bytes: list[bytes] = []
                    for i in range(len(plates)):
                        png_bytes, fg_count = _encode_plate_png_from_label_map(
                            up_mm, i, out_w=out_w, out_h=out_h, tmp_dir=tmp_dir
                        )
                        counts[i] = fg_count
                        new_bytes.append(png_bytes)
                finally:
                    mmap_obj = getattr(up_mm, "_mmap", None)
                    del up_mm
                    if mmap_obj is not None:
                        mmap_obj.close()
                    gc.collect()
                    lbl_path.unlink(missing_ok=True)
        else:
            up = upscale_label_map(
                labels,
                out_w,
                out_h,
                guide_rgb=guide,
                ink_rgbs=[(p.rgb_r, p.rgb_g, p.rgb_b) for p in plates],
            )
            del labels
            counts = [0] * len(plates)
            new_bytes = []
            for i in range(len(plates)):
                png_bytes, fg_count = _encode_plate_png_from_label_map(
                    up, i, out_w=out_w, out_h=out_h, tmp_dir=None
                )
                counts[i] = fg_count
                new_bytes.append(png_bytes)
            del up
        method = RESAMPLE_METHOD_GUIDED if guide is not None else RESAMPLE_METHOD_SMOOTH
        known_counts: list[int] | None = counts
    else:
        new_bytes = [_encode_mask_png(upscale_soft_mask(m, out_w, out_h)) for m in masks]
        method = "bicubic_soft_mask_resample"
        known_counts = None
    ox = round(req.origin_x * plan.scale_x)
    oy = round(req.origin_y * plan.scale_y)
    return [
        replace(
            p,
            canvas_width=out_w,
            canvas_height=out_h,
            origin_x=ox,
            origin_y=oy,
            mask_png_bytes=b,
        )
        for p, b in zip(plates, new_bytes, strict=True)
    ], method, known_counts


def build_manifest_payload(ctx: ExportBuildContext) -> dict[str, Any]:
    """Build sanitized JSON manifest payload (`SRS FR-EXP-004/005`, `TAD §10.3`)."""
    req = ctx.request
    canvas_meta: dict[str, Any] = {
        "width": req.canvas_width,
        "height": req.canvas_height,
        "origin_x": req.origin_x,
        "origin_y": req.origin_y,
    }
    if req.dpi_x is not None and req.dpi_y is not None and req.dpi_x > 0 and req.dpi_y > 0:
        canvas_meta["dpi_x"] = round(float(req.dpi_x), 2)
        canvas_meta["dpi_y"] = round(float(req.dpi_y), 2)

    payload: dict[str, Any] = {
        "manifest_version": "1.0",
        "disclaimer": (
            "Generic raster deliverables and colour metadata for review only; "
            "not certified machine-ready positives."
        ),
        "job_id": req.job_id,
        "project_name": req.project_name,
        "job_name": req.job_name,
        "revision_id": req.revision_id,
        "revision_number": req.revision_number,
        "source_checksum_sha256": req.source_checksum_sha256,
        "preflight_report_id": req.preflight_report_id,
        "export_format": req.export_format,
        "deliverable_options": {
            "include_png_plates": req.include_png_plates,
            "include_composite": req.include_composite,
            "include_psd_layered": req.include_psd_layered,
            "psd_include_background": req.psd_include_background,
            "psd_spot_channels": req.psd_spot_channels,
            "include_psd_multichannel": req.include_psd_multichannel,
            "psd_spot_solidity": req.psd_spot_solidity,
            "psd_spot_channel_mode": req.psd_spot_channel_mode,
            "psd_soft_layer_edges": req.psd_soft_layer_edges,
            "include_tiff_screens": req.include_tiff_screens,
            "tiff_compression": req.tiff_compression,
            "tiff_polarity": req.tiff_polarity,
            "trap_px": req.trap_px,
            "include_json_manifest": req.include_json_manifest,
            "include_csv_manifest": req.include_csv_manifest,
            "include_zip_bundle": req.include_zip_bundle,
        },
        "canvas": canvas_meta,
        "algorithm_name": req.algorithm_name,
        "algorithm_version": req.algorithm_version,
        "export_engine_version": EXPORT_ENGINE_VERSION,
        "processing_settings": dict(req.processing_settings),
        "exported_at": ctx.exported_at_iso,
        "plates": ctx.plate_stats,
        "deliverables": [
            {
                "archive_path": item.archive_path,
                "mime_type": item.mime_type,
                "kind": item.kind,
                "byte_size": len(item.content),
                "checksum_sha256": item.checksum_sha256,
                "width": item.width,
                "height": item.height,
            }
            for item in ctx.generated_files
        ],
    }
    if ctx.output_resolution is not None:
        payload["output_resolution"] = ctx.output_resolution
    payload["rotary_screens"] = {
        "screen_count": len(req.plates),
        "trapping": (
            {
                "trap_px": req.trap_px,
                "rule": "lighter_ink_spreads_under_darker",
                "spread_order_dark_to_light": [
                    req.plates[i].name
                    for i in trap_order([(p.rgb_r, p.rgb_g, p.rgb_b) for p in req.plates])
                ],
            }
            if req.trap_px > 0
            else {"trap_px": 0, "rule": "knock_out"}
        ),
    }
    if _wants_tiff(req):
        payload["rotary_screens"]["tiff"] = {
            "bit_depth": 1,
            "compression": req.tiff_compression,
            "polarity": req.tiff_polarity,
            "dpi": canvas_meta.get("dpi_x"),
        }
    if req.psd_spot_channels and (req.include_psd_layered or req.export_format == "psd_layered"):
        payload["psd_print_ready"] = {
            "layers": "one hard-edged layer per ink over a locked white paper layer",
            "spot_channels": "one per ink, exactly the engraved screen",
            "ink_polarity": "0_is_100pct_ink",
            "spot_solidity": PRINT_PSD_SPOT_SOLIDITY,
            "layer_stack": "darkest_on_top" if req.trap_px > 0 else "screen_order",
        }
    if req.include_psd_multichannel or req.export_format == "psd_multichannel":
        payload["psd_spot_workflow"] = {
            "workflow_mode": (
                "multichannel_spot_channels"
                if req.psd_spot_channel_mode == "multichannel"
                else "rgb_plus_spot_channels"
            ),
            "ink_polarity": "0_is_100pct_ink",
            "spot_solidity": req.psd_spot_solidity,
        }
    return payload


class JsonManifestExportAdapter:
    """Generates formatted UTF-8 JSON deliverable manifest."""

    format_key = "json_manifest"

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        payload = build_manifest_payload(ctx)
        content = json.dumps(payload, indent=2, sort_keys=False).encode("utf-8")
        return [
            _make_deliverable(
                "manifest.json",
                "application/json",
                content,
                kind="json_manifest",
            )
        ]


class CsvManifestExportAdapter:
    """Generates UTF-8 CSV plate inventory manifest (`SRS FR-EXP-004/005`)."""

    format_key = "csv_manifest"

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "job_id",
        "project_name",
        "revision_id",
        "revision_number",
        "plate_index",
        "plate_id",
        "plate_name",
        "colour_hex",
        "rgb_r",
        "rgb_g",
        "rgb_b",
        "canvas_width",
        "canvas_height",
        "origin_x",
        "origin_y",
        "dpi_x",
        "dpi_y",
        "is_visible",
        "foreground_pixels",
        "coverage_percent",
        "algorithm_version",
        "preflight_report_id",
        "exported_at",
        "files",
    )

    def render(self, ctx: ExportBuildContext) -> list[ExportDeliverableFile]:
        req = ctx.request
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=self._COLUMNS, lineterminator="\n")
        writer.writeheader()
        dpi_x_str = f"{req.dpi_x:.2f}" if req.dpi_x is not None and req.dpi_x > 0 else ""
        dpi_y_str = f"{req.dpi_y:.2f}" if req.dpi_y is not None and req.dpi_y > 0 else ""

        for row in ctx.plate_stats:
            rgb = row["rgb"]
            writer.writerow(
                {
                    "job_id": req.job_id,
                    "project_name": req.project_name,
                    "revision_id": req.revision_id,
                    "revision_number": req.revision_number,
                    "plate_index": row["plate_index"],
                    "plate_id": row["plate_id"],
                    "plate_name": row["name"],
                    "colour_hex": row["colour_hex"],
                    "rgb_r": rgb[0],
                    "rgb_g": rgb[1],
                    "rgb_b": rgb[2],
                    "canvas_width": row["canvas_width"],
                    "canvas_height": row["canvas_height"],
                    "origin_x": row["origin_x"],
                    "origin_y": row["origin_y"],
                    "dpi_x": dpi_x_str,
                    "dpi_y": dpi_y_str,
                    "is_visible": str(row["is_visible"]).lower(),
                    "foreground_pixels": row["foreground_pixels"],
                    "coverage_percent": row["coverage_percent"],
                    "algorithm_version": req.algorithm_version,
                    "preflight_report_id": req.preflight_report_id or "",
                    "exported_at": ctx.exported_at_iso,
                    "files": ";".join(row["files"]),
                }
            )
        return [
            _make_deliverable(
                "manifest.csv",
                "text/csv",
                buf.getvalue().encode("utf-8"),
                kind="csv_manifest",
            )
        ]


@dataclass(frozen=True)
class RevisionExportBundleResult:
    """Verified, ready-to-store Phase 11 deliverables package and metadata."""

    primary_filename: str
    primary_mime_type: str
    primary_bytes: bytes
    primary_checksum_sha256: str
    json_manifest_bytes: bytes
    csv_manifest_bytes: bytes
    manifest_summary: dict[str, Any]
    deliverable_files_count: int
    algorithm_version: str
    exported_at_iso: str


def _validate_deliverables_and_archive(
    *,
    files: list[ExportDeliverableFile],
    expected_width: int,
    expected_height: int,
    expected_plate_count: int,
    zip_bytes: bytes | None,
    expect_psd_spot_channels: bool = False,
) -> None:
    """Verify every generated PNG, JSON/CSV manifest, and ZIP archive opens without error.

    `expect_psd_spot_channels` marks the layered PSD as the print-ready variant, which must
    carry one spot channel per plate; the legacy preview PSD has none.
    """
    for item in files:
        if not item.content:
            raise SeparationEngineError(
                code="EXPORT_INTEGRITY_FAILED",
                message=f"Generated deliverable '{item.archive_path}' is empty.",
            )
        if item.mime_type == "image/png":
            try:
                with Image.open(io.BytesIO(item.content)) as img:
                    if img.size != (expected_width, expected_height):
                        raise SeparationEngineError(
                            code="EXPORT_DIMENSION_MISMATCH",
                            message=(
                                f"Exported image '{item.archive_path}' dimensions {img.size} "
                                f"do not match expected ({expected_width}, {expected_height})."
                            ),
                        )
                    img.verify()
            except SeparationEngineError:
                raise
            except Exception as exc:
                raise SeparationEngineError(
                    code="EXPORT_INTEGRITY_FAILED",
                    message=f"Exported PNG '{item.archive_path}' failed image validation.",
                ) from exc
        elif item.mime_type == TIFF_MIME_TYPE:
            try:
                with Image.open(io.BytesIO(item.content)) as img:
                    if img.size != (expected_width, expected_height) or img.mode != "1":
                        raise ValueError(f"unexpected TIFF geometry {img.size} / mode {img.mode}")
                    img.load()
            except Exception as exc:
                raise SeparationEngineError(
                    code="EXPORT_INTEGRITY_FAILED",
                    message=f"Exported TIFF screen '{item.archive_path}' failed validation: {exc}",
                ) from exc
        elif item.mime_type == PSD_MIME_TYPE:
            try:
                summary = inspect_psd_bytes(item.content)
                if (summary.width, summary.height) != (expected_width, expected_height):
                    raise SeparationEngineError(
                        code="EXPORT_DIMENSION_MISMATCH",
                        message=(
                            f"Exported PSD '{item.archive_path}' dimensions "
                            f"{(summary.width, summary.height)} do not match expected "
                            f"({expected_width}, {expected_height})."
                        ),
                    )
                if (
                    item.kind == "psd_multichannel"
                    or summary.color_mode == PSD_COLOR_MODE_MULTICHANNEL
                    or (summary.layer_count == 0 and summary.spot_channel_count > 0)
                ):
                    if summary.spot_channel_count < expected_plate_count:
                        raise ValueError(
                            "PSD spot channel count is smaller than exported plate count."
                        )
                elif summary.layer_count < expected_plate_count:
                    raise ValueError("PSD layer count is smaller than exported plate count.")
                elif (
                    expect_psd_spot_channels
                    and item.kind == "psd_layered"
                    and summary.spot_channel_count < expected_plate_count
                ):
                    raise ValueError("Print PSD spot channel count is smaller than plate count.")
            except SeparationEngineError:
                raise
            except Exception as exc:
                raise SeparationEngineError(
                    code="EXPORT_INTEGRITY_FAILED",
                    message=f"Exported PSD '{item.archive_path}' failed structural validation.",
                ) from exc
        elif item.archive_path.endswith(".json"):
            try:
                parsed = json.loads(item.content.decode("utf-8"))
                if (
                    not isinstance(parsed, dict)
                    or len(parsed.get("plates", [])) != expected_plate_count
                ):
                    raise ValueError("Manifest plate count mismatch.")
            except Exception as exc:
                raise SeparationEngineError(
                    code="EXPORT_INTEGRITY_FAILED",
                    message="Generated JSON manifest failed structural validation.",
                ) from exc
        elif item.archive_path.endswith(".csv"):
            try:
                rows = list(csv.DictReader(io.StringIO(item.content.decode("utf-8"))))
                if len(rows) != expected_plate_count:
                    raise ValueError("CSV row count mismatch.")
            except Exception as exc:
                raise SeparationEngineError(
                    code="EXPORT_INTEGRITY_FAILED",
                    message="Generated CSV manifest failed structural validation.",
                ) from exc

    if zip_bytes is not None:
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise ValueError(f"ZIP CRC error in '{bad_member}'.")
                names = set(zf.namelist())
                for item in files:
                    if item.archive_path not in names:
                        raise ValueError(f"Missing expected archive member '{item.archive_path}'.")
        except Exception as exc:
            raise SeparationEngineError(
                code="EXPORT_INTEGRITY_FAILED",
                message=f"Export ZIP integrity validation failed: {exc}",
            ) from exc


def build_validated_revision_export(
    req: RevisionExportRequestData,
    *,
    progress: ExportProgress | None = None,
) -> RevisionExportBundleResult:
    """
    Build, validate, and package revision-locked production deliverables using registered
    format adapters (`SRS FR-EXP-001..012`, `TAD §10`).

    `progress(stage, fraction)` (optional) is told what is running and how much of the
    whole export is done, so a long print-size export can show real progress.
    """

    def report(stage: str, fraction: float) -> None:
        if progress is not None:
            progress(stage, max(0.0, min(1.0, fraction)))

    caps = {
        c.format_key: c
        for c in get_export_format_capabilities(
            enable_psd_export=req.enable_psd_export,
            enable_psd_multichannel_export=req.enable_psd_multichannel_export,
            enable_tiff_export=req.enable_tiff_export,
        )
    }
    cap = caps.get(req.export_format)
    if cap is None or not cap.enabled:
        reason = (
            cap.disabled_reason
            if cap is not None and cap.disabled_reason
            else f"Export format '{req.export_format}' is not enabled."
        )
        raise SeparationEngineError(code="UNSUPPORTED_EXPORT_FORMAT", message=reason)
    if (req.include_psd_layered or req.export_format == "psd_layered") and not caps[
        "psd_layered"
    ].enabled:
        raise SeparationEngineError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=caps["psd_layered"].disabled_reason or "Layered PSD export is not enabled.",
        )
    if (req.include_psd_multichannel or req.export_format == "psd_multichannel") and not caps[
        "psd_multichannel"
    ].enabled:
        raise SeparationEngineError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=caps["psd_multichannel"].disabled_reason
            or "Multichannel spot-channel PSD export is not enabled.",
        )

    if _wants_tiff(req) and not caps["tiff_plates"].enabled:
        raise SeparationEngineError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=caps["tiff_plates"].disabled_reason or "TIFF screen export is not enabled.",
        )
    if not 0 <= int(req.trap_px) <= MAX_TRAP_PX:
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message=f"Trap width must be between 0 and {MAX_TRAP_PX} px.",
        )

    if req.canvas_width <= 0 or req.canvas_height <= 0 or not req.plates:
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message=(
                "Revision must have valid positive dimensions and at least one plate to export."
            ),
        )

    ordered_plates = sorted(req.plates, key=lambda p: p.sort_order)
    for plate in ordered_plates:
        if plate.canvas_width != req.canvas_width or plate.canvas_height != req.canvas_height:
            raise SeparationEngineError(
                code="PLATE_ALIGNMENT_MISMATCH",
                message=(
                    f"Plate '{plate.name}' dimensions ({plate.canvas_width}x{plate.canvas_height}) "
                    f"do not match canvas ({req.canvas_width}x{req.canvas_height})."
                ),
            )
        if plate.origin_x != req.origin_x or plate.origin_y != req.origin_y:
            raise SeparationEngineError(
                code="PLATE_ALIGNMENT_MISMATCH",
                message=(
                    f"Plate '{plate.name}' origin ({plate.origin_x}, {plate.origin_y}) "
                    f"does not match ({req.origin_x}, {req.origin_y})."
                ),
            )

    # Production resolution (e.g. 300 dpi): re-render all screens before any deliverable
    # is built, so every file, the manifest and trapping work at output resolution.
    output_resolution: dict[str, Any] | None = None
    known_counts: list[int] | None = None
    if req.output_dpi is not None:
        try:
            plan = plan_output_resolution(
                req.canvas_width,
                req.canvas_height,
                target_dpi=float(req.output_dpi),
                embedded_dpi_x=req.dpi_x,
                embedded_dpi_y=req.dpi_y,
                source_dpi_override=req.source_dpi_override,
                max_output_megapixels=req.max_output_megapixels,
                source_pixel_scale=req.source_pixel_scale,
            )
        except ResolutionPlanError as exc:
            raise SeparationEngineError(code=exc.code, message=exc.message) from exc
        method: str | None = None
        if plan.resampled:
            report("resampling_screens", 0.02)
            ordered_plates, method, known_counts = _resample_plates_for_output(
                req, ordered_plates, plan
            )
        output_resolution = plan.as_manifest(method=method)
        req = replace(
            req,
            canvas_width=plan.output_width,
            canvas_height=plan.output_height,
            origin_x=ordered_plates[0].origin_x,
            origin_y=ordered_plates[0].origin_y,
            dpi_x=plan.output_dpi_x,
            dpi_y=plan.output_dpi_y,
            plates=ordered_plates,
            guide_rgb=None,
        )

    report("counting_ink", _P_RESAMPLED)
    total_canvas_px = req.canvas_width * req.canvas_height
    plate_stats: list[dict[str, Any]] = []
    for idx, plate in enumerate(ordered_plates):
        if plate.canvas_width != req.canvas_width or plate.canvas_height != req.canvas_height:
            raise SeparationEngineError(
                code="PLATE_ALIGNMENT_MISMATCH",
                message=(
                    f"Plate '{plate.name}' dimensions ({plate.canvas_width}x{plate.canvas_height}) "
                    f"do not match canvas ({req.canvas_width}x{req.canvas_height})."
                ),
            )
        if plate.origin_x != req.origin_x or plate.origin_y != req.origin_y:
            raise SeparationEngineError(
                code="PLATE_ALIGNMENT_MISMATCH",
                message=(
                    f"Plate '{plate.name}' origin ({plate.origin_x}, {plate.origin_y}) "
                    f"does not match ({req.origin_x}, {req.origin_y})."
                ),
            )
        if known_counts is not None and len(known_counts) == len(ordered_plates):
            fg_px = int(known_counts[idx])
        else:
            mask = decode_plate_mask_png(
                plate.mask_png_bytes,
                expected_width=req.canvas_width,
                expected_height=req.canvas_height,
            )
            fg_px = int(np.count_nonzero(mask))
            del mask
        cov_pct = round((fg_px / total_canvas_px) * 100.0, 2) if total_canvas_px > 0 else 0.0
        plate_stats.append(
            {
                "plate_index": idx + 1,
                "plate_id": plate.plate_id,
                "name": plate.name,
                "colour_hex": plate.colour_hex,
                "rgb": [plate.rgb_r, plate.rgb_g, plate.rgb_b],
                "canvas_width": plate.canvas_width,
                "canvas_height": plate.canvas_height,
                "origin_x": plate.origin_x,
                "origin_y": plate.origin_y,
                "is_visible": plate.is_visible,
                "foreground_pixels": fg_px,
                "coverage_percent": cov_pct,
                "files": [],
            }
        )

    # Trapping is applied to the deliverables only (the saved separation stays knock-out).
    production_plates = _apply_trapping_to_plates(
        ordered_plates,
        width=req.canvas_width,
        height=req.canvas_height,
        trap_px=int(req.trap_px),
    )
    ctx = ExportBuildContext(
        request=replace(req, plates=production_plates),
        exported_at_iso=datetime.now(UTC).isoformat(),
        plate_stats=plate_stats,
        output_resolution=output_resolution,
        progress=progress,
    )
    report("building_files", _P_STATS)

    if req.include_png_plates or req.export_format == "png_plates":
        ctx.generated_files.extend(PngPlatesExportAdapter().render(ctx))
    if req.include_composite or req.export_format == "composite_preview":
        ctx.generated_files.extend(CompositePreviewExportAdapter().render(ctx))
    if req.include_psd_layered or req.export_format == "psd_layered":
        ctx.generated_files.extend(LayeredPsdExportAdapter().render(ctx))
    if req.include_psd_multichannel or req.export_format == "psd_multichannel":
        ctx.generated_files.extend(MultichannelPsdExportAdapter().render(ctx))
    if _wants_tiff(req):
        report("writing_tiff_screens", _P_STATS + (_P_DELIVERABLES - _P_STATS) * 0.85)
        ctx.generated_files.extend(TiffScreensExportAdapter().render(ctx))

    csv_file = CsvManifestExportAdapter().render(ctx)[0]
    if req.include_csv_manifest or req.export_format == "csv_manifest":
        ctx.generated_files.append(csv_file)

    json_file = JsonManifestExportAdapter().render(ctx)[0]
    if req.include_json_manifest or req.export_format == "json_manifest":
        ctx.generated_files.append(json_file)

    summary_manifest = build_manifest_payload(ctx)

    slug = _slug_name(req.job_name)
    single_suffix_map = {
        "psd_layered": f"{slug}_rev{req.revision_number}_layered.psd",
        "psd_multichannel": f"{slug}_rev{req.revision_number}_multichannel_spot.psd",
        "json_manifest": f"{slug}_rev{req.revision_number}_manifest.json",
        "csv_manifest": f"{slug}_rev{req.revision_number}_manifest.csv",
        "composite_preview": f"{slug}_rev{req.revision_number}_composite.png",
    }
    if (
        not req.include_zip_bundle
        and len(ctx.generated_files) == 1
        and req.export_format in single_suffix_map
    ):
        single = ctx.generated_files[0]
        report("verifying_files", _P_DELIVERABLES)
        _validate_deliverables_and_archive(
            files=ctx.generated_files,
            expected_width=req.canvas_width,
            expected_height=req.canvas_height,
            expected_plate_count=len(ordered_plates),
            zip_bytes=None,
        )
        report("verified", _P_VERIFIED)
        return RevisionExportBundleResult(
            primary_filename=single_suffix_map[req.export_format],
            primary_mime_type=single.mime_type,
            primary_bytes=single.content,
            primary_checksum_sha256=single.checksum_sha256,
            json_manifest_bytes=json_file.content,
            csv_manifest_bytes=csv_file.content,
            manifest_summary=summary_manifest,
            deliverable_files_count=1,
            algorithm_version=req.algorithm_version,
            exported_at_iso=ctx.exported_at_iso,
        )

    report("packing_zip", _P_DELIVERABLES)
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(ctx.generated_files, key=lambda f: f.archive_path):
            zf.writestr(item.archive_path, item.content)
    zip_bytes = zip_buf.getvalue()

    report("verifying_files", (_P_DELIVERABLES + _P_VERIFIED) / 2)
    _validate_deliverables_and_archive(
        files=ctx.generated_files,
        expected_width=req.canvas_width,
        expected_height=req.canvas_height,
        expected_plate_count=len(ordered_plates),
        zip_bytes=zip_bytes,
        expect_psd_spot_channels=req.psd_spot_channels,
    )
    report("verified", _P_VERIFIED)

    return RevisionExportBundleResult(
        primary_filename=f"{slug}_rev{req.revision_number}_deliverables.zip",
        primary_mime_type="application/zip",
        primary_bytes=zip_bytes,
        primary_checksum_sha256=hashlib.sha256(zip_bytes).hexdigest(),
        json_manifest_bytes=json_file.content,
        csv_manifest_bytes=csv_file.content,
        manifest_summary=summary_manifest,
        deliverable_files_count=len(ctx.generated_files),
        algorithm_version=req.algorithm_version,
        exported_at_iso=ctx.exported_at_iso,
    )
