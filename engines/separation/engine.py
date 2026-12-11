"""Pure deterministic colour separation mask generation and composite reconstruction engine."""

import hashlib
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import colour

from engines.palette.analyzer import (
    DEFAULT_ALPHA_THRESHOLD,
    PaletteEngineError,
    _normalize_pyvips_to_srgb_arrays,
    compute_active_foreground_mask,
)
from engines.palette.plates import _unmatte_soft_alpha_edges
from engines.palette.quantizer import (
    RegionGuidanceProvider,
    assign_pixels_ciede2000,
    compute_fullres_structure_maps,
    fast_ciede2000_top_k,
    sanitize_transparent_rgb,
    srgb_to_lab,
)
from engines.palette.validator import (
    CompositeValidationReport,
    validate_composite_and_plates,
)
from engines.separation.resolution import (
    DEFAULT_MAX_WORKING_MEGAPIXELS,
    choose_processing_scale,
    upscale_label_map,
)
from engines.separation.spot_separation import (
    SpotSeparationParams,
    detect_chroma_subsampling,
    restore_subsampled_chroma,
    separate_spot_colours,
)

SEPARATION_ALGORITHM_NAME = "deterministic_pixel_separation"
SEPARATION_ALGORITHM_VERSION = "3.0.0"
DEFAULT_SOFT_ALPHA_NOISE_FLOOR = 8  # alpha <= 8 snapped cleanly to 0 when coverage conserved
DEFAULT_NEAREST_MIN_SPECKLE_PX = 2
DEFAULT_SPOT_MIN_FEATURE_PX = 4  # rotary spot core: smallest engravable island / pinhole (px)

