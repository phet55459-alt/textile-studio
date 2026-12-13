"""Deterministic image inspection, EXIF orientation, ICC normalization, and colour analysis."""

import io
import math
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray
from PIL import Image, ImageCms, UnidentifiedImageError

from engines.palette.ink_discovery import MAX_DISCOVERED_INKS
from engines.palette.naming import assign_unique_swatch_names
from engines.palette.quantizer import (
    StructuralRegionProvider,
    estimate_optimal_ink_count,
    estimate_perceptual_target_count,
    extract_slic_region_colours,
    extract_structure_aware_palette,
    sanitize_transparent_rgb,
    srgb_to_lab,
)
from engines.palette.validator import evaluate_palette_quality_summary

EXACT_ALGORITHM_NAME = "deterministic_exact_histogram"
EXACT_ALGORITHM_VERSION = "1.0.0"
QUANTIZED_ALGORITHM_NAME = "deterministic_cielab_kmeans"
QUANTIZED_ALGORITHM_VERSION = "2.0.0"
QUANTIZED_REFINED_ALGORITHM_VERSION = "2.2.0-ink-discovery"

DEFAULT_MAX_EXACT_COLOURS = 256
DEFAULT_MIN_TARGET_COLOURS = 2
DEFAULT_MAX_TARGET_COLOURS = 64
DEFAULT_ALPHA_THRESHOLD = 128
DEFAULT_MAX_KMEANS_ITERATIONS = 25

_OPAQUE_ANCHOR_ALPHA = 250
_FRINGE_DOWNWEIGHT = 0.08
_SPATIAL_PROXY_MAX_DIM = 420
_BORDER_MASK_PROXY_DIM = 720
_Morph_KERNEL_3X3 = np.ones((3, 3), dtype=np.uint8)

ExtractionStrategy = Literal["auto", "spot_graphic", "photographic"]


class PaletteEngineError(Exception):
    """Domain error raised deterministically by the image colour analysis engine."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ImageAnalysisMetadata:
    """Verified raster geometry and pixel accounting metadata."""

    width: int
    height: int
    total_pixels: int
    analyzed_pixels: int
    transparent_pixels: int
    unique_colour_count: int
    colour_mode: str
    has_alpha: bool
    embedded_dpi_x: float | None
    embedded_dpi_y: float | None


@dataclass(frozen=True)
class ExtractedColourSwatch:
    """Single deterministic colour cluster/entry produced by analysis."""

    entry_key: str
    display_name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    pixel_count: int
    coverage_percent: float
    is_locked: bool
    sort_order: int


@dataclass(frozen=True)
class PaletteAnalysisResult:
    """Complete deterministic output of an image palette analysis run."""

    mode: Literal["exact", "quantized"]
    algorithm_name: str
    algorithm_version: str
    target_colour_count: int | None
    ignore_transparent: bool
    alpha_threshold: int
    metadata: ImageAnalysisMetadata
    entries: list[ExtractedColourSwatch]
    resolved_strategy: str = "exact"
    ignore_border_background: bool = False
    quality_status: str = "passed"
    mean_delta_e: float = 0.0
    p95_delta_e: float = 0.0
    max_delta_e: float = 0.0
    coverage_within_tolerance_percent: float = 100.0
    recommended_target_colours: int | None = None
    quality_warnings: tuple[str, ...] = ()


def rgb_to_hex(r: int, g: int, b: int) -> str:
    """Format RGB integers canonically as uppercase #RRGGBB."""
    return f"#{r:02X}{g:02X}{b:02X}"


def parse_hex_color(hex_value: str) -> tuple[int, int, int]:
    """Parse #RRGGBB hex string into (r, g, b) channel tuple."""
    cleaned = hex_value.strip().lstrip("#")
    if len(cleaned) != 6:
        raise PaletteEngineError(
            "INVALID_HEX_COLOUR", f"Invalid colour hex value '{hex_value}'."
        )
    try:
        return (
            int(cleaned[0:2], 16),
            int(cleaned[2:4], 16),
            int(cleaned[4:6], 16),
        )
    except ValueError as exc:
        raise PaletteEngineError(
            "INVALID_HEX_COLOUR", f"Invalid colour hex value '{hex_value}'."
        ) from exc


def _extract_positive_dpi(dpi_raw: object) -> tuple[float | None, float | None]:
    if not isinstance(dpi_raw, (tuple, list)) or len(dpi_raw) < 2:
        return None, None
    try:
        x_val = float(dpi_raw[0])
        y_val = float(dpi_raw[1])
    except (TypeError, ValueError):
        return None, None
    if not (math.isfinite(x_val) and math.isfinite(y_val)) or x_val <= 0 or y_val <= 0:
        return None, None
    return round(x_val, 2), round(y_val, 2)


def _vips_band_to_uint8(band: pyvips.Image) -> NDArray[np.uint8]:
    fmt = str(band.format)
    arr = np.asarray(band.numpy())
    if fmt == "uchar":
        return np.asarray(arr, dtype=np.uint8)
    if fmt == "ushort":
        return np.asarray(np.clip(np.rint(arr.astype(np.float64) / 257.0), 0, 255), dtype=np.uint8)
    if fmt in ("float", "double"):
        max_val = float(np.max(arr)) if arr.size > 0 else 0.0
        scaled = arr.astype(np.float64) * 255.0 if max_val <= 1.0 + 1e-6 else arr.astype(np.float64)
        return np.asarray(np.clip(np.rint(scaled), 0, 255), dtype=np.uint8)
    return np.asarray(np.clip(np.rint(arr.astype(np.float64)), 0, 255), dtype=np.uint8)


def _normalize_pyvips_to_srgb_arrays(
    vimg: pyvips.Image,
    *,
    max_image_pixels: int | None,
    apply_autorot: bool = True,
) -> tuple[NDArray[np.uint8], NDArray[np.uint8] | None]:
    """
    Normalize EXIF orientation, embedded ICC profiles (Adobe RGB, Display P3, CMYK, Greyscale),
    and alpha channels into oriented uint8 sRGB + optional straight alpha arrays.

    Original artwork files remain 100% untouched; normalization happens strictly in memory.
    """
    raw_w = int(vimg.width)
    raw_h = int(vimg.height)
    if raw_w <= 0 or raw_h <= 0:
        raise PaletteEngineError(
            "EMPTY_IMAGE", "Artwork dimensions must be greater than zero."
        )
    if max_image_pixels is not None and (raw_w * raw_h) > max_image_pixels:
        raise PaletteEngineError(
            code="IMAGE_TOO_LARGE_PIXELS",
            message="Artwork exceeds configured pixel safety limit for colour analysis.",
        )

    work = vimg.autorot() if apply_autorot else vimg
    fields = set(work.get_fields())

    is_cmyk = str(work.interpretation) == "cmyk"
    has_alpha_band = bool(work.hasalpha()) and not is_cmyk and work.bands in (2, 4)
    has_icc = "icc-profile-data" in fields

    # Fast single-pass read when no alpha/ICC separation or colourspace conversion is needed
    if not has_icc and str(work.interpretation) in ("srgb", "b-w"):
        raw = _vips_band_to_uint8(work)
        h_out, w_out = int(work.height), int(work.width)
        if raw.ndim == 2:
            rgb_arr = np.repeat(raw[:, :, None], 3, axis=2)
            alpha_arr: NDArray[np.uint8] | None = None
        elif raw.shape[2] == 1:
            rgb_arr = np.repeat(raw, 3, axis=2)
            alpha_arr = None
        elif raw.shape[2] == 2:
            rgb_arr = np.repeat(raw[:, :, 0:1], 3, axis=2)
            alpha_arr = raw[:, :, 1]
        elif raw.shape[2] == 3:
            rgb_arr = raw
            alpha_arr = None
        else:
            rgb_arr = raw[:, :, :3]
            alpha_arr = raw[:, :, 3]
        return np.ascontiguousarray(rgb_arr), (
            np.ascontiguousarray(alpha_arr) if alpha_arr is not None else None
        )

    alpha_arr = None
    if has_alpha_band:
        # Materialize in memory once so extracting alpha + transforming colour is safe
        work = work.copy_memory()
        alpha_band = work.extract_band(work.bands - 1)
        alpha_arr = _vips_band_to_uint8(alpha_band).reshape(int(work.height), int(work.width))
        color_part = work.extract_band(0, n=work.bands - 1)
    else:
        color_part = work

    if has_icc:
        try:
            icc_blob = work.get("icc-profile-data")
            if "icc-profile-data" not in set(color_part.get_fields()):
                color_part = color_part.set_type(
                    pyvips.GValue.blob_type, "icc-profile-data", icc_blob
                )
            color_part = color_part.icc_transform("srgb", embedded=True)
        except pyvips.Error:
            if str(color_part.interpretation) not in ("srgb", "b-w"):
                color_part = color_part.colourspace("srgb")
    elif str(color_part.interpretation) not in ("srgb", "b-w"):
        color_part = color_part.colourspace("srgb")

    rgb_raw = _vips_band_to_uint8(color_part)
    h_out, w_out = int(color_part.height), int(color_part.width)
    if rgb_raw.ndim == 2:
        rgb_arr = np.repeat(rgb_raw[:, :, None], 3, axis=2)
    elif rgb_raw.shape[2] == 1:
        rgb_arr = np.repeat(rgb_raw, 3, axis=2)
    else:
        rgb_arr = rgb_raw[:, :, :3]

    if alpha_arr is not None and alpha_arr.shape != (h_out, w_out):
        alpha_arr = alpha_arr[:h_out, :w_out]
    return np.ascontiguousarray(rgb_arr), (
        np.ascontiguousarray(alpha_arr) if alpha_arr is not None else None
    )


