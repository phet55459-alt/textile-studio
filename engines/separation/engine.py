"""Pure deterministic colour separation mask generation and composite reconstruction engine."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray

from engines.palette.analyzer import (
    DEFAULT_ALPHA_THRESHOLD,
    PaletteEngineError,
    _normalize_pyvips_to_srgb_arrays,
    compute_active_foreground_mask,
)
from engines.palette.plates import _unmatte_soft_alpha_edges
from engines.palette.quantizer import assign_pixels_ciede2000, srgb_to_lab
from engines.palette.validator import (
    CompositeValidationReport,
    validate_composite_and_plates,
)

SEPARATION_ALGORITHM_NAME = "deterministic_pixel_separation"
SEPARATION_ALGORITHM_VERSION = "1.1.0"

MatchingRule = Literal["exact_rgb", "nearest_cielab"]

ProgressCallback = Callable[[int, str], None]
CancelCheckCallback = Callable[[], bool]


class SeparationEngineError(Exception):
    """Domain error raised deterministically by the separation engine."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class SeparationCancelledError(SeparationEngineError):
    """Raised when cooperative cancellation is triggered mid-separation."""


@dataclass(frozen=True)
class SeparationPaletteEntry:
    """Validated selected palette swatch used to generate one aligned plate."""

    palette_entry_id: str
    entry_key: str
    name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    sort_order: int
    is_selected: bool = True


@dataclass(frozen=True)
class GeneratedPlateArtifact:
    """One generated binary plate mask PNG and immutable provenance metadata."""

    palette_entry_id: str
    entry_key: str
    name: str
    colour_hex: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    sort_order: int
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    pixel_count: int
    coverage_percent: float
    mask_png_bytes: bytes
    mask_checksum_sha256: str
    generated_at_iso: str
    algorithm_name: str
    algorithm_version: str
    source_revision_id: str | None


@dataclass(frozen=True)
class SeparationEngineResult:
    """Complete deterministic plate set output plus composite reconstruction."""

    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    total_pixels: int
    analyzed_pixels: int
    transparent_pixels: int
    unassigned_pixels: int
    mask_representation: Literal["binary"]
    matching_rule: MatchingRule
    tolerance_delta_e: float | None
    ignore_transparent: bool
    alpha_threshold: int
    algorithm_name: str
    algorithm_version: str
    generated_at_iso: str
    plates: list[GeneratedPlateArtifact]
    composite_png_bytes: bytes
    composite_checksum_sha256: str
    ignore_border_background: bool = False
    validation: CompositeValidationReport | None = None


@dataclass(frozen=True)
class CompositeMaskLayer:
    """Layer input for reconstructing composite strictly from stored plate masks."""

    is_visible: bool
    rgb_r: int
    rgb_g: int
    rgb_b: int
    mask_png_bytes: bytes


def _emit_progress(callback: ProgressCallback | None, percent: int, stage: str) -> None:
    if callback is not None:
        callback(max(0, min(100, int(percent))), stage)


def _check_cancelled(cancel_check: CancelCheckCallback | None) -> None:
    if cancel_check is not None and cancel_check():
        raise SeparationCancelledError(
            code="SEPARATION_CANCELLED",
            message="Separation processing was cancelled before completion.",
        )


def validate_separation_inputs(
    *,
    entries: list[SeparationPaletteEntry],
    matching_rule: MatchingRule,
    tolerance_delta_e: float | None,
    alpha_threshold: int,
) -> list[SeparationPaletteEntry]:
    """
    Validate separation settings and extract ordered selected palette entries.

    Deterministic ordering uses `(sort_order, entry_key, palette_entry_id)`.
    """
    if matching_rule not in ("exact_rgb", "nearest_cielab"):
        raise SeparationEngineError(
            code="INVALID_MATCHING_RULE",
            message=f"Unsupported separation matching rule '{matching_rule}'.",
        )
    if tolerance_delta_e is not None and (
        not np.isfinite(tolerance_delta_e) or tolerance_delta_e < 0.0
    ):
        raise SeparationEngineError(
            code="INVALID_TOLERANCE",
            message="Separation colour tolerance must be a non-negative finite number.",
        )
    if alpha_threshold < 1 or alpha_threshold > 255:
        raise SeparationEngineError(
            code="INVALID_ALPHA_THRESHOLD",
            message="Alpha threshold must be between 1 and 255.",
        )

    selected = [entry for entry in entries if entry.is_selected]
    if not selected:
        raise SeparationEngineError(
            code="NO_SELECTED_PALETTE_ENTRIES",
            message="Select at least one palette colour before generating separation plates.",
        )

    for item in selected:
        if (
            not (0 <= item.rgb_r <= 255)
            or not (0 <= item.rgb_g <= 255)
            or not (0 <= item.rgb_b <= 255)
        ):
            raise SeparationEngineError(
                code="INVALID_PALETTE_RGB",
                message=f"Palette entry '{item.name}' contains out-of-range RGB channels.",
            )

    return sorted(
        selected,
        key=lambda e: (e.sort_order, e.entry_key, e.palette_entry_id),
    )