MatchingRule = Literal["exact_rgb", "nearest_cielab"]
MaskRepresentationMode = Literal["binary", "grayscale"]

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
    mask_representation: MaskRepresentationMode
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
    # Working screens are `processing_scale` x the uploaded artwork (source_width x height).
    processing_scale: int = 1
    source_width: int = 0
    source_height: int = 0
    min_speckle_px: int = 0
    validation: CompositeValidationReport | None = None
    # What the rotary spot core measured and applied to the artwork (None for other paths):
    # noise_sigma, denoise_applied, jpeg_repair_applied, detail_recovery, smoothing.
    input_report: dict[str, object] | None = None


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
    min_speckle_px: int | None = None,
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
    if min_speckle_px is not None and (
        isinstance(min_speckle_px, bool)
        or not isinstance(min_speckle_px, int)
        or min_speckle_px < 0
        or min_speckle_px > 64
    ):
        raise SeparationEngineError(
            code="INVALID_SPECKLE_CLEANUP",
            message="Speckle cleanup size must be an integer between 0 and 64 pixels.",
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


def decode_plate_mask_alpha_png(
    mask_png_bytes: bytes,
    *,
    expected_width: int,
    expected_height: int,
) -> NDArray[np.uint8]:
    """Decode a stored PNG mask (`0..255` uint8) and verify strict alignment dimensions."""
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
    return np.asarray(gray.cast("uchar").numpy(), dtype=np.uint8).reshape(h, w)


def decode_plate_mask_png(
    mask_png_bytes: bytes,
    *,
    expected_width: int,
    expected_height: int,
) -> NDArray[np.bool_]:
    """Decode a stored PNG binary mask and verify strict alignment dimensions."""
    return (
        decode_plate_mask_alpha_png(
            mask_png_bytes,
            expected_width=expected_width,
            expected_height=expected_height,
        )
        > 0
    )


_decode_mask_png_array = decode_plate_mask_png


def _reconstruct_composite_array_and_png(
    *,
    canvas_width: int,
    canvas_height: int,
    layers: list[CompositeMaskLayer],
) -> tuple[NDArray[np.uint8], bytes, str]:
    if canvas_width <= 0 or canvas_height <= 0:
        raise SeparationEngineError(
            code="INVALID_CANVAS_DIMENSIONS",
            message="Separation canvas dimensions must be greater than zero.",
        )

    comp_rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    comp_f: NDArray[np.float32] | None = None
    comp_a_f: NDArray[np.float32] | None = None
    # Iterate bottom-to-top (`reversed`) so sort_order=0 sits on top identically to Photoshop.
    for layer in reversed(layers):
        if not layer.is_visible:
            continue
        mask_u8 = decode_plate_mask_alpha_png(
            layer.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        has_soft = bool(np.any((mask_u8 > 0) & (mask_u8 < 255)))
        if has_soft and comp_f is None:
            comp_f = comp_rgba[:, :, :3].astype(np.float32)
            comp_a_f = comp_rgba[:, :, 3].astype(np.float32) / 255.0

        if comp_f is not None and comp_a_f is not None:
            af = (mask_u8.astype(np.float32) / 255.0)[:, :, None]
            lrgb = np.array([layer.rgb_r, layer.rgb_g, layer.rgb_b], dtype=np.float32)[
                None, None, :
            ]
            comp_f = lrgb * af + comp_f * (1.0 - af)
            comp_a_f = af[:, :, 0] + comp_a_f * (1.0 - af[:, :, 0])
        elif np.any(mask_u8 > 0):
            comp_rgba[mask_u8 > 0] = [
                int(layer.rgb_r),
                int(layer.rgb_g),
                int(layer.rgb_b),
                255,
            ]
        del mask_u8

    if comp_f is not None and comp_a_f is not None:
        comp_rgba[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
        comp_rgba[:, :, 3] = np.clip(np.rint(comp_a_f * 255.0), 0, 255).astype(np.uint8)
        del comp_f, comp_a_f

    vout = pyvips.Image.new_from_memory(comp_rgba.data, canvas_width, canvas_height, 4, "uchar")
    png_bytes = bytes(vout.write_to_buffer(".png", compression=6))
    del vout
    return comp_rgba, png_bytes, hashlib.sha256(png_bytes).hexdigest()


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
    comp_rgba, png_bytes, sha = _reconstruct_composite_array_and_png(
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        layers=layers,
    )
    del comp_rgba
    return png_bytes, sha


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
    Render a transparent RGBA ink-tinted preview directly from a stored binary or soft-alpha
    plate mask PNG without referencing original source artwork (`SRS FR-SEP-005`).
    """
    mask_u8 = decode_plate_mask_alpha_png(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    active = mask_u8 > 0
    if np.any(active):
        rgba[active, 0] = int(rgb_r)
        rgba[active, 1] = int(rgb_g)
        rgba[active, 2] = int(rgb_b)
        rgba[active, 3] = mask_u8[active]
    del mask_u8, active
    vout = pyvips.Image.new_from_memory(rgba.data, canvas_width, canvas_height, 4, "uchar")
    png_bytes = bytes(vout.write_to_buffer(".png", compression=6))
    del vout, rgba
    return png_bytes


def _project_triangle_barycentric_exact(
    pts: NDArray[np.float32],
    c0: NDArray[np.float32],
    c1: NDArray[np.float32],
    c2: NDArray[np.float32],
) -> tuple[NDArray[np.bool_], NDArray[np.float32], NDArray[np.float32], NDArray[np.float32]]:
    """Exact closed-form barycentric projection inside triangle `(c0, c1, c2)` where valid."""
    v0 = c1 - c0
    v1 = c2 - c0
    v2 = pts - c0
    d00 = np.sum(v0 * v0, axis=1)
    d01 = np.sum(v0 * v1, axis=1)
    d11 = np.sum(v1 * v1, axis=1)
    d20 = np.sum(v2 * v0, axis=1)
    d21 = np.sum(v2 * v1, axis=1)
    denom = d00 * d11 - d01 * d01
    valid_tri = denom > np.float32(1e-3)
    safe_denom = np.where(valid_tri, denom, np.float32(1.0))
    w1 = (d11 * d20 - d01 * d21) / safe_denom
    w2 = (d00 * d21 - d01 * d20) / safe_denom
    w0 = np.float32(1.0) - w1 - w2
    inside = valid_tri & (w0 >= 0.0) & (w1 >= 0.0) & (w2 >= 0.0)
    z0 = np.float32(0.0)
    z1 = np.float32(1.0)
    return (
        inside,
        np.asarray(np.clip(w0, z0, z1), dtype=np.float32),
        np.asarray(np.clip(w1, z0, z1), dtype=np.float32),
        np.asarray(np.clip(w2, z0, z1), dtype=np.float32),
    )


def _best_segment_projection(
    pts: NDArray[np.float32],
    c_a: NDArray[np.float32],
    c_b: NDArray[np.float32],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    seg = c_b - c_a
    seg_l2 = np.sum(seg * seg, axis=1)
    z0 = np.float32(0.0)
    z1 = np.float32(1.0)
    t = np.asarray(
        np.where(
            seg_l2 > np.float32(1e-3),
            np.clip(
                np.sum((pts - c_a) * seg, axis=1) / np.maximum(seg_l2, np.float32(1e-3)),
                z0,
                z1,
            ),
            z0,
        ),
        dtype=np.float32,
    )
    pred = c_a * (z1 - t[:, None]) + c_b * t[:, None]
    err = np.asarray(np.sum((pts - pred) ** 2, axis=1), dtype=np.float32)
    return t, err


_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_D65_WHITE = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)
_LAB_EPSILON = 216.0 / 24389.0
_LAB_KAPPA = 24389.0 / 27.0


def _srgb_f_to_linear01(rgb_f: NDArray[np.float32]) -> NDArray[np.float32]:
    scaled = np.clip(rgb_f.astype(np.float32) / np.float32(255.0), np.float32(0.0), np.float32(1.0))
    return np.asarray(
        np.where(
            scaled <= np.float32(0.04045),
            scaled / np.float32(12.92),
            np.power((scaled + np.float32(0.055)) / np.float32(1.055), np.float32(2.4)),
        ),
        dtype=np.float32,
    )


def _srgb_f_to_lab(rgb_f: NDArray[np.float32]) -> NDArray[np.float64]:
    """Convert float sRGB `[0..255]` `(N, 3)` into CIE L*a*b* (D65) without uint8 rounding loss."""
    scaled = np.clip(rgb_f.astype(np.float64) / 255.0, 0.0, 1.0)
    linear = np.where(
        scaled <= 0.04045,
        scaled / 12.92,
        np.power((scaled + 0.055) / 1.055, 2.4),
    )
    xyz_norm = (linear @ _SRGB_TO_XYZ.T) / _D65_WHITE
    f_xyz = np.where(
        xyz_norm > _LAB_EPSILON,
        np.cbrt(xyz_norm),
        (_LAB_KAPPA * xyz_norm + 16.0) / 116.0,
    )
    l_star = 116.0 * f_xyz[:, 1] - 16.0
    a_star = 500.0 * (f_xyz[:, 0] - f_xyz[:, 1])
    b_star = 200.0 * (f_xyz[:, 1] - f_xyz[:, 2])
    return np.stack([l_star, a_star, b_star], axis=1)


def _ciede2000_pairs(
    lab_a: NDArray[np.float64],
    lab_b: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Compute vectorized pairwise CIEDE2000 distances between matching `(N, 3)` Lab rows."""
    n = int(lab_a.shape[0])
    if n == 0:
        return np.empty(0, dtype=np.float64)
    out = np.empty(n, dtype=np.float64)
    chunk = 65_536
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        out[start:end] = np.asarray(
            colour.delta_E(lab_a[start:end], lab_b[start:end], method="CIE 2000"),
            dtype=np.float64,
        )
    return out


def _perceptual_pair_projection(
    pts_srgb: NDArray[np.float32],
    pts_lab: NDArray[np.float64],
    c_a: NDArray[np.float32],
    c_b: NDArray[np.float32],
    lab_a: NDArray[np.float32],
    lab_b: NDArray[np.float32],
) -> tuple[NDArray[np.float32], NDArray[np.float64]]:
    """
    Find interpolation weight `t in [0, 1]` along Normal (`Over`) blend `(1 - t) c_a + t c_b`
    minimizing perceptual CIE ΔE2000 error against `pts_lab`.
    """
    t_srgb, _ = _best_segment_projection(pts_srgb, c_a, c_b)
    t_lab, _ = _best_segment_projection(pts_lab.astype(np.float32), lab_a, lab_b)
    t_lin, _ = _best_segment_projection(
        _srgb_f_to_linear01(pts_srgb),
        _srgb_f_to_linear01(c_a),
        _srgb_f_to_linear01(c_b),
    )
    t_mid = np.float32(0.5) * (t_srgb + t_lab)

    pred_srgb = c_a * (np.float32(1.0) - t_srgb[:, None]) + c_b * t_srgb[:, None]
    de_srgb = _ciede2000_pairs(_srgb_f_to_lab(pred_srgb), pts_lab)

    best_t = t_srgb.copy()
    best_de = de_srgb

    for cand_t in (t_lab, t_lin, t_mid):
        differs = np.abs(cand_t - best_t) > np.float32(1e-3)
        if not np.any(differs):
            continue
        sub_lab = pts_lab[differs]
        sub_ca = c_a[differs]
        sub_cb = c_b[differs]
        sub_t = cand_t[differs]
        pred_sub = sub_ca * (np.float32(1.0) - sub_t[:, None]) + sub_cb * sub_t[:, None]
        de_sub = _ciede2000_pairs(_srgb_f_to_lab(pred_sub), sub_lab)
        better = de_sub < best_de[differs]
        if np.any(better):
            diff_idx = np.flatnonzero(differs)
            win_idx = diff_idx[better]
            best_t[win_idx] = sub_t[better]
            best_de[win_idx] = de_sub[better]

    return best_t, best_de


def _solve_soft_alpha_weights_unique_colours(
    uniq_rgb: NDArray[np.uint8],
    uniq_lab: NDArray[np.float64],
    sw_rgb: NDArray[np.uint8],
    sw_lab: NDArray[np.float64],
    *,
    tolerance_delta_e: float | None,
) -> tuple[
    NDArray[np.int32],
    NDArray[np.float32],
    NDArray[np.int32],
    NDArray[np.float32],
]:
    """
    Solve sparse bounded ink coverage weights (up to 3 active inks per pixel, `sum(w) == 1.0`)
    using linearized CIE L*a*b* / CIEDE2000 perceptual fidelity.
    """
    n_u = int(uniq_rgb.shape[0])
    k_cnt = int(sw_rgb.shape[0])
    idx3 = np.full((n_u, 3), -1, dtype=np.int32)
    w3 = np.zeros((n_u, 3), dtype=np.float32)
    if n_u == 0 or k_cnt == 0:
        return idx3, w3, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.float32)

    top_k = min(5, k_cnt)
    top_idx, top_de = fast_ciede2000_top_k(
        uniq_lab, sw_lab, top_k=top_k, pre_candidates=min(12, k_cnt)
    )
    primary = top_idx[:, 0].astype(np.int32)
    d0 = top_de[:, 0].astype(np.float32)

    active_mask = np.ones(n_u, dtype=np.bool_)
    if tolerance_delta_e is not None:
        active_mask = top_de[:, 0] <= (float(tolerance_delta_e) + 1e-9)
        primary = np.where(active_mask, primary, np.int32(-1))

    active_rows = np.flatnonzero(active_mask)
    if active_rows.size == 0:
        return idx3, w3, primary, d0

    if k_cnt == 1 or top_k < 2:
        idx3[active_rows, 0] = primary[active_rows]
        w3[active_rows, 0] = 1.0
        return idx3, w3, primary, d0

    pts_srgb = uniq_rgb[active_rows].astype(np.float32)
    sw_srgb = sw_rgb.astype(np.float32)
    sw_lab_f = sw_lab.astype(np.float32)
    a_i0 = top_idx[active_rows, 0]
    a_d0 = top_de[active_rows, 0]

    solid_local = a_d0 <= 1.15
    if np.any(solid_local):
        s_rows = active_rows[solid_local]
        idx3[s_rows, 0] = a_i0[solid_local]
        w3[s_rows, 0] = 1.0

    cand_local = np.flatnonzero(~solid_local)
    if cand_local.size == 0:
        return idx3, w3, primary, d0

    b_rows = active_rows[cand_local]
    b_pts = pts_srgb[cand_local]
    b_lab = uniq_lab[b_rows]
    idx_cand = top_idx[b_rows]
    i0 = idx_cand[:, 0]
    i1 = idx_cand[:, 1]
    de1 = top_de[b_rows, 0].astype(np.float64)

    best_pa = i0.copy()
    best_pb = i1.copy()
    best_t, best_de2 = _perceptual_pair_projection(
        b_pts, b_lab, sw_srgb[i0], sw_srgb[i1], sw_lab_f[i0], sw_lab_f[i1]
    )

    pair_list: list[tuple[int, int]] = []
    if top_k >= 3:
        pair_list.extend([(0, 2), (1, 2)])
    if top_k >= 4:
        pair_list.extend([(0, 3), (1, 3), (2, 3)])
    if top_k >= 5:
        pair_list.append((0, 4))

    for p_a, p_b in pair_list:
        ia = idx_cand[:, p_a]
        ib = idx_cand[:, p_b]
        t_ab, de_ab = _perceptual_pair_projection(
            b_pts, b_lab, sw_srgb[ia], sw_srgb[ib], sw_lab_f[ia], sw_lab_f[ib]
        )
        better = de_ab < best_de2
        if np.any(better):
            best_pa = np.where(better, ia, best_pa)
            best_pb = np.where(better, ib, best_pb)
            best_t = np.where(better, t_ab, best_t)
            best_de2 = np.where(better, de_ab, best_de2)

    noise_ratio = np.float32(float(DEFAULT_SOFT_ALPHA_NOISE_FLOOR + 0.5) / 255.0)
    best_t = np.where(
        best_t < noise_ratio,
        np.float32(0.0),
        np.where(best_t > (np.float32(1.0) - noise_ratio), np.float32(1.0), best_t),
    )

    # Evaluate up to 2 candidate 3-ink simplex triangles perceptually for smooth muted gradients
    best_tri_idx = np.zeros((len(b_rows), 3), dtype=np.int32)
    best_tri_w = np.zeros((len(b_rows), 3), dtype=np.float32)
    use_3 = np.zeros(len(b_rows), dtype=np.bool_)
    if top_k >= 3:
        b_lab_f = b_lab.astype(np.float32)
        b_lin_f = _srgb_f_to_linear01(b_pts)
        sw_lin_f = _srgb_f_to_linear01(sw_srgb)
        best_de3 = np.full(len(b_rows), np.inf, dtype=np.float64)
        tri_specs: list[tuple[int, int, int]] = [(0, 1, 2)]
        if top_k >= 4:
            tri_specs.append((0, 1, 3))
        for t0, t1, t2 in tri_specs:
            ia = idx_cand[:, t0]
            ib = idx_cand[:, t1]
            ic = idx_cand[:, t2]
            ca, cb, cc = sw_srgb[ia], sw_srgb[ib], sw_srgb[ic]
            la, lb, lc = sw_lab_f[ia], sw_lab_f[ib], sw_lab_f[ic]
            lna, lnb, lnc = sw_lin_f[ia], sw_lin_f[ib], sw_lin_f[ic]
            for in_tr, bw0, bw1, bw2 in (
                _project_triangle_barycentric_exact(b_pts, ca, cb, cc),
                _project_triangle_barycentric_exact(b_lin_f, lna, lnb, lnc),
                _project_triangle_barycentric_exact(b_lab_f, la, lb, lc),
            ):
                valid_w = (
                    in_tr
                    & (bw0 >= np.float32(0.04))
                    & (bw1 >= np.float32(0.04))
                    & (bw2 >= np.float32(0.04))
                )
                if not np.any(valid_w):
                    continue
                v_rows = np.flatnonzero(valid_w)
                va, vb, vc = bw0[v_rows], bw1[v_rows], bw2[v_rows]
                wsum = np.maximum(va + vb + vc, np.float32(1e-6))
                va, vb, vc = va / wsum, vb / wsum, vc / wsum
                pred3 = (
                    ca[v_rows] * va[:, None] + cb[v_rows] * vb[:, None] + cc[v_rows] * vc[:, None]
                )
                de3 = _ciede2000_pairs(_srgb_f_to_lab(pred3), b_lab[v_rows])
                improves = (
                    (best_de2[v_rows] > 2.0)
                    & (de3 < best_de2[v_rows] * 0.78)
                    & (de3 < best_de3[v_rows])
                )
                if np.any(improves):
                    win = v_rows[improves]
                    best_de3[win] = de3[improves]
                    best_tri_idx[win] = np.stack([ia[win], ib[win], ic[win]], axis=1)
                    best_tri_w[win] = np.stack([va[improves], vb[improves], vc[improves]], axis=1)
                    use_3[win] = True

    use_single = (~use_3) & (
        (best_de2 >= de1 * 0.88) | (best_t == np.float32(0.0)) | (best_t == np.float32(1.0))
    )
    single_winner = np.where(
        best_de2 >= de1 * 0.88,
        i0,
        np.where(best_t >= np.float32(0.5), best_pb, best_pa),
    )

    s_mask = np.flatnonzero(use_single)
    if s_mask.size > 0:
        sr = b_rows[s_mask]
        idx3[sr, 0] = single_winner[s_mask]
        w3[sr, 0] = np.float32(1.0)

    b2_mask = np.flatnonzero((~use_single) & (~use_3))
    if b2_mask.size > 0:
        br = b_rows[b2_mask]
        wa = np.float32(1.0) - best_t[b2_mask]
        wb = best_t[b2_mask]
        a_ge_b = wa >= wb
        idx3[br, 0] = np.where(a_ge_b, best_pa[b2_mask], best_pb[b2_mask])
        idx3[br, 1] = np.where(a_ge_b, best_pb[b2_mask], best_pa[b2_mask])
        w3[br, 0] = np.where(a_ge_b, wa, wb)
        w3[br, 1] = np.where(a_ge_b, wb, wa)

    b3_mask = np.flatnonzero(use_3)
    if b3_mask.size > 0:
        tr = b_rows[b3_mask]
        idx3[tr] = best_tri_idx[b3_mask]
        w3[tr] = best_tri_w[b3_mask]

    return idx3, w3, primary, d0


def _encode_top3_weights_to_alphas(
    top_idx: NDArray[np.int32] | NDArray[np.int16],
    top_w: NDArray[np.float32],
    active_mask: NDArray[np.bool_],
) -> tuple[NDArray[np.int32], NDArray[np.uint8]]:
    """
    Sort active `(H, W, 3)` weights descending by `sort_order` (bottommost layer first = 255)
    and convert directly to bottom-to-top Photoshop Normal (`Over`) `0..255` alpha values.
    """
    h, w, _ = top_idx.shape
    valid_slot = (top_idx >= 0) & (top_w > np.float32(0.0)) & active_mask[:, :, None]
    sort_key = np.where(valid_slot, top_idx.astype(np.int32), np.int32(-1))
    order = np.argsort(-sort_key, axis=2)

    s_idx = np.take_along_axis(top_idx.astype(np.int32), order, axis=2)
    s_w = np.take_along_axis(np.where(valid_slot, top_w, np.float32(0.0)), order, axis=2)
    w_sum = np.sum(s_w, axis=2, keepdims=True)
    safe_sum = np.where(w_sum > np.float32(1e-6), w_sum, np.float32(1.0))
    s_w = s_w / safe_sum

    slot_alpha = np.zeros((h, w, 3), dtype=np.uint8)
    pos0_active = active_mask & (s_idx[:, :, 0] >= 0) & (s_w[:, :, 0] > np.float32(0.0))
    slot_alpha[:, :, 0][pos0_active] = 255

    cum = s_w[:, :, 0].copy()
    for pos in (1, 2):
        wk = s_w[:, :, pos]
        pos_active = active_mask & (s_idx[:, :, pos] >= 0) & (wk > np.float32(0.0))
        if not np.any(pos_active):
            continue
        cum_next = cum + np.where(pos_active, wk, np.float32(0.0))
        ratio = np.where(pos_active, wk / np.maximum(cum_next, np.float32(1e-6)), np.float32(0.0))
        a_u8 = np.clip(np.rint(ratio * np.float32(255.0)), 1, 254).astype(np.uint8)
        drop_dust = pos_active & (a_u8 <= DEFAULT_SOFT_ALPHA_NOISE_FLOOR)
        if np.any(drop_dust):
            a_u8 = np.where(drop_dust, np.uint8(0), a_u8)
            pos_active = pos_active & ~drop_dust
            cum = cum + np.where(pos_active, wk, np.float32(0.0))
        else:
            cum = cum_next
        slot_alpha[:, :, pos][pos_active] = a_u8[pos_active]

    return np.where(slot_alpha > 0, s_idx, np.int32(-1)), slot_alpha


def _solve_soft_alpha_unique_colours(
    uniq_rgb: NDArray[np.uint8],
    uniq_lab: NDArray[np.float64],
    sw_rgb: NDArray[np.uint8],
    sw_lab: NDArray[np.float64],
    *,
    tolerance_delta_e: float | None,
) -> tuple[NDArray[np.uint8], NDArray[np.int32]]:
    """
    Backwards-compatible wrapper decomposing unique colours into bottom-to-top Normal (`Over`)
    soft-alpha values `(N_u, K)` using the perceptual CIE ΔE2000 sparse unmixing solver.
    """
    n_u = int(uniq_rgb.shape[0])
    k_cnt = int(sw_rgb.shape[0])
    alpha_uniq = np.zeros((n_u, k_cnt), dtype=np.uint8)
    if n_u == 0 or k_cnt == 0:
        return alpha_uniq, np.empty(0, dtype=np.int32)

    idx3, w3, primary, _ = _solve_soft_alpha_weights_unique_colours(
        uniq_rgb,
        uniq_lab,
        sw_rgb,
        sw_lab,
        tolerance_delta_e=tolerance_delta_e,
    )
    active = primary >= 0
    s_idx, s_alpha = _encode_top3_weights_to_alphas(
        idx3[:, None, :], w3[:, None, :], active[:, None]
    )
    s_idx_2d = s_idx[:, 0, :]
    s_a_2d = s_alpha[:, 0, :]
    for pos in range(3):
        valid = s_a_2d[:, pos] > 0
        if np.any(valid):
            alpha_uniq[valid, s_idx_2d[valid, pos]] = s_a_2d[valid, pos]
    return alpha_uniq, primary


def _guided_precompute_3ch(
    guide_rgb: NDArray[np.uint8],
    *,
    radius: int = 2,
    eps: float = 0.0015,
) -> tuple[
    NDArray[np.float32],
    NDArray[np.float32],
    NDArray[np.float32],
    tuple[NDArray[np.float32], ...],
    tuple[NDArray[np.float32], ...],
    int,
]:
    """Precompute Color Guided Image Filter (He et al. 2013) 3x3 inverse covariance factors."""
    ksize = 2 * radius + 1
    kbox = (ksize, ksize)
    ir = guide_rgb[:, :, 0].astype(np.float32) / np.float32(255.0)
    ig = guide_rgb[:, :, 1].astype(np.float32) / np.float32(255.0)
    ib = guide_rgb[:, :, 2].astype(np.float32) / np.float32(255.0)

    mr = np.asarray(
        cv2.boxFilter(ir, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    mg = np.asarray(
        cv2.boxFilter(ig, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    mb = np.asarray(
        cv2.boxFilter(ib, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )

    eps_f = np.float32(eps)
    rr = (
        np.asarray(
            cv2.boxFilter(ir * ir, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mr * mr
        + eps_f
    )
    rg = (
        np.asarray(
            cv2.boxFilter(ir * ig, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mr * mg
    )
    rb = (
        np.asarray(
            cv2.boxFilter(ir * ib, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mr * mb
    )
    gg = (
        np.asarray(
            cv2.boxFilter(ig * ig, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mg * mg
        + eps_f
    )
    gb = (
        np.asarray(
            cv2.boxFilter(ig * ib, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mg * mb
    )
    bb = (
        np.asarray(
            cv2.boxFilter(ib * ib, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mb * mb
        + eps_f
    )

    c00 = gg * bb - gb * gb
    c01 = rb * gb - rg * bb
    c02 = rg * gb - rb * gg
    c11 = rr * bb - rb * rb
    c12 = rb * rg - rr * gb
    c22 = rr * gg - rg * rg

    det = np.maximum(rr * c00 + rg * c01 + rb * c02, np.float32(1e-12))
    inv_det = np.float32(1.0) / det
    inv_cov = (
        c00 * inv_det,
        c01 * inv_det,
        c02 * inv_det,
        c11 * inv_det,
        c12 * inv_det,
        c22 * inv_det,
    )
    return ir, ig, ib, (mr, mg, mb), inv_cov, ksize


def _guided_apply_3ch(
    p: NDArray[np.float32],
    *,
    ir: NDArray[np.float32],
    ig: NDArray[np.float32],
    ib: NDArray[np.float32],
    means: tuple[NDArray[np.float32], ...],
    inv_cov: tuple[NDArray[np.float32], ...],
    ksize: int,
) -> NDArray[np.float32]:
    mr, mg, mb = means
    inv00, inv01, inv02, inv11, inv12, inv22 = inv_cov
    kbox = (ksize, ksize)

    mp = np.asarray(
        cv2.boxFilter(p, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    cov_r = (
        np.asarray(
            cv2.boxFilter(ir * p, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mr * mp
    )
    cov_g = (
        np.asarray(
            cv2.boxFilter(ig * p, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mg * mp
    )
    cov_b = (
        np.asarray(
            cv2.boxFilter(ib * p, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
            dtype=np.float32,
        )
        - mb * mp
    )

    ar = inv00 * cov_r + inv01 * cov_g + inv02 * cov_b
    ag = inv01 * cov_r + inv11 * cov_g + inv12 * cov_b
    ab = inv02 * cov_r + inv12 * cov_g + inv22 * cov_b
    b = mp - (ar * mr + ag * mg + ab * mb)

    mean_ar = np.asarray(
        cv2.boxFilter(ar, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    mean_ag = np.asarray(
        cv2.boxFilter(ag, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    mean_ab = np.asarray(
        cv2.boxFilter(ab, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    mean_b = np.asarray(
        cv2.boxFilter(b, -1, kbox, normalize=True, borderType=cv2.BORDER_REFLECT_101),
        dtype=np.float32,
    )
    return np.asarray(
        mean_ar * ir + mean_ag * ig + mean_ab * ib + mean_b,
        dtype=np.float32,
    )


def _insert_weight_into_top3(
    out_idx: NDArray[np.int32] | NDArray[np.int16],
    out_w: NDArray[np.float32],
    plate_idx: int,
    q_plate: NDArray[np.float32],
    *,
    active_mask: NDArray[np.bool_],
    noise_floor_w: float,
) -> None:
    """Maintain rolling top-3 heaviest plate weights per pixel without dense `(H, W, K)` RAM."""
    add_mask = active_mask & (q_plate >= np.float32(noise_floor_w))
    if not np.any(add_mask):
        return
    min_pos = np.argmin(out_w, axis=2)
    min_val = np.take_along_axis(out_w, min_pos[:, :, None], axis=2)[:, :, 0]
    replace = add_mask & (q_plate > min_val)
    if not np.any(replace):
        return
    ys, xs = np.nonzero(replace)
    ps = min_pos[ys, xs]
    out_idx[ys, xs, ps] = plate_idx
    out_w[ys, xs, ps] = q_plate[ys, xs]


def _potts_smooth_soft_alpha_support(
    top_idx: NDArray[np.int32] | NDArray[np.int16],
    top_w: NDArray[np.float32],
    primary_map: NDArray[np.int32] | NDArray[np.int16],
    *,
    guide_rgb: NDArray[np.uint8],
    in_tol_mask: NDArray[np.bool_],
    thin_stroke: NDArray[np.float32],
    region_labels: NDArray[np.int32] | None,
    sw_lab: NDArray[np.float64],
    k_cnt: int,
    tolerance_delta_e: float | None,
) -> tuple[
    NDArray[np.int32] | NDArray[np.int16],
    NDArray[np.float32],
    NDArray[np.int32] | NDArray[np.int16],
]:
    """
    Edge-preserving MRF/Potts region smoothing before Guided Filtering.

    Consolidates isolated 1px noise spikes inside smooth superpixels (`region_labels`) while
    strictly protecting thin veins (`thin_stroke >= 26`) and high-contrast details (`ΔE > 9`).
    """
    if k_cnt <= 1 or not np.any(in_tol_mask):
        return top_idx, top_w, primary_map

    h, w = primary_map.shape
    max_slot = np.argmax(top_w, axis=2)
    dom_labels = np.take_along_axis(top_idx.astype(np.int32), max_slot[:, :, None], axis=2)[:, :, 0]
    dom_labels = np.where(in_tol_mask, dom_labels, np.int32(-1))

    # Count 8-connected neighbor label votes (boosted 2x within identical superpixel region)
    same_reg_votes = np.zeros((h, w), dtype=np.float32)
    best_nbr = np.full((h, w), -1, dtype=np.int32)
    best_score = np.zeros((h, w), dtype=np.float32)
    own_score = np.zeros((h, w), dtype=np.float32)

    offsets = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    scores: dict[int, NDArray[np.float32]] = {}
    # Accumulate per-offset vote grids cleanly using shifted slices (O(8 * H * W) memory)
    center_reg = region_labels
    for lbl in range(k_cnt):
        m_lbl = in_tol_mask & (dom_labels == lbl)
        if not np.any(m_lbl):
            continue
        score_grid = np.zeros((h, w), dtype=np.float32)
        for dy, dx in offsets:
            y0, y1 = max(0, -dy), min(h, h - dy)
            x0, x1 = max(0, -dx), min(w, w - dx)
            ny0, ny1 = y0 + dy, y1 + dy
            nx0, nx1 = x0 + dx, x1 + dx
            hit = m_lbl[ny0:ny1, nx0:nx1] & in_tol_mask[y0:y1, x0:x1]
            if center_reg is not None:
                same_r = center_reg[ny0:ny1, nx0:nx1] == center_reg[y0:y1, x0:x1]
                reg_w = np.where(same_r, np.float32(1.5), np.float32(0.75))
                w_vote = np.where(hit, reg_w, np.float32(0.0))
            else:
                w_vote = hit.astype(np.float32)
            score_grid[y0:y1, x0:x1] += w_vote
        scores[lbl] = score_grid
        own_hit = dom_labels == lbl
        own_score = np.where(own_hit, score_grid, own_score)
        better = (~own_hit) & (score_grid > best_score)
        best_score = np.where(better, score_grid, best_score)
        best_nbr = np.where(better, np.int32(lbl), best_nbr)
    del scores, same_reg_votes

    cand = (
        in_tol_mask
        & (thin_stroke < np.float32(26.0))
        & (own_score <= np.float32(1.5))
        & (best_score >= np.float32(5.25))
        & (best_nbr >= 0)
        & (best_nbr != dom_labels)
    )
    if not np.any(cand):
        return top_idx, top_w, primary_map

    ys, xs = np.nonzero(cand)
    src_lab = srgb_to_lab(guide_rgb[ys, xs])
    de_cur = _ciede2000_pairs(src_lab, sw_lab[dom_labels[ys, xs]])
    nbrs = best_nbr[ys, xs]
    de_nbr = _ciede2000_pairs(src_lab, sw_lab[nbrs])
    ok = (de_nbr - de_cur) <= 9.0
    if tolerance_delta_e is not None:
        ok &= de_nbr <= (float(tolerance_delta_e) + 1e-9)
    if not np.any(ok):
        return top_idx, top_w, primary_map

    oy, ox = ys[ok], xs[ok]
    onbr = nbrs[ok]
    out_idx = top_idx.copy()
    out_w = top_w.copy()
    out_primary = primary_map.copy()
    out_idx[oy, ox, 0] = onbr.astype(out_idx.dtype, copy=False)
    out_idx[oy, ox, 1:] = -1
    out_w[oy, ox, 0] = np.float32(1.0)
    out_w[oy, ox, 1:] = np.float32(0.0)
    out_primary[oy, ox] = onbr.astype(out_primary.dtype, copy=False)
    return out_idx, out_w, out_primary


def _refine_soft_alpha_spatial_guided(
    top_idx: NDArray[np.int32] | NDArray[np.int16],
    top_w: NDArray[np.float32],
    *,
    primary_map: NDArray[np.int32] | NDArray[np.int16],
    guide_rgb: NDArray[np.uint8],
    in_tol_mask: NDArray[np.bool_],
    thin_stroke: NDArray[np.float32],
    k_cnt: int,
    noise_floor_w: float,
    region_labels: NDArray[np.int32] | None = None,
    sw_lab: NDArray[np.float64] | None = None,
    tolerance_delta_e: float | None = None,
) -> tuple[NDArray[np.int32] | NDArray[np.int16], NDArray[np.float32]]:
    """
    Edge-preserving Potts/region pre-smoothing + Joint Color Guided Image Filtering on sparse
    plate weight maps.

    Produces smooth anti-aliased ramps along curves and gradients, suppresses transition noise,
    protects thin veins/outlines via `thin_stroke`, enforces sparsity (<= 3 inks/pixel), snaps
    negligible low-alpha dust below `noise_floor_w` to 0, and conserves foreground coverage.
    """
    if sw_lab is not None:
        top_idx, top_w, primary_map = _potts_smooth_soft_alpha_support(
            top_idx,
            top_w,
            primary_map,
            guide_rgb=guide_rgb,
            in_tol_mask=in_tol_mask,
            thin_stroke=thin_stroke,
            region_labels=region_labels,
            sw_lab=sw_lab,
            k_cnt=k_cnt,
            tolerance_delta_e=tolerance_delta_e,
        )

    h, w = primary_map.shape
    sanitized = sanitize_transparent_rgb(guide_rgb, in_tol_mask)
    ir, ig, ib, means, inv_cov, ksize = _guided_precompute_3ch(sanitized, radius=2, eps=0.0012)
    del sanitized

    out_idx = np.full_like(top_idx, -1)
    out_w = np.zeros_like(top_w)
    preserve = np.clip((thin_stroke - np.float32(55.0)) / np.float32(55.0), 0.0, 0.65)
    has_preserve = bool(np.any(preserve > np.float32(0.01)))

    raw_p = np.zeros((h, w), dtype=np.float32)
    for k_i in range(k_cnt):
        raw_p.fill(0.0)
        any_k = False
        for m in range(3):
            sel = in_tol_mask & (top_idx[:, :, m] == k_i) & (top_w[:, :, m] > np.float32(0.0))
            if np.any(sel):
                raw_p[sel] = top_w[:, :, m][sel]
                any_k = True
        if not any_k:
            continue

        q_k = _guided_apply_3ch(
            raw_p, ir=ir, ig=ig, ib=ib, means=means, inv_cov=inv_cov, ksize=ksize
        )
        np.clip(q_k, np.float32(0.0), np.float32(1.0), out=q_k)
        if has_preserve:
            q_k = raw_p * preserve + q_k * (np.float32(1.0) - preserve)

        _insert_weight_into_top3(
            out_idx,
            out_w,
            k_i,
            q_k,
            active_mask=in_tol_mask,
            noise_floor_w=noise_floor_w,
        )

    # Guarantee 100% coverage conservation on all visible in-tolerance pixels
    empty_vis = in_tol_mask & (np.sum(out_w, axis=2) <= np.float32(1e-6))
    if np.any(empty_vis):
        ys, xs = np.nonzero(empty_vis)
        out_idx[ys, xs, 0] = primary_map[ys, xs]
        out_w[ys, xs, 0] = np.float32(1.0)
        out_idx[ys, xs, 1:] = -1
        out_w[ys, xs, 1:] = np.float32(0.0)

    # Renormalize active top-3 weights cleanly
    w_sum = np.sum(out_w, axis=2, keepdims=True)
    safe_sum = np.where(w_sum > np.float32(1e-6), w_sum, np.float32(1.0))
    out_w = np.where(in_tol_mask[:, :, None], out_w / safe_sum, np.float32(0.0))
    return out_idx, out_w


def _compute_dominant_kept_neighbor(
    dom_labels: NDArray[np.int32],
    kept_mask: NDArray[np.bool_],
    k_cnt: int,
) -> NDArray[np.int32]:
    """
    Find the dominant kept plate label for every pixel using 3x3 8-connected neighbor voting
    first (preventing orphan islands from staying disconnected), falling back to 5x5 then
    nearest kept Voronoi only when no 3x3 kept pixel touches an orphan cluster.
    Memory complexity is strictly `O(H * W)` regardless of `k_cnt`.
    """
    h, w = dom_labels.shape
    best_3 = np.full((h, w), -1, dtype=np.int32)
    max_v3 = np.zeros((h, w), dtype=np.float32)
    best_5 = np.full((h, w), -1, dtype=np.int32)
    max_v5 = np.zeros((h, w), dtype=np.float32)
    layer_buf = np.zeros((h, w), dtype=np.float32)

    for lbl in range(k_cnt):
        m_lbl = kept_mask & (dom_labels == lbl)
        if not np.any(m_lbl):
            continue
        layer_buf.fill(0.0)
        layer_buf[m_lbl] = 1.0
        v3 = np.asarray(
            cv2.boxFilter(layer_buf, -1, (3, 3), normalize=False, borderType=cv2.BORDER_CONSTANT),
            dtype=np.float32,
        )
        better3 = v3 > max_v3
        if np.any(better3):
            max_v3 = np.where(better3, v3, max_v3)
            best_3 = np.where(better3, np.int32(lbl), best_3)

        v5 = np.asarray(
            cv2.boxFilter(layer_buf, -1, (5, 5), normalize=False, borderType=cv2.BORDER_CONSTANT),
            dtype=np.float32,
        )
        better5 = v5 > max_v5
        if np.any(better5):
            max_v5 = np.where(better5, v5, max_v5)
            best_5 = np.where(better5, np.int32(lbl), best_5)

    best_nbr = np.where(max_v3 > 0.0, best_3, best_5)
    has_nbr = (max_v3 > 0.0) | (max_v5 > 0.0)
    if np.any(~has_nbr & ~kept_mask):
        src_miss = (~kept_mask).astype(np.uint8)
        _, dt_labels = cv2.distanceTransformWithLabels(
            src_miss, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        kept_flat_idx = np.flatnonzero(kept_mask.reshape(-1))
        if kept_flat_idx.size > 0:
            flat_lmap = dom_labels.reshape(-1)
            idx_map = np.clip(dt_labels.reshape(-1).astype(np.int64) - 1, 0, len(kept_flat_idx) - 1)
            voronoi_nbr = flat_lmap[kept_flat_idx[idx_map]].reshape(h, w)
            best_nbr = np.where(has_nbr, best_nbr, voronoi_nbr)
    return best_nbr


_OFFSETS_3X3: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)
_OFFSETS_5X5_RING: tuple[tuple[int, int], ...] = tuple(
    (dy, dx) for dy in range(-2, 3) for dx in range(-2, 3) if max(abs(dy), abs(dx)) == 2
)


def _pick_color_aware_kept_neighbors(
    ys: NDArray[np.intp],
    xs: NDArray[np.intp],
    *,
    dom_labels: NDArray[np.int32],
    kept_mask: NDArray[np.bool_],
    exclude_label: NDArray[np.int32] | int,
    src_lab: NDArray[np.float64],
    sw_lab: NDArray[np.float64],
    region_labels: NDArray[np.int32] | None = None,
) -> NDArray[np.int32]:
    """
    Pick the surrounding kept plate (`!= exclude_label`) minimizing perceptual Lab distance
    to `src_lab` (3x3 kept neighborhood first, then 5x5 ring, then nearest kept Voronoi).
    """
    m = int(ys.size)
    if m == 0:
        return np.empty(0, dtype=np.int32)
    h, w = dom_labels.shape

    def _eval_offsets(
        rows: NDArray[np.intp],
        offs: tuple[tuple[int, int], ...],
    ) -> NDArray[np.int32]:
        ry, rx = ys[rows], xs[rows]
        excl_r = (
            exclude_label[rows]
            if isinstance(exclude_label, np.ndarray)
            else np.int32(exclude_label)
        )
        c_mat = np.full((rows.size, len(offs)), -1, dtype=np.int32)
        same_reg_mat = np.zeros((rows.size, len(offs)), dtype=np.bool_)
        c_any_mat = np.full((rows.size, len(offs)), -1, dtype=np.int32)
        any_reg_mat = np.zeros((rows.size, len(offs)), dtype=np.bool_)
        for idx_o, (dy, dx) in enumerate(offs):
            ny = ry + dy
            nx = rx + dx
            inb = (ny >= 0) & (ny < h) & (nx >= 0) & (nx < w)
            cny = np.clip(ny, 0, h - 1)
            cnx = np.clip(nx, 0, w - 1)
            lbl_n = dom_labels[cny, cnx]
            ok_any = inb & (lbl_n >= 0) & (lbl_n != excl_r)
            ok = ok_any & kept_mask[cny, cnx]
            c_mat[ok, idx_o] = lbl_n[ok]
            c_any_mat[ok_any, idx_o] = lbl_n[ok_any]
            if region_labels is not None:
                same_r = region_labels[cny, cnx] == region_labels[ry, rx]
                same_reg_mat[ok, idx_o] = same_r[ok]
                any_reg_mat[ok_any, idx_o] = same_r[ok_any]

        valid = c_mat >= 0
        any_valid = np.any(valid, axis=1)
        out = np.full(rows.size, -1, dtype=np.int32)

        best_kept_d2 = np.full(rows.size, np.float64(1e18), dtype=np.float64)
        if np.any(any_valid):
            safe_c = np.where(valid, c_mat, 0)
            cand_labs = sw_lab[safe_c]
            diff = src_lab[rows][:, None, :] - cand_labs
            d2 = np.sum(diff * diff, axis=2)
            if region_labels is not None:
                d2 = np.where(same_reg_mat, d2 - 4.0, d2)
            d2 = np.where(valid, d2, np.float64(1e18))
            best_o = np.argmin(d2, axis=1)
            row_idx = np.arange(rows.size)
            best_kept_d2 = d2[row_idx, best_o]
            out = np.where(any_valid, c_mat[row_idx, best_o], np.int32(-1))

        # If all kept 3x3 neighbors are high-contrast (e.g., separated by a 1px thin rim/vein),
        # prefer an immediately adjacent non-kept 3x3 plate that improves Lab match closely,
        # uniting fragmented 1px curve dashes rather than jumping across a gap!
        valid_any = c_any_mat >= 0
        need_bridge = (out < 0) | (best_kept_d2 > 144.0)
        if np.any(need_bridge & np.any(valid_any, axis=1)):
            safe_a = np.where(valid_any, c_any_mat, 0)
            cand_a = sw_lab[safe_a]
            diff_a = src_lab[rows][:, None, :] - cand_a
            d2_a = np.sum(diff_a * diff_a, axis=2)
            if region_labels is not None:
                d2_a = np.where(any_reg_mat, d2_a - 4.0, d2_a)
            d2_a = np.where(valid_any, d2_a, np.float64(1e18))
            best_oa = np.argmin(d2_a, axis=1)
            row_idx = np.arange(rows.size)
            min_d2_a = d2_a[row_idx, best_oa]
            use_adj = (
                need_bridge
                & np.any(valid_any, axis=1)
                & ((out < 0) | (min_d2_a < best_kept_d2 * 0.45))
            )
            out = np.where(use_adj, c_any_mat[row_idx, best_oa], out)

        return out

    all_rows = np.arange(m, dtype=np.intp)
    chosen = _eval_offsets(all_rows, _OFFSETS_3X3)
    miss5 = np.flatnonzero(chosen < 0)
    if miss5.size > 0:
        c5 = _eval_offsets(miss5, _OFFSETS_5X5_RING)
        chosen[miss5] = c5

    miss_v = np.flatnonzero(chosen < 0)
    if miss_v.size > 0:
        if isinstance(exclude_label, int):
            valid_kept = kept_mask & (dom_labels >= 0) & (dom_labels != exclude_label)
            kept_flat_idx = np.flatnonzero(valid_kept.reshape(-1))
            if kept_flat_idx.size > 0:
                _, dt_labels = cv2.distanceTransformWithLabels(
                    (~valid_kept).astype(np.uint8),
                    cv2.DIST_L2,
                    5,
                    labelType=cv2.DIST_LABEL_PIXEL,
                )
                flat_dom = dom_labels.reshape(-1)
                idx_map = np.clip(
                    dt_labels.reshape(-1).astype(np.int64) - 1,
                    0,
                    len(kept_flat_idx) - 1,
                )
                vor = flat_dom[kept_flat_idx[idx_map]].reshape(h, w)
                chosen[miss_v] = vor[ys[miss_v], xs[miss_v]]
        else:
            # Per-pixel exclusion fallback via global non-self nearest Lab kept plate
            present_kept = np.unique(dom_labels[kept_mask & (dom_labels >= 0)])
            if present_kept.size > 0:
                p_labs = sw_lab[present_kept]
                for r in miss_v:
                    excl = int(exclude_label[r])
                    d2 = np.sum((src_lab[r][None, :] - p_labs) ** 2, axis=1)
                    d2 = np.where(present_kept == excl, np.float64(1e18), d2)
                    best_p = int(present_kept[int(np.argmin(d2))])
                    if best_p != excl:
                        chosen[r] = best_p

    return chosen


def _despeckle_soft_alpha_top3(
    top_idx: NDArray[np.int32] | NDArray[np.int16],
    top_w: NDArray[np.float32],
    *,
    match_rgb: NDArray[np.uint8],
    in_tol_mask: NDArray[np.bool_],
    sw_rgb: NDArray[np.uint8],
    sw_lab: NDArray[np.float64],
    min_speckle_px: int,
    tolerance_delta_e: float | None,
    noise_floor_w: float,
    region_labels: NDArray[np.int32] | None = None,
) -> tuple[NDArray[np.int32] | NDArray[np.int16], NDArray[np.float32]]:
    """
    Eliminate isolated `<= min_speckle_px` islands on soft-alpha plates without creating holes
    or erasing high-contrast micro-details (thin veins, highlights, typography).

    Uses color-aware kept-neighbor matching (`!= k_i`) across both full active support (`w > 0`)
    and print-blocking core alpha (`w >= 16/255`) over iterative convergence passes.
    """
    k_cnt = int(sw_rgb.shape[0])
    if min_speckle_px <= 0 or k_cnt <= 1 or not np.any(in_tol_mask):
        return top_idx, top_w

    sw_f = sw_rgb.astype(np.float32)
    out_idx = top_idx.copy()
    out_w = top_w.copy()
    core_w = float(15.5 / 255.0)

    def _plate_weight_grid(k_val: int) -> NDArray[np.float32]:
        grid = np.zeros(in_tol_mask.shape, dtype=np.float32)
        for m_s in range(3):
            sel = in_tol_mask & (out_idx[:, :, m_s] == k_val) & (out_w[:, :, m_s] > np.float32(0.0))
            if np.any(sel):
                grid[sel] += out_w[:, :, m_s][sel]
        return grid

    def _plate_cond_alpha_grid(k_val: int) -> NDArray[np.float32]:
        wk_g = np.zeros(in_tol_mask.shape, dtype=np.float32)
        cum_lower = np.zeros(in_tol_mask.shape, dtype=np.float32)
        for m_s in range(3):
            idx_m = out_idx[:, :, m_s]
            w_m = out_w[:, :, m_s]
            valid_m = in_tol_mask & (idx_m >= 0) & (w_m > np.float32(0.0))
            is_k = valid_m & (idx_m == k_val)
            if np.any(is_k):
                wk_g[is_k] += w_m[is_k]
            is_lower_or_eq = valid_m & (idx_m >= k_val)
            if np.any(is_lower_or_eq):
                cum_lower[is_lower_or_eq] += w_m[is_lower_or_eq]
        has_lower = cum_lower > (wk_g + np.float32(1e-6))
        return np.where(has_lower, wk_g / np.maximum(cum_lower, np.float32(1e-6)), wk_g)

    for _outer in range(3):
        changed_in_pass = False

        max_slot = np.argmax(out_w, axis=2)
        dom_labels = np.take_along_axis(out_idx.astype(np.int32), max_slot[:, :, None], axis=2)[
            :, :, 0
        ]
        dom_labels = np.where(in_tol_mask, dom_labels, np.int32(-1))

        kept_mask = np.zeros_like(in_tol_mask, dtype=np.bool_)
        for lbl in range(k_cnt):
            reg = (dom_labels == lbl) & in_tol_mask
            if not np.any(reg):
                continue
            n_cc, cc_map, stats, _ = cv2.connectedComponentsWithStats(
                reg.astype(np.uint8), connectivity=8
            )
            if n_cc <= 1:
                continue
            areas = stats[:, cv2.CC_STAT_AREA]
            keep_ids = areas > min_speckle_px
            keep_ids[0] = False
            kept_mask |= keep_ids[cc_map]

        if not np.any(kept_mask):
            break

        for stage in ("all", "core"):
            thresh = np.float32(0.0) if stage == "all" else np.float32(core_w)
            for k_i in range(k_cnt):
                wk_grid = _plate_weight_grid(k_i)
                if stage == "all":
                    has_k = in_tol_mask & (wk_grid > thresh)
                else:
                    cond_a = _plate_cond_alpha_grid(k_i)
                    has_k = in_tol_mask & ((wk_grid >= thresh) | (cond_a >= thresh))
                if not np.any(has_k):
                    continue

                n_cc, cc_map, stats, _ = cv2.connectedComponentsWithStats(
                    has_k.astype(np.uint8), connectivity=8
                )
                if n_cc <= 1:
                    continue
                areas = stats[:, cv2.CC_STAT_AREA]
                small_flag = areas <= min_speckle_px
                small_flag[0] = False
                if not np.any(small_flag):
                    continue

                cand_mask = small_flag[cc_map]
                ys, xs = np.nonzero(cand_mask)
                if ys.size == 0:
                    continue

                c_idx = out_idx[ys, xs]
                c_w = out_w[ys, xs]
                is_slot_k = c_idx == k_i
                wk = np.sum(np.where(is_slot_k, c_w, np.float32(0.0)), axis=1)
                other_w_arr = np.where((~is_slot_k) & (c_idx >= 0), c_w, np.float32(0.0))
                other_sum = np.sum(other_w_arr, axis=1)
                can_drop = (other_sum >= np.float32(0.25)) & (wk < np.float32(0.50))

                valid_c = c_idx >= 0
                safe_c_idx = np.where(valid_c, c_idx, 0)
                cur_rgb = np.sum(sw_f[safe_c_idx] * c_w[:, :, None], axis=1)
                src_lab = srgb_to_lab(match_rgb[ys, xs])
                de_cur = _ciede2000_pairs(src_lab, _srgb_f_to_lab(cur_rgb))

                nbr_k = _pick_color_aware_kept_neighbors(
                    ys,
                    xs,
                    dom_labels=dom_labels,
                    kept_mask=kept_mask,
                    exclude_label=k_i,
                    src_lab=src_lab,
                    sw_lab=sw_lab,
                    region_labels=region_labels,
                )
                can_sub = (nbr_k >= 0) & (nbr_k != k_i)

                # Evaluate drop-only vs neighbor-substitute perceptually and pick lowest ΔE2000
                de_drop = np.full(ys.size, np.float64(999.0), dtype=np.float64)
                if np.any(can_drop):
                    d_other_w = other_w_arr[can_drop] / np.maximum(
                        other_sum[can_drop][:, None], np.float32(1e-6)
                    )
                    d_rgb = np.sum(sw_f[safe_c_idx[can_drop]] * d_other_w[:, :, None], axis=1)
                    de_drop[can_drop] = _ciede2000_pairs(src_lab[can_drop], _srgb_f_to_lab(d_rgb))

                de_sub = np.full(ys.size, np.float64(999.0), dtype=np.float64)
                if np.any(can_sub):
                    s_w = np.where(is_slot_k[can_sub], np.float32(0.0), c_w[can_sub])
                    s_other_rgb = np.sum(sw_f[safe_c_idx[can_sub]] * s_w[:, :, None], axis=1)
                    s_rgb = s_other_rgb + sw_f[nbr_k[can_sub]] * wk[can_sub][:, None]
                    de_sub[can_sub] = _ciede2000_pairs(src_lab[can_sub], _srgb_f_to_lab(s_rgb))

                choose_drop = can_drop & ((~can_sub) | (de_drop <= (de_sub + 0.75)))
                best_de = np.where(choose_drop, de_drop, de_sub)
                possible = can_drop | can_sub

                tol_ok = np.ones(ys.size, dtype=np.bool_)
                if tolerance_delta_e is not None:
                    tol_ok = best_de <= (float(tolerance_delta_e) + 1e-9)

                delta_cost = np.where(possible, best_de - de_cur, np.float64(999.0))
                comp_ids = np.asarray(cc_map[ys, xs], dtype=np.intp)
                sum_cost = np.bincount(comp_ids, weights=delta_cost, minlength=n_cc)
                cnt_cost = np.maximum(np.bincount(comp_ids, minlength=n_cc), 1)
                mean_cost = sum_cost / cnt_cost

                protect_comp = np.zeros(n_cc, dtype=np.bool_)
                for cid in np.flatnonzero(small_flag):
                    area_c = int(areas[cid])
                    mc = float(mean_cost[cid])
                    if (area_c >= 3 and mc >= 12.0) or mc >= 14.5:
                        protect_comp[cid] = True

                apply_local = (~protect_comp[comp_ids]) & tol_ok & possible
                if not np.any(apply_local):
                    continue

                changed_in_pass = True
                ay = ys[apply_local]
                ax = xs[apply_local]
                adrop = choose_drop[apply_local]
                anbr = nbr_k[apply_local]
                awk = wk[apply_local]

                cur_sub_idx = out_idx[ay, ax]
                cur_sub_w = out_w[ay, ax]

                slot_mask = cur_sub_idx == k_i
                cur_sub_idx = np.where(slot_mask, -1, cur_sub_idx)
                cur_sub_w = np.where(slot_mask, np.float32(0.0), cur_sub_w)

                need_add = ~adrop
                if np.any(need_add):
                    nnbr = anbr[need_add]
                    nawk = awk[need_add]
                    sub_i = cur_sub_idx[need_add]
                    sub_w = cur_sub_w[need_add]
                    has_nbr_slot = (
                        (sub_i[:, 0] == nnbr) | (sub_i[:, 1] == nnbr) | (sub_i[:, 2] == nnbr)
                    )
                    for m_s in range(3):
                        hit = has_nbr_slot & (sub_i[:, m_s] == nnbr)
                        if np.any(hit):
                            sub_w[hit, m_s] += nawk[hit]
                    miss = ~has_nbr_slot
                    if np.any(miss):
                        min_s = np.argmin(sub_w[miss], axis=1)
                        m_idx = np.flatnonzero(miss)
                        sub_i[m_idx, min_s] = nnbr[miss]
                        sub_w[m_idx, min_s] = nawk[miss]
                    cur_sub_idx[need_add] = sub_i
                    cur_sub_w[need_add] = sub_w

                sub_sum = np.sum(cur_sub_w, axis=1, keepdims=True)
                cur_sub_w = cur_sub_w / np.maximum(sub_sum, np.float32(1e-6))

                out_idx[ay, ax] = cur_sub_idx
                out_w[ay, ax] = cur_sub_w

        if not changed_in_pass:
            break

    # Final noise-floor cleanup + renormalization across in_tol_mask
    below_floor = (out_w > np.float32(0.0)) & (out_w < np.float32(noise_floor_w))
    if np.any(below_floor):
        keep_max = np.argmax(out_w, axis=2)
        for m_s in range(3):
            drop_m = below_floor[:, :, m_s] & (keep_max != m_s)
            if np.any(drop_m):
                out_w[:, :, m_s][drop_m] = np.float32(0.0)
                out_idx[:, :, m_s][drop_m] = -1

    w_sum = np.sum(out_w, axis=2, keepdims=True)
    safe_sum = np.where(w_sum > np.float32(1e-6), w_sum, np.float32(1.0))
    out_w = np.where(in_tol_mask[:, :, None], out_w / safe_sum, np.float32(0.0))
    return out_idx, out_w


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
    - `nearest_cielab` (or `exact_rgb` with tolerance > 0): perceptual CIEDE2000 nearest
      match with lowest-index tie-breaking (`sort_order`), masking > `tolerance_delta_e` to -1.
    """
    n_uniq = uniq_packed.shape[0]
    if matching_rule == "exact_rgb" and (tolerance_delta_e is None or tolerance_delta_e == 0.0):
        exact_lut: dict[int, int] = {}
        for idx, entry in enumerate(ordered_entries):
            packed_sw = (int(entry.rgb_r) << 16) | (int(entry.rgb_g) << 8) | int(entry.rgb_b)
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


def _refine_binary_ambiguous_speckles(
    label_map: NDArray[np.int32],
    *,
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    low_margin_mask: NDArray[np.bool_],
    k_cnt: int,
    sw_lab: NDArray[np.float64] | None = None,
    region_labels: NDArray[np.int32] | None = None,
    tolerance_delta_e: float | None = None,
    thin_stroke: NDArray[np.float32] | None = None,
    local_range: NDArray[np.float32] | None = None,
) -> NDArray[np.int32]:
    """
    Edge-aware Potts/MRF smoothing over ambiguous or isolated low-support pixels while
    strictly protecting 1-2 px veins (`thin_stroke`), region boundaries, and `tolerance_delta_e`.
    """
    h, w = label_map.shape
    if h < 12 or w < 12 or k_cnt <= 1 or k_cnt > 48:
        return label_map
    if local_range is None or thin_stroke is None:
        local_range, thin_stroke = compute_fullres_structure_maps(rgb, visible_mask)

    refined = label_map.copy()
    valid_lbl = visible_mask & (refined >= 0)
    if not np.any(valid_lbl):
        return refined

    # Check 3x3 same-label support using low-memory O(H*W) loop
    same_support = np.zeros((h, w), dtype=np.float32)
    best_nbr = np.full((h, w), -1, dtype=np.int32)
    best_votes = np.zeros((h, w), dtype=np.float32)
    buf = np.zeros((h, w), dtype=np.float32)

    ambig_base = visible_mask & (refined >= 0) & (thin_stroke < np.float32(12.0))
    confident = valid_lbl & ~low_margin_mask

    for k_i in range(k_cnt):
        m_k = (refined == k_i) & valid_lbl
        if not np.any(m_k):
            continue
        buf.fill(0.0)
        buf[m_k] = 1.0
        cnt_3x3 = np.asarray(
            cv2.boxFilter(buf, -1, (3, 3), normalize=False, borderType=cv2.BORDER_CONSTANT),
            dtype=np.float32,
        )
        same_support = np.where(
            m_k,
            np.maximum(cnt_3x3 - np.float32(1.0), np.float32(0.0)),
            same_support,
        )

        # Neighbor vote weight from confident pixels
        m_conf = (refined == k_i) & confident
        if np.any(m_conf):
            buf.fill(0.0)
            buf[m_conf] = 1.0
            v3 = np.asarray(
                cv2.GaussianBlur(buf, (3, 3), 0.7),
                dtype=np.float32,
            )
            better = v3 > best_votes
            if np.any(better):
                best_votes = np.where(better, v3, best_votes)
                best_nbr = np.where(better, np.int32(k_i), best_nbr)

    # Candidate pixels: ambiguous margin or low 3x3 support (<=2 neighbors) in low-gradient zones
    isolated_weak = (same_support <= np.float32(2.0)) & (local_range < np.float32(55.0))
    cand = (
        ambig_base
        & (low_margin_mask | isolated_weak)
        & (best_nbr >= 0)
        & (best_nbr != refined)
        & (best_votes > np.float32(0.32))
    )

    if region_labels is not None and np.any(cand):
        # Protect pixels adjacent to distinct region border unless same-region consensus agrees
        ry, rx = region_labels.shape[:2]
        if ry == h and rx == w:
            center_reg = region_labels
            reg_votes = np.zeros((h, w), dtype=np.float32)
            for k_i in range(k_cnt):
                hit = cand & (best_nbr == k_i)
                if not np.any(hit):
                    continue
                same_reg_k = (refined == k_i) & valid_lbl
                same_k_reg = same_reg_k & (center_reg >= 0)
                buf.fill(0.0)
                buf[same_reg_k] = 1.0
                # Require matching neighbor in 3x3 that shares center region_label
                # Fast check: check immediate 4-neighbors sharing region ID and neighbor plate
                match_4 = (
                    (
                        np.roll(same_k_reg, 1, axis=0)
                        & (np.roll(center_reg, 1, axis=0) == center_reg)
                    )
                    | (
                        np.roll(same_k_reg, -1, axis=0)
                        & (np.roll(center_reg, -1, axis=0) == center_reg)
                    )
                    | (
                        np.roll(same_k_reg, 1, axis=1)
                        & (np.roll(center_reg, 1, axis=1) == center_reg)
                    )
                    | (
                        np.roll(same_k_reg, -1, axis=1)
                        & (np.roll(center_reg, -1, axis=1) == center_reg)
                    )
                )
                reg_votes = np.where(hit & match_4, np.float32(1.0), reg_votes)
            cand = cand & (reg_votes > np.float32(0.0))

    if np.any(cand) and sw_lab is not None:
        ys, xs = np.nonzero(cand)
        px_lab = srgb_to_lab(rgb[ys, xs])
        de_nbr = _ciede2000_pairs(px_lab, sw_lab[best_nbr[ys, xs]])
        de_own = _ciede2000_pairs(px_lab, sw_lab[refined[ys, xs]])
        ok = (de_nbr - de_own) < 12.0
        if tolerance_delta_e is not None:
            ok &= de_nbr <= (float(tolerance_delta_e) + 1e-9)
        wy, wx = ys[ok], xs[ok]
        refined[wy, wx] = best_nbr[wy, wx]
    elif np.any(cand):
        refined[cand] = best_nbr[cand]

    return refined


def _despeckle_binary_label_map(
    label_map: NDArray[np.int32],
    *,
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    sw_rgb: NDArray[np.uint8],
    sw_lab: NDArray[np.float64],
    min_speckle_px: int,
    tolerance_delta_e: float | None = None,
    region_labels: NDArray[np.int32] | None = None,
) -> NDArray[np.int32]:
    """
    Contrast-guarded connected-component speckle consolidation on binary plate label maps.

    Reassigns isolated fragments (`area <= min_speckle_px`) to their color-aware 8-connected
    dominant kept neighbor plate without creating `-1` holes or erasing sharp micro-details.
    """
    k_cnt = int(sw_rgb.shape[0])
    if min_speckle_px <= 0 or k_cnt <= 1:
        return label_map

    valid_fg = visible_mask & (label_map >= 0)
    if not np.any(valid_fg):
        return label_map

    cleaned = label_map.copy()
    for _pass in range(2):
        orphan_mask = np.zeros_like(visible_mask, dtype=np.bool_)
        for lbl in range(k_cnt):
            region = valid_fg & (cleaned == lbl)
            if not np.any(region):
                continue
            n_cc, cc_map, stats, _ = cv2.connectedComponentsWithStats(
                region.astype(np.uint8), connectivity=8
            )
            if n_cc <= 1:
                continue
            small_ids = stats[:, cv2.CC_STAT_AREA] <= min_speckle_px
            small_ids[0] = False
            if np.any(small_ids):
                orphan_mask |= small_ids[cc_map]

        if not np.any(orphan_mask):
            break

        kept_mask = valid_fg & ~orphan_mask
        if not np.any(kept_mask):
            break

        n_comp, cc_map, stats, _ = cv2.connectedComponentsWithStats(
            orphan_mask.astype(np.uint8), connectivity=8
        )
        if n_comp <= 1:
            break

        ys_c, xs_c = np.nonzero(orphan_mask)
        cand_lab = srgb_to_lab(rgb[ys_c, xs_c])
        own_lbls = cleaned[ys_c, xs_c]
        nbr_vals = _pick_color_aware_kept_neighbors(
            ys_c,
            xs_c,
            dom_labels=cleaned,
            kept_mask=kept_mask,
            exclude_label=own_lbls,
            src_lab=cand_lab,
            sw_lab=sw_lab,
            region_labels=region_labels,
        )
        valid_nbr = (nbr_vals >= 0) & (nbr_vals != own_lbls)
        if not np.any(valid_nbr):
            break

        de_own = _ciede2000_pairs(cand_lab, sw_lab[own_lbls])
        safe_nbr = np.where(valid_nbr, nbr_vals, own_lbls)
        de_nbr = _ciede2000_pairs(cand_lab, sw_lab[safe_nbr])

        delta_cost = np.where(valid_nbr, de_nbr - de_own, np.float64(999.0))
        comp_ids = np.asarray(cc_map[ys_c, xs_c], dtype=np.intp)
        areas = stats[:, cv2.CC_STAT_AREA]
        sum_cost = np.bincount(comp_ids, weights=delta_cost, minlength=n_comp)
        cnt_cost = np.maximum(np.bincount(comp_ids, minlength=n_comp), 1)
        mean_cost = sum_cost / cnt_cost

        protect_comp = np.zeros(n_comp, dtype=np.bool_)
        for cid in range(1, n_comp):
            area_c = int(areas[cid])
            mc = float(mean_cost[cid])
            if (area_c >= 3 and mc >= 14.0) or mc >= 22.0:
                protect_comp[cid] = True

        ok = valid_nbr & (~protect_comp[comp_ids])
        if tolerance_delta_e is not None:
            ok &= de_nbr <= (float(tolerance_delta_e) + 1e-9)

        if not np.any(ok):
            break
        wy, wx = ys_c[ok], xs_c[ok]
        cleaned[wy, wx] = nbr_vals[ok]
    return cleaned


def _rebuild_at_working_resolution(
    label_map: NDArray[np.int32],
    visible_mask: NDArray[np.bool_],
    guide_rgb: NDArray[np.uint8],
    ink_rgbs: list[tuple[int, int, int]],
    eval_src_rgb: NDArray[np.uint8] | None,
    out_w: int,
    out_h: int,
) -> tuple[NDArray[np.int32], NDArray[np.bool_], NDArray[np.uint8] | None]:
    """
    Rebuild a source-resolution screen map at `out_w` x `out_h` from the artwork's
    anti-aliasing. Transparency follows the source mask (nearest), so no screen leaks into
    transparent areas and every visible working pixel keeps a screen.
    """
    up = upscale_label_map(label_map, out_w, out_h, guide_rgb=guide_rgb, ink_rgbs=ink_rgbs)
    labels_hi = up.astype(np.int32)
    del up
    if bool(visible_mask.all()):
        vis_hi = np.ones((out_h, out_w), dtype=np.bool_)
    else:
        vis_hi = (
            cv2.resize(
                visible_mask.astype(np.uint8), (out_w, out_h), interpolation=cv2.INTER_NEAREST
            )
            > 0
        )
        labels_hi[~vis_hi] = -1
        gap = vis_hi & (labels_hi < 0)
        if np.any(gap):
            near = cv2.resize(
                label_map.astype(np.int32), (out_w, out_h), interpolation=cv2.INTER_NEAREST
            )
            labels_hi[gap] = near[gap]
    src_hi: NDArray[np.uint8] | None = None
    if eval_src_rgb is not None and out_w * out_h <= 16_000_000:
        src_hi = np.asarray(
            cv2.resize(eval_src_rgb, (out_w, out_h), interpolation=cv2.INTER_LINEAR),
            dtype=np.uint8,
        )
    return labels_hi, vis_hi, src_hi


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
    mask_representation: MaskRepresentationMode = "binary",
    edge_refine: bool = True,
    min_speckle_px: int | None = None,
    region_provider: RegionGuidanceProvider | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheckCallback | None = None,
    denoise: Literal["auto", "off", "light", "medium", "strong"] = "auto",
    jpeg_repair: Literal["auto", "on", "off"] = "auto",
    smoothing: float = 1.0,
    detail_recovery: bool = True,
    processing_scale: int | Literal["auto"] = 1,
    max_working_megapixels: float = DEFAULT_MAX_WORKING_MEGAPIXELS,
    source_dpi: float | None = None,
    target_dpi: float = 300.0,
) -> SeparationEngineResult:
    """
    Generate aligned binary or soft-alpha plate mask PNGs and a reconstructed RGBA composite PNG
    from immutable source artwork and validated palette entries (`SRS FR-SEP-001..011`).

    With the rotary spot core, `processing_scale` (1-4 or "auto") rebuilds the screens at a
    multiple of the artwork's pixel grid after separating at its native resolution, placing
    every edge from the artwork's anti-aliasing (`engines.separation.resolution`).

    No trapping, white underbase, halftone screening, or RIP transformations are applied.
    """
    ordered_entries = validate_separation_inputs(
        entries=entries,
        matching_rule=matching_rule,
        tolerance_delta_e=tolerance_delta_e,
        alpha_threshold=alpha_threshold,
        min_speckle_px=min_speckle_px,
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
    eval_src_rgb: NDArray[np.uint8] | None = (
        sanitize_transparent_rgb(rgb, visible_mask) if total_pixels <= 8_000_000 else None
    )
    del alpha

    k_cnt = len(ordered_entries)
    chroma_sub = False
    source_w, source_h = w, h
    use_spot_core = (
        matching_rule == "nearest_cielab"
        and mask_representation == "binary"
        and edge_refine
        and k_cnt > 1
    )
    if use_spot_core:
        # Rotary-screen spot core: halo-free, speckle-free, hairline-preserving assignment of
        # every visible pixel to exactly one screen (see engines/separation/spot_separation).
        effective_min_speckle_px = (
            int(min_speckle_px) if min_speckle_px is not None else DEFAULT_SPOT_MIN_FEATURE_PX
        )
        _emit_progress(progress_callback, 32, "assigning_pixels_to_screens")
        spot_params = SpotSeparationParams(
            denoise=denoise if denoise in ("auto", "off", "light", "medium", "strong") else "auto",
            min_feature_px=effective_min_speckle_px,
            hard_min_feature_px=min(2, effective_min_speckle_px),
            smoothing=float(min(3.0, max(0.0, smoothing))),
            thin_recovery=bool(detail_recovery),
        )
        inks = [(e.rgb_r, e.rgb_g, e.rgb_b) for e in ordered_entries]
        chroma_sub = (
            True
            if jpeg_repair == "on"
            else False
            if jpeg_repair == "off"
            else detect_chroma_subsampling(file_path)
        )
        spot = separate_spot_colours(
            match_rgb,
            visible_mask,
            inks,
            spot_params,
            chroma_subsampled=chroma_sub,
            progress=lambda f: _emit_progress(
                progress_callback, 32 + int(f * 3), "assigning_pixels_to_screens"
            ),
        )
        label_map = spot.labels.astype(np.int32)
        input_report: dict[str, object] | None = {
            "noise_sigma": float(spot.noise_sigma),
            "denoise_applied": str(spot.denoise_applied),
            "jpeg_repair_applied": bool(chroma_sub),
            "detail_recovery": bool(detail_recovery),
            "smoothing": float(spot_params.smoothing),
            "processing_scale": 1,
            "source_width": int(w),
            "source_height": int(h),
        }
        del spot
        if tolerance_delta_e is not None:
            ink_lab = srgb_to_lab(np.array(inks, dtype=np.uint8))
            vis_y, vis_x = np.nonzero(label_map >= 0)
            px_lab = srgb_to_lab(match_rgb[vis_y, vis_x])
            d_ass = np.sqrt(((px_lab - ink_lab[label_map[vis_y, vis_x]]) ** 2).sum(axis=1))
            far = d_ass > float(tolerance_delta_e)
            label_map[vis_y[far], vis_x[far]] = -1
        use_soft_alpha = False
        sorted_idx: NDArray[np.int32] | None = None
        slot_alpha: NDArray[np.uint8] | None = None
        region_labels: NDArray[np.int32] | None = None
        local_range: NDArray[np.float32] | None = None
        thin_stroke: NDArray[np.float32] | None = None
    else:
        input_report = None
        effective_min_speckle_px = (
            0
            if matching_rule == "exact_rgb"
            else (
                int(min_speckle_px)
                if min_speckle_px is not None
                else (DEFAULT_NEAREST_MIN_SPECKLE_PX if edge_refine else 0)
            )
        )
        region_labels = None
        if region_provider is not None and matching_rule == "nearest_cielab":
            region_labels = region_provider.segment_regions(match_rgb, visible_mask)

        vis_rgb = match_rgb[visible_mask]
        packed = vis_rgb[:, 0].astype(np.uint32)
        packed <<= 8
        packed |= vis_rgb[:, 1]
        packed <<= 8
        packed |= vis_rgb[:, 2]
        del vis_rgb
        uniq_packed, inverse = np.unique(packed, return_inverse=True)
        del packed

        use_soft_alpha = (
            mask_representation == "grayscale"
            and matching_rule == "nearest_cielab"
            and len(ordered_entries) > 1
        )
        need_struct = (
            matching_rule == "nearest_cielab" and k_cnt > 1 and edge_refine and h >= 12 and w >= 12
        )
        local_range = None
        thin_stroke = None
        if need_struct:
            local_range, thin_stroke = compute_fullres_structure_maps(match_rgb, visible_mask)

        sorted_idx = None
        slot_alpha = None

        if use_soft_alpha:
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
            u_idx3, u_w3, u_primary, _u_d0 = _solve_soft_alpha_weights_unique_colours(
                uniq_rgb,
                uniq_lab,
                sw_rgb,
                sw_lab,
                tolerance_delta_e=tolerance_delta_e,
            )
            del uniq_rgb, uniq_lab, uniq_packed

            idx_dtype = np.int16 if k_cnt <= 32767 else np.int32
            top_idx = np.full((h, w, 3), -1, dtype=idx_dtype)
            top_w = np.zeros((h, w, 3), dtype=np.float32)
            primary_map = np.full((h, w), -1, dtype=idx_dtype)

            top_idx[visible_mask] = u_idx3[inverse].astype(idx_dtype, copy=False)
            top_w[visible_mask] = u_w3[inverse]
            primary_map[visible_mask] = u_primary[inverse].astype(idx_dtype, copy=False)
            del u_idx3, u_w3, u_primary, inverse

            in_tol_mask = visible_mask & (primary_map >= 0)
            noise_floor_w = float(DEFAULT_SOFT_ALPHA_NOISE_FLOOR + 0.5) / 255.0

            if edge_refine and h >= 12 and w >= 12:
                assert thin_stroke is not None
                _emit_progress(progress_callback, 32, "refining_soft_alpha_edges")
                top_idx, top_w = _refine_soft_alpha_spatial_guided(
                    top_idx,
                    top_w,
                    primary_map=primary_map,
                    guide_rgb=match_rgb,
                    in_tol_mask=in_tol_mask,
                    thin_stroke=thin_stroke,
                    k_cnt=k_cnt,
                    noise_floor_w=noise_floor_w,
                    region_labels=region_labels if effective_min_speckle_px > 0 else None,
                    sw_lab=sw_lab,
                    tolerance_delta_e=tolerance_delta_e,
                )

            if effective_min_speckle_px > 0 and h >= 6 and w >= 6:
                _emit_progress(progress_callback, 34, "cleaning_speckles")
                top_idx, top_w = _despeckle_soft_alpha_top3(
                    top_idx,
                    top_w,
                    match_rgb=match_rgb,
                    in_tol_mask=in_tol_mask,
                    sw_rgb=sw_rgb,
                    sw_lab=sw_lab,
                    min_speckle_px=effective_min_speckle_px,
                    tolerance_delta_e=tolerance_delta_e,
                    noise_floor_w=noise_floor_w,
                    region_labels=region_labels,
                )

            sorted_idx, slot_alpha = _encode_top3_weights_to_alphas(top_idx, top_w, in_tol_mask)
            dom_slot = np.argmax(top_w, axis=2)
            dom_plate = np.take_along_axis(top_idx, dom_slot[:, :, None], axis=2)[:, :, 0]
            label_map = np.where(in_tol_mask, dom_plate, np.int32(-1)).astype(np.int32)
            del top_idx, top_w, primary_map, in_tol_mask, sw_rgb, sw_lab, dom_slot, dom_plate
        else:
            uniq_assign = _match_unique_colours(
                uniq_packed,
                ordered_entries,
                matching_rule=matching_rule,
                tolerance_delta_e=tolerance_delta_e,
            )

            low_margin_u: NDArray[np.bool_] | None = None
            sw_rgb_b: NDArray[np.uint8] | None = None
            sw_lab_b: NDArray[np.float64] | None = None
            will_refine_binary = (
                edge_refine
                and matching_rule == "nearest_cielab"
                and k_cnt > 1
                and h >= 12
                and w >= 12
            )
            will_despeckle_binary = (
                effective_min_speckle_px > 0
                and matching_rule == "nearest_cielab"
                and k_cnt > 1
                and h >= 6
                and w >= 6
            )
            if will_refine_binary or will_despeckle_binary:
                sw_rgb_b = np.array(
                    [[e.rgb_r, e.rgb_g, e.rgb_b] for e in ordered_entries],
                    dtype=np.uint8,
                )
                sw_lab_b = srgb_to_lab(sw_rgb_b)

            if will_refine_binary:
                assert sw_lab_b is not None
                u_rgb_m = np.stack(
                    [
                        ((uniq_packed >> 16) & 0xFF).astype(np.uint8),
                        ((uniq_packed >> 8) & 0xFF).astype(np.uint8),
                        (uniq_packed & 0xFF).astype(np.uint8),
                    ],
                    axis=1,
                )
                _, top2_de = fast_ciede2000_top_k(srgb_to_lab(u_rgb_m), sw_lab_b, top_k=2)
                low_margin_u = (top2_de[:, 1] - top2_de[:, 0]) < 1.25
                del u_rgb_m

            del uniq_packed
            need_int32 = will_refine_binary or will_despeckle_binary
            label_dtype = (
                np.int32
                if need_int32
                else (np.int8 if k_cnt <= 127 else (np.int16 if k_cnt <= 32767 else np.int32))
            )
            label_map = np.full((h, w), -1, dtype=label_dtype)
            label_map[visible_mask] = uniq_assign[inverse].astype(label_dtype, copy=False)

            low_margin_grid: NDArray[np.bool_] | None = None
            if will_refine_binary and low_margin_u is not None:
                low_margin_grid = np.zeros((h, w), dtype=np.bool_)
                low_margin_grid[visible_mask] = low_margin_u[inverse]
                del low_margin_u
            del inverse, uniq_assign

            if will_refine_binary:
                assert sw_lab_b is not None and low_margin_grid is not None
                label_map = _refine_binary_ambiguous_speckles(
                    label_map,
                    rgb=match_rgb,
                    visible_mask=visible_mask,
                    low_margin_mask=low_margin_grid,
                    k_cnt=k_cnt,
                    sw_lab=sw_lab_b,
                    region_labels=region_labels,
                    tolerance_delta_e=tolerance_delta_e,
                    thin_stroke=thin_stroke,
                    local_range=local_range,
                )
                del low_margin_grid

            if will_despeckle_binary:
                assert sw_rgb_b is not None and sw_lab_b is not None
                _emit_progress(progress_callback, 34, "cleaning_speckles")
                label_map = _despeckle_binary_label_map(
                    label_map,
                    rgb=match_rgb,
                    visible_mask=visible_mask,
                    sw_rgb=sw_rgb_b,
                    sw_lab=sw_lab_b,
                    min_speckle_px=effective_min_speckle_px,
                    tolerance_delta_e=tolerance_delta_e,
                    region_labels=region_labels,
                )
            del sw_rgb_b, sw_lab_b

    scale = (
        choose_processing_scale(
            w,
            h,
            processing_scale,
            max_working_megapixels=max_working_megapixels,
            source_dpi=source_dpi,
            target_dpi=target_dpi,
        )
        if use_spot_core
        else 1
    )
    if scale > 1:
        _check_cancelled(cancel_check)
        _emit_progress(progress_callback, 34, "rebuilding_screens_at_print_resolution")
        out_w, out_h = w * scale, h * scale
        guide = restore_subsampled_chroma(match_rgb) if chroma_sub else match_rgb
        label_map, visible_mask, eval_src_rgb = _rebuild_at_working_resolution(
            label_map,
            visible_mask,
            guide,
            [(e.rgb_r, e.rgb_g, e.rgb_b) for e in ordered_entries],
            eval_src_rgb,
            out_w,
            out_h,
        )
        del guide
        w, h = out_w, out_h
        total_pixels = w * h
        analyzed_pixels = int(np.count_nonzero(visible_mask))
        transparent_pixels = total_pixels - analyzed_pixels
        if input_report is not None:
            input_report["processing_scale"] = int(scale)
    del match_rgb, rgb, region_labels, local_range, thin_stroke
    unassigned_pixels = int(np.count_nonzero(visible_mask & (label_map < 0)))

    generated_at_iso = datetime.now(UTC).isoformat()
    plates: list[GeneratedPlateArtifact] = []
    comp_layers: list[CompositeMaskLayer] = []
    plate_masks_for_val: list[NDArray[np.uint8]] | None = (
        [] if (use_soft_alpha or eval_src_rgb is not None) else None
    )
    total_plates = k_cnt

    for idx, entry in enumerate(ordered_entries):
        _check_cancelled(cancel_check)
        if use_soft_alpha and sorted_idx is not None and slot_alpha is not None:
            mask_u8 = np.zeros((h, w), dtype=np.uint8)
            for m in range(3):
                sel = sorted_idx[:, :, m] == idx
                if np.any(sel):
                    mask_u8[sel] = slot_alpha[:, :, m][sel]
            pixel_count = int(np.count_nonzero(mask_u8 > 0))
        else:
            plate_bool = label_map == idx
            pixel_count = int(np.count_nonzero(plate_bool))
            mask_u8 = np.zeros((h, w), dtype=np.uint8)
            if pixel_count > 0:
                mask_u8[plate_bool] = 255
            del plate_bool

        coverage_pct = (
            min(100.0, max(0.0, round((pixel_count / analyzed_pixels) * 100.0, 2)))
            if analyzed_pixels > 0
            else 0.0
        )
        v_mask = pyvips.Image.new_from_memory(mask_u8.data, w, h, 1, "uchar")
        mask_png_bytes = bytes(v_mask.write_to_buffer(".png", compression=6))
        del v_mask
        if plate_masks_for_val is not None:
            plate_masks_for_val.append(mask_u8)
        else:
            del mask_u8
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
        _emit_progress(progress_callback, pct, f"encoding_plate_{idx + 1}_of_{total_plates}")

    if sorted_idx is not None:
        del sorted_idx, slot_alpha

    _check_cancelled(cancel_check)
    _emit_progress(progress_callback, 85, "reconstructing_composite_preview")
    comp_rgba_arr, composite_png_bytes, composite_sha = _reconstruct_composite_array_and_png(
        canvas_width=w,
        canvas_height=h,
        layers=comp_layers,
    )
    del comp_layers
    resolved_mask_repr: MaskRepresentationMode = "grayscale" if use_soft_alpha else "binary"
    validation = validate_composite_and_plates(
        comp_rgba=comp_rgba_arr,
        visible_mask=visible_mask,
        label_map=label_map,
        plate_rgbs=[(e.rgb_r, e.rgb_g, e.rgb_b) for e in ordered_entries],
        plate_selected=[True for _ in ordered_entries],
        allow_unassigned=(matching_rule == "exact_rgb" or tolerance_delta_e is not None),
        source_rgb=eval_src_rgb,
        plate_masks_u8=plate_masks_for_val,
        mask_representation=resolved_mask_repr,
    )
    del comp_rgba_arr, label_map, visible_mask, eval_src_rgb, plate_masks_for_val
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
        mask_representation=resolved_mask_repr,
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
        min_speckle_px=effective_min_speckle_px,
        validation=validation,
        input_report=input_report,
        processing_scale=int(scale),
        source_width=int(source_w),
        source_height=int(source_h),
    )