def load_normalized_srgb_from_file(
    file_path: Path,
    *,
    max_dim: int | None = None,
    max_image_pixels: int | None = None,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    error_context: str = "colour separation",
) -> tuple[int, int, NDArray[np.uint8], NDArray[np.uint8] | None]:
    """
    Decode, EXIF-orient, and ICC-normalize an artwork file cleanly without Lanczos halo ringing.

    If `max_dim` is supplied and the oriented image exceeds `max_dim`, transparent pixel RGBs are
    sanitized BEFORE area (`INTER_AREA`) downscaling so hidden transparent RGB values never bleed.
    Returns `(oriented_orig_w, oriented_orig_h, rgb, alpha)`.
    """
    try:
        header = pyvips.Image.new_from_file(str(file_path))
        raw_w, raw_h = int(header.width), int(header.height)
        if raw_w <= 0 or raw_h <= 0:
            raise PaletteEngineError(
                "EMPTY_IMAGE", "Artwork dimensions must be greater than zero."
            )
        if max_image_pixels is not None and (raw_w * raw_h) > max_image_pixels:
            raise PaletteEngineError(
                code="IMAGE_TOO_LARGE_PIXELS",
                message=f"Artwork exceeds configured pixel safety limit for {error_context}.",
            )
        rgb, alpha = _normalize_pyvips_to_srgb_arrays(
            header,
            max_image_pixels=max_image_pixels,
            apply_autorot=True,
        )
    except PaletteEngineError:
        raise
    except pyvips.Error as exc:
        raise PaletteEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message=f"Artwork image could not be decoded for {error_context}.",
        ) from exc

    orig_h, orig_w = int(rgb.shape[0]), int(rgb.shape[1])
    if max_dim is not None and max(orig_w, orig_h) > max_dim:
        scale = float(max_dim) / float(max(orig_w, orig_h))
        new_w = max(1, round(orig_w * scale))
        new_h = max(1, round(orig_h * scale))
        if alpha is not None and ignore_transparent:
            clean_rgb = sanitize_transparent_rgb(rgb, alpha >= max(1, alpha_threshold // 2))
            rgb = np.asarray(
                cv2.resize(clean_rgb, (new_w, new_h), interpolation=cv2.INTER_AREA),
                dtype=np.uint8,
            )
            alpha = np.asarray(
                cv2.resize(alpha, (new_w, new_h), interpolation=cv2.INTER_AREA),
                dtype=np.uint8,
            )
        else:
            rgb = np.asarray(
                cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA),
                dtype=np.uint8,
            )
            if alpha is not None:
                alpha = np.asarray(
                    cv2.resize(alpha, (new_w, new_h), interpolation=cv2.INTER_AREA),
                    dtype=np.uint8,
                )

    return orig_w, orig_h, rgb, alpha


def _normalize_pillow_to_srgb_arrays(
    image: Image.Image,
) -> tuple[NDArray[np.uint8], NDArray[np.uint8] | None]:
    """Normalize in-memory Pillow images including EXIF orientation and ICC/CMYK to sRGB."""
    from PIL import ImageOps

    work = ImageOps.exif_transpose(image)
    icc_raw = work.info.get("icc_profile")
    has_alpha = "A" in work.getbands() or "transparency" in work.info
    target_mode = "RGBA" if has_alpha else "RGB"

    if isinstance(icc_raw, (bytes, bytearray)) and len(icc_raw) > 0:
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(bytes(icc_raw)))
            srgb_profile = ImageCms.createProfile("sRGB")
            base = (
                work.convert("RGBA" if has_alpha else "RGB")
                if work.mode in ("P", "PA")
                else work
            )
            if base.mode in ("RGB", "RGBA", "CMYK", "L", "LA"):
                if base.mode in ("RGBA", "LA"):
                    rgb_part = ImageCms.profileToProfile(
                        base.convert("RGB"), src_profile, srgb_profile, outputMode="RGB"
                    )
                    rgb_arr = np.asarray(rgb_part, dtype=np.uint8)
                    alpha_arr = np.asarray(base.getchannel("A"), dtype=np.uint8)
                    return rgb_arr, alpha_arr
                rgb_part = ImageCms.profileToProfile(
                    base, src_profile, srgb_profile, outputMode="RGB"
                )
                return np.asarray(rgb_part, dtype=np.uint8), None
        except (ImageCms.PyCMSError, OSError, ValueError, RuntimeError) as exc:
            warnings.warn(
                f"Embedded ICC transform skipped cleanly ({exc}); using fallback sRGB conversion.",
                RuntimeWarning,
                stacklevel=2,
            )

    converted = work.convert(target_mode)
    arr = np.asarray(converted, dtype=np.uint8)
    if target_mode == "RGBA":
        return arr[:, :, :3], arr[:, :, 3]
    return arr, None