def _decode_mask_png_array(
    mask_png_bytes: bytes,
    *,
    expected_width: int,
    expected_height: int,
) -> NDArray[np.bool_]:
    """Decode a stored PNG binary mask and verify strict alignment dimensions."""
    try:
        vimg = pyvips.Image.new_from_buffer(mask_png_bytes, "")
        w, h = int(vimg.width), int(vimg.height)
    except pyvips.Error as exc:
        raise SeparationEngineError(
            code="CORRUPT_PLATE_MASK",
            message="Stored plate mask PNG could not be decoded cleanly.",
        ) from exc

    if w != expected_width or h != expected_height:
        raise SeparationEngineError(
            code="PLATE_ALIGNMENT_MISMATCH",
            message=(
                f"Plate mask dimensions ({w}x{h}) do not match separation canvas "
                f"({expected_width}x{expected_height})."
            ),
        )

    gray = vimg[0] if vimg.bands > 1 else vimg
    arr = np.asarray(gray.cast("uchar").numpy(), dtype=np.uint8).reshape(h, w)
    return arr > 0


def reconstruct_composite_from_mask_pngs(
    *,
    canvas_width: int,
    canvas_height: int,
    layers: list[CompositeMaskLayer],
) -> tuple[bytes, str]:
    """
    Reconstruct an aligned RGBA composite PNG strictly from stored binary plate mask PNGs
    and plate RGB metadata (`SRS FR-SEP-004`). Uncovered/invisible areas remain transparent.
    """
    if canvas_width <= 0 or canvas_height <= 0:
        raise SeparationEngineError(
            code="INVALID_CANVAS_DIMENSIONS",
            message="Separation canvas dimensions must be greater than zero.",
        )

    comp_rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    for layer in layers:
        if not layer.is_visible:
            continue
        mask = _decode_mask_png_array(
            layer.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        if np.any(mask):
            comp_rgba[mask] = [
                int(layer.rgb_r),
                int(layer.rgb_g),
                int(layer.rgb_b),
                255,
            ]

    vout = pyvips.Image.new_from_memory(
        comp_rgba.tobytes(), canvas_width, canvas_height, 4, "uchar"
    )
    png_bytes = bytes(vout.write_to_buffer(".png", compression=6))
    return png_bytes, hashlib.sha256(png_bytes).hexdigest()


def render_tinted_plate_preview_from_mask_png(
    mask_png_bytes: bytes,
    *,
    canvas_width: int,
    canvas_height: int,
    rgb_r: int,
    rgb_g: int,
    rgb_b: int,
) -> bytes:
    """
    Render a transparent RGBA ink-tinted preview directly from a stored binary plate mask PNG
    without referencing original source artwork (`SRS FR-SEP-005`).
    """
    mask = _decode_mask_png_array(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    rgba[mask] = [int(rgb_r), int(rgb_g), int(rgb_b), 255]
    vout = pyvips.Image.new_from_memory(
        rgba.tobytes(), canvas_width, canvas_height, 4, "uchar"
    )
    return bytes(vout.write_to_buffer(".png", compression=6))


def _match_unique_colours(
    uniq_packed: NDArray[np.uint32],
    ordered_entries: list[SeparationPaletteEntry],
    *,
    matching_rule: MatchingRule,
    tolerance_delta_e: float | None,
) -> NDArray[np.int32]:
    """
    Deterministic pixel-to-palette matching rule:
    - `exact_rgb` (with tolerance None or 0): exact uint32 RGB lookup; ties break by sort_order;
      non-matching pixels stay -1 (unassigned).
    - `nearest_cielab` (or `exact_rgb` with tolerance > 0): Euclidean CIE L*a*b* (`CIE76`) nearest
      match with lowest-index tie-breaking (`sort_order`), masking > `tolerance_delta_e` to -1.
    """
    n_uniq = uniq_packed.shape[0]
    if matching_rule == "exact_rgb" and (
        tolerance_delta_e is None or tolerance_delta_e == 0.0
    ):
        exact_lut: dict[int, int] = {}
        for idx, entry in enumerate(ordered_entries):
            packed_sw = (
                (int(entry.rgb_r) << 16) | (int(entry.rgb_g) << 8) | int(entry.rgb_b)
            )
            if packed_sw not in exact_lut:
                exact_lut[packed_sw] = idx
        assign = np.full(n_uniq, -1, dtype=np.int32)
        for pos, val in enumerate(uniq_packed.tolist()):
            matched = exact_lut.get(val)
            if matched is not None:
                assign[pos] = matched
        return assign

    uniq_rgb = np.stack(
        [
            ((uniq_packed >> 16) & 0xFF).astype(np.uint8),
            ((uniq_packed >> 8) & 0xFF).astype(np.uint8),
            (uniq_packed & 0xFF).astype(np.uint8),
        ],
        axis=1,
    )
    sw_rgb = np.array(
        [[e.rgb_r, e.rgb_g, e.rgb_b] for e in ordered_entries],
        dtype=np.uint8,
    )
    uniq_lab = srgb_to_lab(uniq_rgb)
    sw_lab = srgb_to_lab(sw_rgb)
    assign, min_de = assign_pixels_ciede2000(uniq_lab, sw_lab)
    if tolerance_delta_e is not None:
        assign = np.where(min_de <= float(tolerance_delta_e) + 1e-9, assign, np.int32(-1))
    return assign


def generate_separation_plates_from_file(
    file_path: Path,
    *,
    entries: list[SeparationPaletteEntry],
    matching_rule: MatchingRule = "nearest_cielab",
    tolerance_delta_e: float | None = None,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    source_revision_id: str | None = None,
    max_image_pixels: int | None = None,
    max_image_dimension_px: int | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheckCallback | None = None,
) -> SeparationEngineResult:
    """
    Generate aligned binary plate mask PNGs and a reconstructed RGBA composite PNG from immutable
    source artwork and validated palette entries (`SRS FR-SEP-001..011`).

    No trapping, white underbase, halftone screening, or RIP transformations are applied.
    """
    ordered_entries = validate_separation_inputs(
        entries=entries,
        matching_rule=matching_rule,
        tolerance_delta_e=tolerance_delta_e,
        alpha_threshold=alpha_threshold,
    )
    _check_cancelled(cancel_check)
    _emit_progress(progress_callback, 10, "decoding_source_artwork")

    try:
        header = pyvips.Image.new_from_file(str(file_path))
        raw_w, raw_h = int(header.width), int(header.height)
        if raw_w <= 0 or raw_h <= 0:
            raise SeparationEngineError(
                code="EMPTY_IMAGE",
                message="Source artwork dimensions must be greater than zero.",
            )
        if max_image_pixels is not None and (raw_w * raw_h) > max_image_pixels:
            raise SeparationEngineError(
                code="IMAGE_TOO_LARGE_PIXELS",
                message="Source artwork exceeds configured maximum pixel limit for separation.",
            )
        if max_image_dimension_px is not None and (
            raw_w > max_image_dimension_px or raw_h > max_image_dimension_px
        ):
            raise SeparationEngineError(
                code="IMAGE_TOO_LARGE_DIMENSIONS",
                message="Source artwork exceeds configured maximum dimension limit.",
            )

        rgb, alpha = _normalize_pyvips_to_srgb_arrays(
            header, max_image_pixels=max_image_pixels, apply_autorot=True
        )
    except SeparationEngineError:
        raise
    except PaletteEngineError as exc:
        raise SeparationEngineError(code=exc.code, message=exc.message) from exc
    except pyvips.Error as exc:
        raise SeparationEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message="Source artwork could not be decoded for colour separation.",
        ) from exc

    _check_cancelled(cancel_check)
    h, w = int(rgb.shape[0]), int(rgb.shape[1])
    total_pixels = h * w
    visible_mask, transparent_pixels = compute_active_foreground_mask(
        rgb,
        alpha,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
    )
    analyzed_pixels = int(np.count_nonzero(visible_mask))
    if not ignore_border_background:
        transparent_pixels = total_pixels - analyzed_pixels
    if analyzed_pixels == 0:
        raise SeparationEngineError(
            code="NO_VISIBLE_COLOURS",
            message="No visible opaque pixels remain after applying background transparency rules.",
        )

    _emit_progress(progress_callback, 30, "matching_pixels_to_palette")
    match_rgb = (
        _unmatte_soft_alpha_edges(
            rgb,
            alpha,
            visible_mask,
            ignore_transparent=ignore_transparent,
        )
        if matching_rule == "nearest_cielab"
        else rgb
    )
    vis_rgb = match_rgb[visible_mask]
    packed = (
        (vis_rgb[:, 0].astype(np.uint32) << 16)
        | (vis_rgb[:, 1].astype(np.uint32) << 8)
        | vis_rgb[:, 2].astype(np.uint32)
    )
    uniq_packed, inverse = np.unique(packed, return_inverse=True)
    uniq_assign = _match_unique_colours(
        uniq_packed,
        ordered_entries,
        matching_rule=matching_rule,
        tolerance_delta_e=tolerance_delta_e,
    )
    label_map = np.full((h, w), -1, dtype=np.int32)
    label_map[visible_mask] = uniq_assign[inverse]
    unassigned_pixels = int(np.count_nonzero(visible_mask & (label_map < 0)))

    generated_at_iso = datetime.now(UTC).isoformat()
    plates: list[GeneratedPlateArtifact] = []
    comp_layers: list[CompositeMaskLayer] = []
    total_plates = len(ordered_entries)

    for idx, entry in enumerate(ordered_entries):
        _check_cancelled(cancel_check)
        plate_bool = label_map == idx
        pixel_count = int(np.count_nonzero(plate_bool))
        coverage_pct = (
            min(100.0, max(0.0, round((pixel_count / analyzed_pixels) * 100.0, 2)))
            if analyzed_pixels > 0
            else 0.0
        )
        mask_u8 = np.where(plate_bool, np.uint8(255), np.uint8(0))
        v_mask = pyvips.Image.new_from_memory(mask_u8.tobytes(), w, h, 1, "uchar")
        mask_png_bytes = bytes(v_mask.write_to_buffer(".png", compression=6))
        mask_sha = hashlib.sha256(mask_png_bytes).hexdigest()

        plates.append(
            GeneratedPlateArtifact(
                palette_entry_id=entry.palette_entry_id,
                entry_key=entry.entry_key,
                name=entry.name,
                colour_hex=f"#{entry.rgb_r:02X}{entry.rgb_g:02X}{entry.rgb_b:02X}",
                rgb_r=int(entry.rgb_r),
                rgb_g=int(entry.rgb_g),
                rgb_b=int(entry.rgb_b),
                sort_order=idx,
                canvas_width=w,
                canvas_height=h,
                origin_x=0,
                origin_y=0,
                pixel_count=pixel_count,
                coverage_percent=coverage_pct,
                mask_png_bytes=mask_png_bytes,
                mask_checksum_sha256=mask_sha,
                generated_at_iso=generated_at_iso,
                algorithm_name=SEPARATION_ALGORITHM_NAME,
                algorithm_version=SEPARATION_ALGORITHM_VERSION,
                source_revision_id=source_revision_id,
            )
        )
        comp_layers.append(
            CompositeMaskLayer(
                is_visible=True,
                rgb_r=int(entry.rgb_r),
                rgb_g=int(entry.rgb_g),
                rgb_b=int(entry.rgb_b),
                mask_png_bytes=mask_png_bytes,
            )
        )
        pct = 35 + int(((idx + 1) / max(1, total_plates)) * 45)
        _emit_progress(
            progress_callback, pct, f"encoding_plate_{idx + 1}_of_{total_plates}"
        )

    _check_cancelled(cancel_check)
    _emit_progress(progress_callback, 85, "reconstructing_composite_preview")
    composite_png_bytes, composite_sha = reconstruct_composite_from_mask_pngs(
        canvas_width=w,
        canvas_height=h,
        layers=comp_layers,
    )

    comp_vips = pyvips.Image.new_from_buffer(composite_png_bytes, "")
    comp_rgba_arr = np.asarray(comp_vips.numpy(), dtype=np.uint8).reshape(h, w, 4)
    validation = validate_composite_and_plates(
        comp_rgba=comp_rgba_arr,
        visible_mask=visible_mask,
        label_map=label_map,
        plate_rgbs=[(e.rgb_r, e.rgb_g, e.rgb_b) for e in ordered_entries],
        plate_selected=[True for _ in ordered_entries],
        allow_unassigned=(matching_rule == "exact_rgb" or tolerance_delta_e is not None),
    )
    if not validation.is_valid:
        first_err = next(
            (iss.message for iss in validation.issues if iss.severity == "error"),
            None,
        )
        raise SeparationEngineError(
            code="SEPARATION_QUALITY_VALIDATION_FAILED",
            message=first_err or "Separated plate composite failed structural validation.",
        )

    return SeparationEngineResult(
        canvas_width=w,
        canvas_height=h,
        origin_x=0,
        origin_y=0,
        total_pixels=total_pixels,
        analyzed_pixels=analyzed_pixels,
        transparent_pixels=transparent_pixels,
        unassigned_pixels=unassigned_pixels,
        mask_representation="binary",
        matching_rule=matching_rule,
        tolerance_delta_e=tolerance_delta_e,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        generated_at_iso=generated_at_iso,
        plates=plates,
        composite_png_bytes=composite_png_bytes,
        composite_checksum_sha256=composite_sha,
        ignore_border_background=ignore_border_background,
        validation=validation,
    )