def compute_active_foreground_mask(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
) -> tuple[NDArray[np.bool_], int]:
    """
    Compute the active pixel mask `(h, w)` and count of transparent pixels.

    When `ignore_border_background` is False, strictly preserves all opaque pixels (never treating
    black, dark gray, or navy pixels as transparent). When explicitly enabled, excludes only
    edge-barriered border-connected studio backdrops matching perimeter colours in CIEDE2000 while
    refining boundaries at full resolution to prevent interior holes and dark fringe halos.
    """
    h, w = rgb.shape[:2]
    visible = (
        (alpha >= alpha_threshold)
        if (alpha is not None and ignore_transparent)
        else np.ones((h, w), dtype=np.bool_)
    )
    transparent_pixels = (
        int(np.count_nonzero(alpha < alpha_threshold)) if alpha is not None else 0
    )
    if not ignore_border_background or h < 12 or w < 12 or not np.any(visible):
        return visible, transparent_pixels

    sanitized_full = sanitize_transparent_rgb(rgb, visible)
    full_diff = cv2.dilate(sanitized_full, _Morph_KERNEL_3X3) - cv2.erode(
        sanitized_full, _Morph_KERNEL_3X3
    )
    full_grad = np.max(full_diff, axis=2)

    longest = max(h, w)
    if longest > _BORDER_MASK_PROXY_DIM:
        scale = float(_BORDER_MASK_PROXY_DIM) / float(longest)
        pw = max(8, round(w * scale))
        ph = max(8, round(h * scale))
        p_rgb = np.asarray(
            cv2.resize(sanitized_full, (pw, ph), interpolation=cv2.INTER_AREA),
            dtype=np.uint8,
        )
        # Preserve thin 1-3px edge barriers safely during area downscaling
        bar_dilated = cv2.dilate(full_grad, _Morph_KERNEL_3X3)
        p_grad = np.asarray(
            cv2.resize(bar_dilated, (pw, ph), interpolation=cv2.INTER_AREA),
            dtype=np.uint8,
        )
        p_vis = (
            cv2.resize(visible.astype(np.uint8), (pw, ph), interpolation=cv2.INTER_AREA) >= 1
        )
    else:
        ph, pw = h, w
        p_rgb = sanitized_full
        p_grad = full_grad
        p_vis = visible

    vis_cnt = int(np.count_nonzero(p_vis))
    if ph < 8 or pw < 8 or vis_cnt == 0:
        return visible, transparent_pixels

    p_lab = srgb_to_lab(p_rgb.reshape(-1, 3)).reshape(ph, pw, 3)

    border_ring = np.zeros((ph, pw), dtype=np.bool_)
    border_ring[:2, :] = True
    border_ring[-2:, :] = True
    border_ring[:, :2] = True
    border_ring[:, -2:] = True
    border_pts_mask = border_ring & p_vis
    border_total = int(np.count_nonzero(border_pts_mask))
    if border_total < 8:
        return visible, transparent_pixels

    border_u8 = p_rgb[border_pts_mask]
    border_lab = p_lab[border_pts_mask]
    bins = border_u8 >> 4
    packed_bins = (
        (bins[:, 0].astype(np.int32) << 8)
        | (bins[:, 1].astype(np.int32) << 4)
        | bins[:, 2].astype(np.int32)
    )
    _u_bins, b_inv, b_counts = np.unique(
        packed_bins, return_inverse=True, return_counts=True
    )
    order = np.argsort(-b_counts)
    seed_rows: list[NDArray[np.float64]] = []
    min_bin_count = max(2, int(0.08 * border_total))
    for pos in order[:3]:
        if int(b_counts[pos]) >= min_bin_count:
            seed_rows.append(np.mean(border_lab[b_inv == pos], axis=0))
    if not seed_rows:
        seed_rows.append(np.median(border_lab, axis=0))

    seed_labs = np.vstack(seed_rows)
    seed_chroma = np.hypot(seed_labs[:, 1], seed_labs[:, 2])

    border_std = float(np.mean(np.std(border_lab, axis=0)))
    max_bg_dist = 7.5 if border_std <= 3.0 else 13.5

    diffs = p_lab.reshape(-1, 1, 3) - seed_labs[None, :, :]
    dist_sq = (diffs * diffs).sum(axis=2)
    nearest_seed_idx = np.argmin(dist_sq, axis=1)
    min_dist = np.sqrt(
        dist_sq[np.arange(len(nearest_seed_idx)), nearest_seed_idx]
    ).reshape(ph, pw)
    p_chroma = np.hypot(p_lab[:, :, 1], p_lab[:, :, 2])
    seed_chr_px = seed_chroma[nearest_seed_idx].reshape(ph, pw)

    # Strong edge boundaries stop border floods cleanly so thin outlines/bezels cannot tunnel
    edge_barrier = p_grad >= 20
    candidate_bg = (
        p_vis
        & ~edge_barrier
        & (min_dist <= max_bg_dist)
        & ((seed_chr_px >= 14.0) | (p_chroma <= seed_chr_px + 9.0))
    )
    # Include border pixels directly matching seed even along frame boundary
    candidate_bg |= border_pts_mask & (min_dist <= max_bg_dist)

    _, cc_labels = cv2.connectedComponents(
        candidate_bg.astype(np.uint8), connectivity=4
    )
    perimeter_labels = np.unique(cc_labels[border_ring])
    perimeter_labels = perimeter_labels[perimeter_labels > 0]
    if perimeter_labels.size == 0:
        return visible, transparent_pixels

    bg_proxy = np.isin(cc_labels, perimeter_labels)
    bg_cnt = int(np.count_nonzero(bg_proxy))
    if (
        bg_cnt == 0
        or (bg_cnt / vis_cnt) > 0.88
        or (vis_cnt - bg_cnt) < max(16, int(0.06 * vis_cnt))
    ):
        return visible, transparent_pixels

    if longest > _BORDER_MASK_PROXY_DIM:
        # Smooth bilinear upsample probability + exact full-res seed refinement eliminates
        # jagged 1-3px dark border halo speckles left by INTER_NEAREST scaling.
        bg_prob = cv2.resize(
            bg_proxy.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR
        )
        bg_full = bg_prob >= 0.5
        bg_u8 = bg_full.astype(np.uint8)
        edge_band = cv2.bitwise_xor(
            cv2.dilate(bg_u8, _Morph_KERNEL_3X3),
            cv2.erode(bg_u8, _Morph_KERNEL_3X3),
        )
        band_mask = (edge_band > 0) & visible
        if np.any(band_mask):
            band_lab = srgb_to_lab(sanitized_full[band_mask])
            b_diffs = band_lab[:, None, :] - seed_labs[None, :, :]
            b_min_dist = np.sqrt(np.min((b_diffs * b_diffs).sum(axis=2), axis=1))
            bg_full[band_mask] = b_min_dist <= (max_bg_dist + 3.0)
    else:
        bg_full = bg_proxy

    # Trim 1px outer matte pixels strictly closer to border backdrop colour than adjacent subject
    dilated_bg = cv2.dilate(bg_full.astype(np.uint8), _Morph_KERNEL_3X3) > 0
    fringe_band = dilated_bg & (~bg_full) & visible
    if np.any(fringe_band):
        f_lab = srgb_to_lab(sanitized_full[fringe_band])
        f_diffs = f_lab[:, None, :] - seed_labs[None, :, :]
        f_dist = np.sqrt(np.min((f_diffs * f_diffs).sum(axis=2), axis=1))
        fg_like = f_dist <= (max_bg_dist + 4.5)
        ys_f, xs_f = np.where(fringe_band)
        bg_full[ys_f[fg_like], xs_f[fg_like]] = True

    foreground = visible & (~bg_full)
    if not np.any(foreground):
        return visible, transparent_pixels
    return foreground, transparent_pixels


def _estimate_interior_fraction_fast(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool,
    alpha_threshold: int,
    foreground_mask: NDArray[np.bool_] | None = None,
) -> float:
    """Estimate flat-interior pixel fraction on a <=420px proxy in <2ms without 12MP allocations."""
    h, w = rgb.shape[:2]
    longest = max(h, w)
    step = (
        max(1, longest // _SPATIAL_PROXY_MAX_DIM)
        if longest > _SPATIAL_PROXY_MAX_DIM
        else 1
    )
    p_rgb = rgb[::step, ::step]
    if p_rgb.shape[0] < 3 or p_rgb.shape[1] < 3:
        return 1.0
    local_diff = cv2.dilate(p_rgb, _Morph_KERNEL_3X3) - cv2.erode(
        p_rgb, _Morph_KERNEL_3X3
    )
    local_range = np.max(local_diff, axis=2)
    if foreground_mask is not None:
        vis = foreground_mask[::step, ::step]
        if not np.any(vis):
            return 0.0
        if alpha is not None and ignore_transparent:
            p_alpha = alpha[::step, ::step]
            flat = (local_range <= 4) & vis & (p_alpha >= _OPAQUE_ANCHOR_ALPHA)
        else:
            flat = (local_range <= 4) & vis
        return float(np.count_nonzero(flat)) / float(np.count_nonzero(vis))
    if alpha is not None and ignore_transparent:
        p_alpha = alpha[::step, ::step]
        vis = p_alpha >= alpha_threshold
        if not np.any(vis):
            return 0.0
        flat = (local_range <= 4) & (p_alpha >= _OPAQUE_ANCHOR_ALPHA)
        return float(np.count_nonzero(flat)) / float(np.count_nonzero(vis))
    return float(np.count_nonzero(local_range <= 4)) / float(local_range.size)


def _extract_histogram_from_arrays(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool,
    alpha_threshold: int,
    compute_spot_weights: bool,
    foreground_mask: NDArray[np.bool_] | None = None,
) -> tuple[
    NDArray[np.uint8],
    NDArray[np.int64],
    NDArray[np.float64],
    NDArray[np.float64],
    int,
    int,
]:
    """
    Compute exact visible RGB histogram plus fast fringe / 3x3 local-gradient clustering weights.
    """
    total_pixels = int(rgb.shape[0] * rgb.shape[1])

    if foreground_mask is not None:
        rgb_pixels = rgb[foreground_mask]
        vis_alpha = alpha[foreground_mask] if alpha is not None else None
        analyzed_pixels = int(rgb_pixels.shape[0])
        transparent_pixels = (
            int(np.count_nonzero(alpha < alpha_threshold)) if alpha is not None else 0
        )
    elif alpha is None:
        rgb_pixels = rgb.reshape(-1, 3)
        vis_alpha = None
        analyzed_pixels = total_pixels
        transparent_pixels = 0
    elif ignore_transparent:
        visible_mask = alpha >= alpha_threshold
        rgb_pixels = rgb[visible_mask]
        vis_alpha = alpha[visible_mask]
        analyzed_pixels = int(rgb_pixels.shape[0])
        transparent_pixels = total_pixels - analyzed_pixels
    else:
        rgb_pixels = rgb.reshape(-1, 3)
        vis_alpha = alpha.reshape(-1)
        analyzed_pixels = total_pixels
        transparent_pixels = int(np.count_nonzero(alpha < alpha_threshold))

    if analyzed_pixels == 0:
        raise PaletteEngineError(
            code="NO_VISIBLE_COLOURS",
            message=(
                "No opaque or visible pixels remain after excluding transparent pixels. "
                "Disable 'Ignore transparent background' to analyze all pixels."
            ),
        )

    packed = rgb_pixels[:, 0].astype(np.uint32)
    packed <<= 8
    packed |= rgb_pixels[:, 1]
    packed <<= 8
    packed |= rgb_pixels[:, 2]
    del rgb_pixels

    apply_fringe_weights = False
    if ignore_transparent and vis_alpha is not None:
        opaque_count = int(np.count_nonzero(vis_alpha >= _OPAQUE_ANCHOR_ALPHA))
        if 0 < opaque_count < analyzed_pixels and (
            opaque_count / analyzed_pixels >= 0.45
        ):
            apply_fringe_weights = True

    if compute_spot_weights or apply_fringe_weights:
        unique_packed, inverse, counts = np.unique(
            packed, return_inverse=True, return_counts=True
        )
        del packed
        alpha_factor: NDArray[np.float64] | None = (
            np.where(vis_alpha >= _OPAQUE_ANCHOR_ALPHA, 1.0, _FRINGE_DOWNWEIGHT)
            if (apply_fringe_weights and vis_alpha is not None)
            else None
        )
        del vis_alpha
        if compute_spot_weights and rgb.shape[0] >= 3 and rgb.shape[1] >= 3:
            if alpha is not None and ignore_transparent:
                clean_for_range = sanitize_transparent_rgb(
                    rgb, alpha >= alpha_threshold
                )
            else:
                clean_for_range = rgb
            dil = cv2.dilate(clean_for_range, _Morph_KERNEL_3X3)
            ero = cv2.erode(clean_for_range, _Morph_KERNEL_3X3)
            del clean_for_range
            cv2.subtract(dil, ero, dst=dil)
            del ero
            range_2d = np.max(dil, axis=2)
            del dil
            if foreground_mask is not None:
                range_px = range_2d[foreground_mask]
            elif alpha is not None and ignore_transparent:
                range_px = range_2d[alpha >= alpha_threshold]
            else:
                range_px = range_2d.reshape(-1)
            del range_2d

            photo_px_w = np.where(range_px <= 26, 1.0, 0.45)
            if alpha_factor is not None:
                photo_px_w *= alpha_factor
            photo_raw = np.bincount(
                inverse, weights=photo_px_w, minlength=len(unique_packed)
            ).astype(np.float64)
            del photo_px_w

            spot_px_w = np.full(analyzed_pixels, 0.20, dtype=np.float64)
            spot_px_w[range_px <= 14] = 3.0
            spot_px_w[range_px <= 4] = 12.0
            del range_px
            if alpha_factor is not None:
                spot_px_w *= alpha_factor
            del alpha_factor
            spot_raw = np.bincount(
                inverse, weights=spot_px_w, minlength=len(unique_packed)
            ).astype(np.float64)
            del spot_px_w, inverse
        else:
            photo_raw = (
                np.bincount(inverse, weights=alpha_factor, minlength=len(unique_packed)).astype(
                    np.float64
                )
                if alpha_factor is not None
                else counts.astype(np.float64)
            )
            spot_raw = photo_raw
            del inverse, alpha_factor
    else:
        del vis_alpha
        unique_packed, counts = np.unique(packed, return_counts=True)
        del packed
        photo_raw = counts.astype(np.float64)
        spot_raw = photo_raw

    order = np.lexsort((unique_packed, -counts))
    sorted_packed = unique_packed[order]
    sorted_counts = counts[order].astype(np.int64)
    sorted_photo_w = photo_raw[order]
    sorted_spot_w = spot_raw[order]

    unique_rgb = np.stack(
        [
            ((sorted_packed >> 16) & 0xFF).astype(np.uint8),
            ((sorted_packed >> 8) & 0xFF).astype(np.uint8),
            (sorted_packed & 0xFF).astype(np.uint8),
        ],
        axis=1,
    )
    return (
        unique_rgb,
        sorted_counts,
        sorted_photo_w,
        sorted_spot_w,
        analyzed_pixels,
        transparent_pixels,
    )


def _extract_quantized_histogram_tiled(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool,
    alpha_threshold: int,
    compute_spot_weights: bool,
    foreground_mask: NDArray[np.bool_] | None = None,
) -> tuple[
    NDArray[np.uint8],
    NDArray[np.int64],
    NDArray[np.float64],
    NDArray[np.float64],
    int,
    int,
]:
    """
    Tiled 5-bit RGB histogram + 3x3 gradient weighting for >1.5 MP continuous-tone rasters.

    Bounds histogram memory to <=32,768 colour bins (~20 MiB peak on 12+ MP photos)
    while retaining exact visible/transparent pixel accounting.
    """
    n_bins = 32_768
    h, w = int(rgb.shape[0]), int(rgb.shape[1])
    total_pixels = h * w
    bc = np.zeros(n_bins, dtype=np.int64)
    br = np.zeros(n_bins, dtype=np.int64)
    bg = np.zeros(n_bins, dtype=np.int64)
    bb = np.zeros(n_bins, dtype=np.int64)
    photo_raw = np.zeros(n_bins, dtype=np.float64)
    spot_raw = np.zeros(n_bins, dtype=np.float64)

    analyzed_pixels = 0
    transparent_pixels = int(np.count_nonzero(alpha < alpha_threshold)) if alpha is not None else 0

    strip_h = 512
    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        if foreground_mask is not None:
            vis_s = foreground_mask[y0:y1]
        elif alpha is not None and ignore_transparent:
            vis_s = alpha[y0:y1] >= alpha_threshold
        else:
            vis_s = np.ones((y1 - y0, w), dtype=np.bool_)

        n_vis = int(np.count_nonzero(vis_s))
        if n_vis == 0:
            continue
        analyzed_pixels += n_vis
        rgb_px = rgb[y0:y1][vis_s]
        q_key = (
            ((rgb_px[:, 0].astype(np.uint16) >> 3) << 10)
            | ((rgb_px[:, 1].astype(np.uint16) >> 3) << 5)
            | (rgb_px[:, 2].astype(np.uint16) >> 3)
        )
        bc += np.bincount(q_key, minlength=n_bins)
        br += np.bincount(q_key, weights=rgb_px[:, 0], minlength=n_bins).astype(np.int64)
        bg += np.bincount(q_key, weights=rgb_px[:, 1], minlength=n_bins).astype(np.int64)
        bb += np.bincount(q_key, weights=rgb_px[:, 2], minlength=n_bins).astype(np.int64)

        alpha_factor: NDArray[np.float64] | None = None
        if ignore_transparent and alpha is not None:
            va = alpha[y0:y1][vis_s]
            alpha_factor = np.where(va >= _OPAQUE_ANCHOR_ALPHA, 1.0, _FRINGE_DOWNWEIGHT)
            del va

        if compute_spot_weights and h >= 3 and w >= 3:
            sy0, sy1 = max(0, y0 - 1), min(h, y1 + 1)
            if alpha is not None and ignore_transparent:
                clean_s = sanitize_transparent_rgb(rgb[sy0:sy1], alpha[sy0:sy1] >= alpha_threshold)
            else:
                clean_s = rgb[sy0:sy1]
            dil = cv2.dilate(clean_s, _Morph_KERNEL_3X3)
            ero = cv2.erode(clean_s, _Morph_KERNEL_3X3)
            if clean_s is not rgb[sy0:sy1]:
                del clean_s
            cv2.subtract(dil, ero, dst=dil)
            del ero
            range_s = np.max(dil, axis=2)[y0 - sy0 : y1 - sy0]
            del dil
            range_px = range_s[vis_s]
            del range_s

            p_w = np.where(range_px <= 26, 1.0, 0.45)
            s_w = np.full(n_vis, 0.20, dtype=np.float64)
            s_w[range_px <= 14] = 3.0
            s_w[range_px <= 4] = 12.0
            del range_px
            if alpha_factor is not None:
                p_w *= alpha_factor
                s_w *= alpha_factor
                del alpha_factor
            photo_raw += np.bincount(q_key, weights=p_w, minlength=n_bins)
            spot_raw += np.bincount(q_key, weights=s_w, minlength=n_bins)
            del p_w, s_w
        elif alpha_factor is not None:
            pw_s = np.bincount(q_key, weights=alpha_factor, minlength=n_bins)
            photo_raw += pw_s
            spot_raw += pw_s
            del alpha_factor, pw_s
        else:
            bc_f = np.bincount(q_key, minlength=n_bins).astype(np.float64)
            photo_raw += bc_f
            spot_raw += bc_f
            del bc_f
        del rgb_px, q_key

    if analyzed_pixels == 0:
        raise PaletteEngineError(
            code="NO_VISIBLE_COLOURS",
            message=(
                "No opaque or visible pixels remain after excluding transparent pixels. "
                "Disable 'Ignore transparent background' to analyze all pixels."
            ),
        )
    if foreground_mask is None and alpha is not None and ignore_transparent:
        transparent_pixels = total_pixels - analyzed_pixels

    nz = bc > 0
    cnt_nz = bc[nz]
    den = np.maximum(cnt_nz, 1)
    u_rgb = np.clip(
        np.rint(np.stack([br[nz] / den, bg[nz] / den, bb[nz] / den], axis=1)),
        0,
        255,
    ).astype(np.uint8)
    packed = (
        (u_rgb[:, 0].astype(np.uint32) << 16)
        | (u_rgb[:, 1].astype(np.uint32) << 8)
        | u_rgb[:, 2].astype(np.uint32)
    )
    order = np.lexsort((packed, -cnt_nz))
    return (
        u_rgb[order],
        cnt_nz[order],
        photo_raw[nz][order],
        spot_raw[nz][order],
        analyzed_pixels,
        transparent_pixels,
    )


def _count_unique_rgb_fast(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool,
    alpha_threshold: int,
    foreground_mask: NDArray[np.bool_] | None = None,
) -> int:
    """Count exact unique 24-bit RGB colours in O(N) time and ~15 MiB via 1024-row strips."""
    h = int(rgb.shape[0])
    seen = np.zeros(1 << 24, dtype=np.bool_)
    any_visible = False
    for y0 in range(0, h, 1024):
        y1 = min(h, y0 + 1024)
        if foreground_mask is not None:
            mask = foreground_mask[y0:y1]
            if not np.any(mask):
                continue
            src = rgb[y0:y1][mask]
        elif alpha is not None and ignore_transparent:
            mask = alpha[y0:y1] >= alpha_threshold
            if not np.any(mask):
                continue
            src = rgb[y0:y1][mask]
        else:
            src = rgb[y0:y1].reshape(-1, 3)
            if src.shape[0] == 0:
                continue
        any_visible = True
        packed = src[:, 0].astype(np.uint32)
        packed <<= 8
        packed |= src[:, 1]
        packed <<= 8
        packed |= src[:, 2]
        del src
        seen[packed] = True
        del packed

    if not any_visible:
        return 0
    count = int(np.count_nonzero(seen))
    del seen
    return count


def _build_spatial_proxy(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    *,
    ignore_transparent: bool,
    alpha_threshold: int,
    foreground_mask: NDArray[np.bool_] | None = None,
) -> tuple[NDArray[np.float64], NDArray[np.float64]] | None:
    """Compute alpha-sanitized SLIC spatial superpixel proxy cleanly at <=420px longest side."""
    h, w = rgb.shape[:2]
    if h < 24 or w < 24:
        return None
    longest = max(h, w)
    if longest > _SPATIAL_PROXY_MAX_DIM:
        scale = float(_SPATIAL_PROXY_MAX_DIM) / float(longest)
        pw = max(24, round(w * scale))
        ph = max(24, round(h * scale))
        vis = (
            (alpha >= alpha_threshold)
            if (alpha is not None and ignore_transparent)
            else np.ones((h, w), dtype=np.bool_)
        )
        clean = sanitize_transparent_rgb(rgb, vis)
        proxy_rgb = np.asarray(
            cv2.resize(clean, (pw, ph), interpolation=cv2.INTER_AREA),
            dtype=np.uint8,
        )
        proxy_alpha = (
            np.asarray(
                cv2.resize(alpha, (pw, ph), interpolation=cv2.INTER_AREA),
                dtype=np.uint8,
            )
            if alpha is not None
            else None
        )
        proxy_mask = (
            cv2.resize(
                foreground_mask.astype(np.uint8),
                (pw, ph),
                interpolation=cv2.INTER_NEAREST,
            )
            > 0
            if foreground_mask is not None
            else None
        )
    else:
        proxy_rgb = rgb
        proxy_alpha = alpha
        proxy_mask = foreground_mask
    return extract_slic_region_colours(
        proxy_rgb,
        proxy_alpha,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        proxy_mask=proxy_mask,
    )


_INK_REFINE_PROXY_PIXELS = 1_000_000
_INK_REFINE_MAX_INKS = 63
_INK_REFINE_MIN_SEPARATION_DE = 3.0
# Screen interiors for refinement come from a full spot separation of the proxy (measured
# best palette + screen accuracy). Setting this False uses only the confident-core stage:
# ~2x faster, slightly less accurate (ground-truth mIoU 0.749 vs 0.756).
_INK_REFINE_FULL_SEPARATION = True
# Refinement only re-estimates ink colours from screen interiors, so the fine-line pass
# (ADR-021) is skipped here. With it on, the ground-truth auto-palette benchmark scored
# about the same or slightly worse (mIoU 0.800 vs 0.801, worst-screen IoU 0.489 vs 0.494),
# and it cost 0.4 s on the 400x300 gradient worst case. The final separation keeps it.
_INK_REFINE_THIN_RECOVERY = False
_AUTO_OVERSEGMENT_FACTOR = 1.5


def _refine_quantized_inks(
    rgb: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    clusters: list[tuple[tuple[int, int, int], int]],
    locked_set: set[tuple[int, int, int]],
    *,
    chroma_subsampled: bool,
    discover: bool = False,
    target: int | None = None,
    proxy_pixels: int = _INK_REFINE_PROXY_PIXELS,
) -> list[tuple[tuple[int, int, int], int]]:
    """
    Fit the palette to the artwork on a <=1 MP proxy with the rotary spot core.

    1. EM step: separate, then re-estimate every unlocked ink from the eroded interior of
       its own screen. Cluster centroids are pulled toward anti-aliasing blends, JPEG
       chroma bleed and scan noise; screen interiors are the purest ink samples (palette
       error on JPEG/scan input: mean dE 7.7 -> 4.4).
    2. With `discover`, evidence-driven ink discovery (`engines.palette.ink_discovery`)
       adds solid colours no ink explains and prunes blend / duplicate inks -- keeping
       exactly `target` inks, or letting the count follow the evidence when None.
    3. If the ink set changed, one more EM step on the new screens.
    """
    k_cnt = len(clusters)
    if k_cnt < 2 or k_cnt > _INK_REFINE_MAX_INKS or not np.any(visible):
        return clusters
    from engines.palette.ink_discovery import discover_inks
    from engines.separation.spot_separation import (
        SpotSeparationParams,
        confident_core_labels,
        refine_inks_from_labels,
        rgb_to_lab_f32,
        separate_spot_colours,
    )

    h, w = rgb.shape[:2]
    scale = min(1.0, math.sqrt(max(40_000, proxy_pixels) / float(max(1, h * w))))
    if scale < 1.0:
        pw, ph = max(16, round(w * scale)), max(16, round(h * scale))
        work = np.asarray(
            cv2.resize(
                sanitize_transparent_rgb(rgb, visible), (pw, ph), interpolation=cv2.INTER_AREA
            ),
            dtype=np.uint8,
        )
        vis = (
            cv2.resize(visible.astype(np.uint8) * 255, (pw, ph), interpolation=cv2.INTER_AREA)
            >= 128
        )
        # Area-downscaling by >=1.6x already averages the 2x2 chroma blocks away.
        sub = chroma_subsampled and scale > 0.6
    else:
        work, vis, sub = rgb, visible, chroma_subsampled
    if not np.any(vis):
        return clusters
    refine_params = SpotSeparationParams(thin_recovery=_INK_REFINE_THIN_RECOVERY)

    def em_step(
        inks: list[tuple[int, int, int]], labels: NDArray[np.int16] | None
    ) -> list[tuple[int, int, int]]:
        locked = [c in locked_set for c in inks]
        if labels is None:
            if _INK_REFINE_FULL_SEPARATION:
                labels = separate_spot_colours(
                    work, vis, inks, refine_params, chroma_subsampled=sub
                ).labels
            else:
                labels = confident_core_labels(work, vis, inks, chroma_subsampled=sub)
        refined = refine_inks_from_labels(work, labels, inks, locked=locked, chroma_subsampled=sub)
        # Never let refinement merge two screens: revert any pair that collapsed together.
        lab = rgb_to_lab_f32(np.asarray(refined, dtype=np.uint8).reshape(-1, 1, 3)).reshape(-1, 3)
        dist = np.linalg.norm(lab[:, None, :] - lab[None, :, :], axis=2)
        np.fill_diagonal(dist, np.inf)
        collapsed = np.any(dist < _INK_REFINE_MIN_SEPARATION_DE, axis=1)
        final = [inks[i] if collapsed[i] else refined[i] for i in range(len(inks))]
        return final if len(set(final)) == len(inks) else inks

    inks0 = [c for c, _ in clusters]
    inks1 = em_step(inks0, None)
    if not discover:
        # Coverage stays the clustering's (it sums exactly to the analyzed pixels); the
        # separation run reports the coverage each screen actually carries.
        return [(inks1[i], clusters[i][1]) for i in range(k_cnt)]

    found = discover_inks(
        work,
        vis,
        inks1,
        chroma_subsampled=sub,
        target=target,
        locked=locked_set,
        max_inks=min(_INK_REFINE_MAX_INKS, MAX_DISCOVERED_INKS if target is None else 63),
    )
    if found.inks == inks1:
        return [(inks1[i], clusters[i][1]) for i in range(k_cnt)]
    inks2 = em_step(found.inks, found.labels)
    total = sum(n for _, n in clusters)
    cnt = np.bincount(
        found.labels[found.labels >= 0].ravel(), minlength=len(inks2)
    ).astype(np.float64)
    shares = cnt / max(1.0, float(cnt.sum()))
    counts = np.floor(shares * total).astype(np.int64)
    # Hand rounding remainders to the largest shares so counts sum exactly to the total.
    rem = int(total - counts.sum())
    if rem > 0:
        order = np.argsort(-(shares * total - counts))
        counts[order[:rem]] += 1
    return [(inks2[i], int(counts[i])) for i in range(len(inks2))]


def _analyze_arrays(
    *,
    width: int,
    height: int,
    source_mode: str,
    has_alpha: bool,
    dpi_x: float | None,
    dpi_y: float | None,
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    mode: Literal["exact", "quantized"],
    target_colour_count: int | None,
    max_exact_colours: int,
    min_target_colours: int,
    max_target_colours: int,
    ignore_transparent: bool,
    alpha_threshold: int,
    locked_hex_colours: list[str] | None,
    max_kmeans_iterations: int,
    strategy: ExtractionStrategy = "auto",
    auto_colour_count: bool = False,
    ignore_border_background: bool = False,
    perceptual_grouping: bool = False,
    exact_grouping_max_plates: int = 32,
    refine_inks: bool = True,
    discover_inks: bool = True,
    chroma_subsampled: bool = False,
) -> PaletteAnalysisResult:
    if width <= 0 or height <= 0:
        raise PaletteEngineError(
            "EMPTY_IMAGE", "Artwork dimensions must be greater than zero."
        )

    total_pixels = width * height
    visible_mask = (
        (alpha >= alpha_threshold)
        if (alpha is not None and ignore_transparent)
        else np.ones((height, width), dtype=np.bool_)
    )
    foreground_mask: NDArray[np.bool_] | None = None
    if ignore_border_background:
        foreground_mask, _ = compute_active_foreground_mask(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
            ignore_border_background=True,
        )

    interior_fraction = (
        _estimate_interior_fraction_fast(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
            foreground_mask=foreground_mask,
        )
        if mode in ("quantized", "exact")
        else 0.0
    )
    fast_unique: int | None = None
    if mode == "quantized" and total_pixels > 1_500_000:
        fast_unique = _count_unique_rgb_fast(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
            foreground_mask=foreground_mask,
        )

    if fast_unique is not None and fast_unique > 65_536:
        (
            unique_rgb,
            counts,
            photo_weights,
            spot_weights,
            analyzed_pixels,
            transparent_pixels,
        ) = _extract_quantized_histogram_tiled(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
            compute_spot_weights=bool(mode == "quantized" and auto_colour_count),
            foreground_mask=foreground_mask,
        )
        unique_colour_count = fast_unique
    else:
        (
            unique_rgb,
            counts,
            photo_weights,
            spot_weights,
            analyzed_pixels,
            transparent_pixels,
        ) = _extract_histogram_from_arrays(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
            compute_spot_weights=bool(mode == "quantized" and auto_colour_count),
            foreground_mask=foreground_mask,
        )
        unique_colour_count = len(unique_rgb)

    locked_rgbs: list[tuple[int, int, int]] = []
    if locked_hex_colours:
        seen_locked: set[tuple[int, int, int]] = set()
        for hex_val in locked_hex_colours:
            c_rgb = parse_hex_color(hex_val)
            if c_rgb not in seen_locked:
                seen_locked.add(c_rgb)
                locked_rgbs.append(c_rgb)

    if mode == "exact":
        if unique_colour_count <= max_exact_colours:
            selected_clusters = [
                (
                    (int(unique_rgb[i, 0]), int(unique_rgb[i, 1]), int(unique_rgb[i, 2])),
                    int(counts[i]),
                )
                for i in range(unique_colour_count)
            ]
            algorithm_name = EXACT_ALGORITHM_NAME
            algorithm_version = EXACT_ALGORITHM_VERSION
            resolved_target: int | None = None
            resolved_strategy_label = "exact"
        elif perceptual_grouping:
            group_budget = min(
                max_target_colours,
                max(min_target_colours, int(exact_grouping_max_plates)),
            )
            resolved_target = estimate_perceptual_target_count(
                unique_rgb,
                counts,
                min_colours=max(min_target_colours, 8),
                max_colours=max(min_target_colours, group_budget),
            )
            if len(locked_rgbs) > resolved_target:
                resolved_target = min(max_target_colours, len(locked_rgbs))
            selected_clusters = extract_structure_aware_palette(
                rgb,
                visible_mask,
                target_colour_count=resolved_target,
                locked_colours=locked_rgbs,
                foreground_mask=foreground_mask,
                region_provider=StructuralRegionProvider(),
            )
            algorithm_name = EXACT_ALGORITHM_NAME
            algorithm_version = "2.0.0-perceptual"
            resolved_target = len(selected_clusters)
            resolved_strategy_label = "perceptual_exact"
        else:
            raise PaletteEngineError(
                code="EXACT_COLOUR_LIMIT_EXCEEDED",
                message=(
                    f"Artwork contains {unique_colour_count:,} unique colours, exceeding the Exact "
                    f"extraction limit of {max_exact_colours}. Enable Smart Perceptual Grouping "
                    "or choose Quantized palette reduction and set a target palette size."
                ),
            )
    elif mode == "quantized":
        if strategy == "spot_graphic":
            effective_strategy: Literal["spot_graphic", "photographic"] = "spot_graphic"
        elif strategy == "photographic":
            effective_strategy = "photographic"
        else:
            is_spot = (interior_fraction >= 0.35 and unique_colour_count <= 30_000) or (
                unique_colour_count <= 2_500 and interior_fraction >= 0.20
            )
            effective_strategy = "spot_graphic" if is_spot else "photographic"

        if auto_colour_count:
            resolved_target = estimate_optimal_ink_count(
                unique_rgb,
                counts,
                spot_weights if effective_strategy == "spot_graphic" else photo_weights,
                strategy=effective_strategy,
                min_colours=min_target_colours,
                max_colours=min(
                    max_target_colours,
                    16 if effective_strategy == "spot_graphic" else 32,
                ),
                locked_count=len(locked_rgbs),
            )
            if refine_inks:
                # Histogram estimates miss thin outline / accent inks on complex designs.
                # Over-segment, then let ink discovery prune whatever does not earn a
                # screen (measured: ink-count error 26 -> 6 on the ground-truth suite).
                resolved_target = max(
                    resolved_target,
                    min(
                        max_target_colours,
                        MAX_DISCOVERED_INKS,
                        round(_AUTO_OVERSEGMENT_FACTOR * resolved_target) + 2,
                    ),
                )
        else:
            resolved_target = (
                target_colour_count if target_colour_count is not None else 12
            )
        del photo_weights, spot_weights

        if resolved_target < min_target_colours or resolved_target > max_target_colours:
            raise PaletteEngineError(
                code="INVALID_TARGET_COLOUR_COUNT",
                message=(
                    f"Target palette size must be between {min_target_colours} and "
                    f"{max_target_colours} colours."
                ),
            )
        if len(locked_rgbs) > resolved_target:
            raise PaletteEngineError(
                code="TARGET_BELOW_LOCKED_COUNT",
                message=(
                    f"Target palette size ({resolved_target}) cannot be smaller than the number "
                    f"of locked colours ({len(locked_rgbs)})."
                ),
            )
        selected_clusters = extract_structure_aware_palette(
            rgb,
            visible_mask,
            target_colour_count=resolved_target,
            locked_colours=locked_rgbs,
            foreground_mask=foreground_mask,
            region_provider=(
                StructuralRegionProvider() if effective_strategy == "photographic" else None
            ),
        )
        algorithm_name = QUANTIZED_ALGORITHM_NAME
        algorithm_version = QUANTIZED_ALGORITHM_VERSION
        if refine_inks:
            refine_proxy_px = (
                400_000
                if (
                    effective_strategy == "photographic"
                    and total_pixels > 1_500_000
                    and unique_colour_count > 65_536
                )
                else _INK_REFINE_PROXY_PIXELS
            )
            selected_clusters = _refine_quantized_inks(
                rgb,
                visible_mask if foreground_mask is None else (visible_mask & foreground_mask),
                selected_clusters,
                set(locked_rgbs),
                chroma_subsampled=chroma_subsampled,
                discover=discover_inks,
                target=None if auto_colour_count else resolved_target,
                proxy_pixels=refine_proxy_px,
            )
            if auto_colour_count:
                resolved_target = len(selected_clusters)
            algorithm_version = QUANTIZED_REFINED_ALGORITHM_VERSION
        resolved_strategy_label = effective_strategy
    else:
        raise PaletteEngineError(
            "UNSUPPORTED_ANALYSIS_MODE", f"Unsupported analysis mode '{mode}'."
        )

    swatch_names = assign_unique_swatch_names([c_rgb for c_rgb, _ in selected_clusters])
    locked_set = set(locked_rgbs)
    entries: list[ExtractedColourSwatch] = []
    for index, ((c_rgb, pixel_count), display_name) in enumerate(
        zip(selected_clusters, swatch_names, strict=True), start=1
    ):
        r_val, g_val, b_val = c_rgb
        coverage = (
            round((pixel_count / analyzed_pixels) * 100.0, 2)
            if analyzed_pixels
            else 0.0
        )
        coverage = min(100.0, max(0.0, coverage))
        entries.append(
            ExtractedColourSwatch(
                entry_key=f"c-{index:03d}",
                display_name=display_name,
                hex_value=rgb_to_hex(r_val, g_val, b_val),
                rgb_r=r_val,
                rgb_g=g_val,
                rgb_b=b_val,
                pixel_count=pixel_count,
                coverage_percent=coverage,
                is_locked=c_rgb in locked_set,
                sort_order=index - 1,
            )
        )

    if mode == "exact":
        q_status = "passed"
        q_mean = 0.0
        q_p95 = 0.0
        q_max = 0.0
        q_tol = 100.0
        q_rec: int | None = None
        q_warnings: tuple[str, ...] = ()
    else:
        pal_arr = np.array([[e.rgb_r, e.rgb_g, e.rgb_b] for e in entries], dtype=np.uint8)
        summary = evaluate_palette_quality_summary(
            unique_rgb,
            counts,
            pal_arr,
            requested_target_count=resolved_target,
            unique_colour_count=unique_colour_count,
            max_target_colours=max_target_colours,
        )
        q_status = summary.quality_status
        q_mean = summary.mean_delta_e
        q_p95 = summary.p95_delta_e
        q_max = summary.max_delta_e
        q_tol = summary.coverage_within_tolerance_percent
        q_rec = summary.recommended_target_colours
        q_warnings = summary.warnings

    return PaletteAnalysisResult(
        mode=mode,
        algorithm_name=algorithm_name,
        algorithm_version=algorithm_version,
        target_colour_count=resolved_target,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        metadata=ImageAnalysisMetadata(
            width=width,
            height=height,
            total_pixels=total_pixels,
            analyzed_pixels=analyzed_pixels,
            transparent_pixels=transparent_pixels,
            unique_colour_count=unique_colour_count,
            colour_mode=source_mode,
            has_alpha=has_alpha,
            embedded_dpi_x=dpi_x,
            embedded_dpi_y=dpi_y,
        ),
        entries=entries,
        resolved_strategy=resolved_strategy_label,
        ignore_border_background=ignore_border_background,
        quality_status=q_status,
        mean_delta_e=q_mean,
        p95_delta_e=q_p95,
        max_delta_e=q_max,
        coverage_within_tolerance_percent=q_tol,
        recommended_target_colours=q_rec,
        quality_warnings=q_warnings,
    )


def _pil_chroma_subsampled(image: Image.Image) -> bool:
    """True when a Pillow image was decoded from a 4:2:0 / 4:2:2 JPEG."""
    try:
        from PIL import JpegImagePlugin

        return image.format == "JPEG" and int(JpegImagePlugin.get_sampling(image)) in (1, 2)
    except Exception:
        return False


def _file_chroma_subsampled(source: Path | IO[bytes]) -> bool:
    try:
        with Image.open(source) as im:
            return _pil_chroma_subsampled(im)
    except Exception:
        return False


def analyze_image_object(
    image: Image.Image,
    *,
    mode: Literal["exact", "quantized"] = "exact",
    target_colour_count: int | None = None,
    max_exact_colours: int = DEFAULT_MAX_EXACT_COLOURS,
    min_target_colours: int = DEFAULT_MIN_TARGET_COLOURS,
    max_target_colours: int = DEFAULT_MAX_TARGET_COLOURS,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    locked_hex_colours: list[str] | None = None,
    max_kmeans_iterations: int = DEFAULT_MAX_KMEANS_ITERATIONS,
    strategy: ExtractionStrategy = "auto",
    auto_colour_count: bool = False,
    ignore_border_background: bool = False,
    perceptual_grouping: bool = False,
    exact_grouping_max_plates: int = 32,
    refine_inks: bool = True,
    discover_inks: bool = True,
) -> PaletteAnalysisResult:
    """Analyze a Pillow image deterministically in Exact or Quantized mode."""
    width_raw, height_raw = image.size
    if width_raw <= 0 or height_raw <= 0:
        raise PaletteEngineError(
            "EMPTY_IMAGE", "Artwork dimensions must be greater than zero."
        )

    source_mode = str(image.mode)
    has_alpha = "A" in image.getbands() or "transparency" in image.info
    dpi_x, dpi_y = _extract_positive_dpi(image.info.get("dpi"))
    rgb, alpha = _normalize_pillow_to_srgb_arrays(image)
    height, width = int(rgb.shape[0]), int(rgb.shape[1])

    return _analyze_arrays(
        width=width,
        height=height,
        source_mode=source_mode,
        has_alpha=has_alpha,
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        rgb=rgb,
        alpha=alpha,
        mode=mode,
        target_colour_count=target_colour_count,
        max_exact_colours=max_exact_colours,
        min_target_colours=min_target_colours,
        max_target_colours=max_target_colours,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        locked_hex_colours=locked_hex_colours,
        max_kmeans_iterations=max_kmeans_iterations,
        strategy=strategy,
        auto_colour_count=auto_colour_count,
        ignore_border_background=ignore_border_background,
        perceptual_grouping=perceptual_grouping,
        exact_grouping_max_plates=exact_grouping_max_plates,
        refine_inks=refine_inks,
        discover_inks=discover_inks,
        chroma_subsampled=_pil_chroma_subsampled(image),
    )


def _read_header_metadata_pillow(
    source: Path | IO[bytes],
    *,
    max_image_pixels: int | None,
) -> tuple[int, int, str, bool, float | None, float | None]:
    previous_max = Image.MAX_IMAGE_PIXELS
    if max_image_pixels is not None:
        Image.MAX_IMAGE_PIXELS = max_image_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as opened:
                w, h = opened.size
                if max_image_pixels is not None and (w * h) > max_image_pixels:
                    raise PaletteEngineError(
                        code="IMAGE_TOO_LARGE_PIXELS",
                        message=(
                            "Artwork exceeds configured pixel safety limit for colour analysis."
                        ),
                    )
                exif = opened.getexif()
                orientation = int(exif.get(274, 1)) if exif else 1
                if orientation in (5, 6, 7, 8):
                    w, h = h, w
                mode = str(opened.mode)
                has_alpha = "A" in opened.getbands() or "transparency" in opened.info
                dpi_x, dpi_y = _extract_positive_dpi(opened.info.get("dpi"))
                return w, h, mode, has_alpha, dpi_x, dpi_y
    except PaletteEngineError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise PaletteEngineError(
            code="IMAGE_TOO_LARGE_PIXELS",
            message="Artwork exceeds configured pixel safety limit for colour analysis.",
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise PaletteEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message="Artwork image could not be decoded for colour analysis.",
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max


def count_unique_colours_file(
    file_path: Path,
    *,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    max_image_pixels: int | None = None,
) -> int:
    """Count exact unique visible RGB colours in O(N) time via pyvips without Exact limit checks."""
    try:
        vimg = pyvips.Image.new_from_file(str(file_path))
        rgb, alpha = _normalize_pyvips_to_srgb_arrays(
            vimg, max_image_pixels=max_image_pixels, apply_autorot=True
        )
        return _count_unique_rgb_fast(
            rgb,
            alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
        )
    except PaletteEngineError:
        raise
    except pyvips.Error as exc:
        raise PaletteEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message="Artwork image could not be decoded for colour inspection.",
        ) from exc


def analyze_image_file(
    file_path: Path,
    *,
    mode: Literal["exact", "quantized"] = "exact",
    target_colour_count: int | None = None,
    max_exact_colours: int = DEFAULT_MAX_EXACT_COLOURS,
    min_target_colours: int = DEFAULT_MIN_TARGET_COLOURS,
    max_target_colours: int = DEFAULT_MAX_TARGET_COLOURS,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    locked_hex_colours: list[str] | None = None,
    max_image_pixels: int | None = None,
    strategy: ExtractionStrategy = "auto",
    auto_colour_count: bool = False,
    ignore_border_background: bool = False,
    perceptual_grouping: bool = False,
    exact_grouping_max_plates: int = 32,
    refine_inks: bool = True,
    discover_inks: bool = True,
) -> PaletteAnalysisResult:
    """Safely open an artwork file via pyvips + EXIF autorot + ICC normalization and analyze."""
    _, _, source_mode, has_alpha, dpi_x, dpi_y = _read_header_metadata_pillow(
        file_path, max_image_pixels=max_image_pixels
    )
    _, _, rgb, alpha = load_normalized_srgb_from_file(
        file_path,
        max_dim=None,
        max_image_pixels=max_image_pixels,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        error_context="colour analysis",
    )
    height, width = int(rgb.shape[0]), int(rgb.shape[1])

    return _analyze_arrays(
        width=width,
        height=height,
        source_mode=source_mode,
        has_alpha=has_alpha,
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        rgb=rgb,
        alpha=alpha,
        mode=mode,
        target_colour_count=target_colour_count,
        max_exact_colours=max_exact_colours,
        min_target_colours=min_target_colours,
        max_target_colours=max_target_colours,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        locked_hex_colours=locked_hex_colours,
        max_kmeans_iterations=DEFAULT_MAX_KMEANS_ITERATIONS,
        strategy=strategy,
        auto_colour_count=auto_colour_count,
        ignore_border_background=ignore_border_background,
        perceptual_grouping=perceptual_grouping,
        exact_grouping_max_plates=exact_grouping_max_plates,
        refine_inks=refine_inks,
        discover_inks=discover_inks,
        chroma_subsampled=(
            mode == "quantized" and refine_inks and _file_chroma_subsampled(file_path)
        ),
    )


def analyze_image_bytes(
    data: bytes,
    *,
    mode: Literal["exact", "quantized"] = "exact",
    target_colour_count: int | None = None,
    max_exact_colours: int = DEFAULT_MAX_EXACT_COLOURS,
    min_target_colours: int = DEFAULT_MIN_TARGET_COLOURS,
    max_target_colours: int = DEFAULT_MAX_TARGET_COLOURS,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    locked_hex_colours: list[str] | None = None,
    max_image_pixels: int | None = None,
    strategy: ExtractionStrategy = "auto",
    auto_colour_count: bool = False,
    ignore_border_background: bool = False,
    perceptual_grouping: bool = False,
    exact_grouping_max_plates: int = 32,
    refine_inks: bool = True,
    discover_inks: bool = True,
) -> PaletteAnalysisResult:
    """Analyze in-memory artwork image bytes via pyvips + EXIF autorot + ICC normalization."""
    _, _, source_mode, has_alpha, dpi_x, dpi_y = _read_header_metadata_pillow(
        io.BytesIO(data), max_image_pixels=max_image_pixels
    )
    try:
        vimg = pyvips.Image.new_from_buffer(data, "")
        rgb, alpha = _normalize_pyvips_to_srgb_arrays(
            vimg, max_image_pixels=max_image_pixels, apply_autorot=True
        )
    except PaletteEngineError:
        raise
    except pyvips.Error as exc:
        raise PaletteEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message="Artwork image could not be decoded for colour analysis.",
        ) from exc

    height, width = int(rgb.shape[0]), int(rgb.shape[1])

    return _analyze_arrays(
        width=width,
        height=height,
        source_mode=source_mode,
        has_alpha=has_alpha,
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        rgb=rgb,
        alpha=alpha,
        mode=mode,
        target_colour_count=target_colour_count,
        max_exact_colours=max_exact_colours,
        min_target_colours=min_target_colours,
        max_target_colours=max_target_colours,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        locked_hex_colours=locked_hex_colours,
        max_kmeans_iterations=DEFAULT_MAX_KMEANS_ITERATIONS,
        strategy=strategy,
        auto_colour_count=auto_colour_count,
        ignore_border_background=ignore_border_background,
        perceptual_grouping=perceptual_grouping,
        exact_grouping_max_plates=exact_grouping_max_plates,
        refine_inks=refine_inks,
        discover_inks=discover_inks,
        chroma_subsampled=(
            mode == "quantized" and refine_inks and _file_chroma_subsampled(io.BytesIO(data))
        ),
    )
