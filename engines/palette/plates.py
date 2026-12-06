"""Deterministic visual plate separations, film positives, SVG vectors, ZIP export & pixel loupe."""

import io
import json
import math
import re
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray
from skimage.morphology import remove_small_objects

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import colour

from engines.palette.analyzer import (
    DEFAULT_ALPHA_THRESHOLD,
    PaletteEngineError,
    compute_active_foreground_mask,
    load_normalized_srgb_from_file,
    rgb_to_hex,
)
from engines.palette.naming import identify_colour
from engines.palette.quantizer import (
    assign_pixels_ciede2000,
    ciede2000_distance_matrix,
    sanitize_transparent_rgb,
    srgb_to_lab,
)
from engines.palette.validator import (
    CompositeValidationReport,
    validate_composite_and_plates,
    validation_report_to_dict,
)

PlateViewMode = Literal[
    "overlay",
    "film_positive",
    "cutout_color",
    "underbase_film",
    "error_heatmap",
]

_OPAQUE_ANCHOR_ALPHA = 250


@dataclass(frozen=True)
class SwatchMatchRef:
    """Reference palette swatch passed into plate preview rendering or pixel inspection."""

    id: str
    entry_key: str
    display_name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    is_selected: bool = True


@dataclass(frozen=True)
class PixelSampleResult:
    """Full-resolution ICC-normalized pixel colour reading, loupe patch, and palette match."""

    pixel_x: int
    pixel_y: int
    image_width: int
    image_height: int
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    cmyk: tuple[int, int, int, int]
    alpha: int
    suggested_name: str
    hue_family: str
    lab_l: float
    lab_a: float
    lab_b: float
    lch_c: float
    lch_h: float
    reference_code: str
    reference_name: str
    reference_delta_e: float
    loupe_grid: list[list[str]]
    nearest_swatch_id: str | None
    nearest_swatch_key: str | None
    nearest_swatch_name: str | None
    nearest_swatch_hex: str | None
    nearest_delta_e: float | None


@dataclass(frozen=True)
class PlateMetricItem:
    """Per-colour separation mask statistics for a palette entry."""

    plate_index: int
    swatch_id: str
    entry_key: str
    display_name: str
    hex_value: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    cmyk: tuple[int, int, int, int]
    hue_family: str
    reference_code: str
    reference_name: str
    reference_delta_e: float
    is_selected: bool
    pixel_count: int
    coverage_percent: float
    island_count: int
    speckle_count: int
    bounding_box: tuple[int, int, int, int] | None


@dataclass(frozen=True)
class PalettePlateInventory:
    """Complete aligned separation summary across all plates and composite validation metrics."""

    image_width: int
    image_height: int
    preview_width: int
    preview_height: int
    analyzed_pixels: int
    underbase_pixel_count: int
    underbase_coverage_percent: float
    plates: list[PlateMetricItem]
    mean_delta_e: float = 0.0
    p95_delta_e: float = 0.0
    coverage_within_tolerance_percent: float = 100.0
    worst_hotspot_x_norm: float | None = None
    worst_hotspot_y_norm: float | None = None
    worst_hotspot_hex: str | None = None
    worst_hotspot_delta_e: float | None = None
    validation: CompositeValidationReport | None = None


def _open_oriented_pyvips(
    file_path: Path,
    *,
    max_image_pixels: int | None,
) -> pyvips.Image:
    header = pyvips.Image.new_from_file(str(file_path))
    if header.width <= 0 or header.height <= 0:
        raise PaletteEngineError(
            "EMPTY_IMAGE", "Artwork dimensions must be greater than zero."
        )
    if (
        max_image_pixels is not None
        and (header.width * header.height) > max_image_pixels
    ):
        raise PaletteEngineError(
            code="IMAGE_TOO_LARGE_PIXELS",
            message="Artwork exceeds configured pixel safety limit for pixel inspection.",
        )
    return header.autorot()


def sample_pixel_from_file(
    file_path: Path,
    *,
    x_norm: float,
    y_norm: float,
    swatches: list[SwatchMatchRef] | None = None,
    max_image_pixels: int | None = None,
) -> PixelSampleResult:
    """Sample one exact ICC-normalized pixel plus a 5x5 magnifier loupe patch."""
    if not (0.0 <= x_norm <= 1.0 and 0.0 <= y_norm <= 1.0):
        raise PaletteEngineError(
            code="INVALID_COORDINATES",
            message="Normalized pixel coordinates x_norm and y_norm must lie in [0.0, 1.0].",
        )

    try:
        oriented = _open_oriented_pyvips(file_path, max_image_pixels=max_image_pixels)
        width = int(oriented.width)
        height = int(oriented.height)
        px = min(width - 1, max(0, round(x_norm * max(width - 1, 0))))
        py = min(height - 1, max(0, round(y_norm * max(height - 1, 0))))

        x0 = max(0, px - 2)
        y0 = max(0, py - 2)
        x1 = min(width, px + 3)
        y1 = min(height, py + 3)
        cw = max(1, x1 - x0)
        ch = max(1, y1 - y0)

        fields = set(oriented.get_fields())
        work = oriented.crop(x0, y0, cw, ch)
        is_cmyk = str(work.interpretation) == "cmyk"
        has_alpha_band = bool(work.hasalpha()) and not is_cmyk and work.bands in (2, 4)

        alpha_patch: NDArray[np.uint8] | None = None
        if has_alpha_band:
            a_band = work.extract_band(work.bands - 1)
            alpha_patch = np.asarray(
                a_band.cast("uchar").numpy(), dtype=np.uint8
            ).reshape(ch, cw)
            color_work = work.extract_band(0, n=work.bands - 1)
        else:
            color_work = work

        if "icc-profile-data" in fields:
            try:
                icc_blob = oriented.get("icc-profile-data")
                color_work = color_work.set_type(
                    pyvips.GValue.blob_type, "icc-profile-data", icc_blob
                )
                color_work = color_work.icc_transform("srgb", embedded=True)
            except pyvips.Error:
                if str(color_work.interpretation) not in ("srgb", "b-w"):
                    color_work = color_work.colourspace("srgb")
        elif str(color_work.interpretation) not in ("srgb", "b-w"):
            color_work = color_work.colourspace("srgb")

        if str(color_work.format) == "ushort":
            color_work = (color_work / 257.0).cast("uchar")
        elif str(color_work.format) != "uchar":
            color_work = color_work.cast("uchar")

        patch_arr = np.asarray(color_work.numpy(), dtype=np.uint8)
        if patch_arr.ndim == 2:
            patch_rgb = np.repeat(patch_arr[:, :, None], 3, axis=2)
        elif patch_arr.shape[2] == 1:
            patch_rgb = np.repeat(patch_arr, 3, axis=2)
        else:
            patch_rgb = patch_arr[:, :, :3]

        rel_y = py - y0
        rel_x = px - x0
        r = int(patch_rgb[rel_y, rel_x, 0])
        g = int(patch_rgb[rel_y, rel_x, 1])
        b = int(patch_rgb[rel_y, rel_x, 2])
        alpha = int(alpha_patch[rel_y, rel_x]) if alpha_patch is not None else 255

        loupe_grid: list[list[str]] = []
        for dy in range(-2, 3):
            row_hexes: list[str] = []
            cy = min(ch - 1, max(0, rel_y + dy))
            for dx in range(-2, 3):
                cx = min(cw - 1, max(0, rel_x + dx))
                pr, pg, pb = (
                    int(patch_rgb[cy, cx, 0]),
                    int(patch_rgb[cy, cx, 1]),
                    int(patch_rgb[cy, cx, 2]),
                )
                row_hexes.append(f"#{pr:02X}{pg:02X}{pb:02X}")
            loupe_grid.append(row_hexes)
    except PaletteEngineError:
        raise
    except pyvips.Error as exc:
        raise PaletteEngineError(
            code="CORRUPT_OR_UNSUPPORTED_IMAGE",
            message="Artwork image could not be decoded for pixel inspection.",
        ) from exc

    ident = identify_colour((r, g, b))

    nearest_id: str | None = None
    nearest_key: str | None = None
    nearest_name: str | None = None
    nearest_hex: str | None = None
    nearest_de: float | None = None

    if swatches:
        sw_rgb = np.array(
            [[s.rgb_r, s.rgb_g, s.rgb_b] for s in swatches], dtype=np.uint8
        )
        sw_lab = srgb_to_lab(sw_rgb)
        px_lab = srgb_to_lab(np.array([[r, g, b]], dtype=np.uint8))
        des = ciede2000_distance_matrix(px_lab, sw_lab)[0]
        best_idx = int(np.argmin(des))
        best = swatches[best_idx]
        nearest_id = best.id
        nearest_key = best.entry_key
        nearest_name = best.display_name
        nearest_hex = best.hex_value
        nearest_de = round(float(des[best_idx]), 2)

    return PixelSampleResult(
        pixel_x=px,
        pixel_y=py,
        image_width=width,
        image_height=height,
        hex_value=ident.hex_value,
        rgb_r=r,
        rgb_g=g,
        rgb_b=b,
        cmyk=ident.cmyk,
        alpha=alpha,
        suggested_name=ident.suggested_name,
        hue_family=ident.hue_family,
        lab_l=ident.lab_l,
        lab_a=ident.lab_a,
        lab_b=ident.lab_b,
        lch_c=ident.chroma,
        lch_h=ident.lch_h,
        reference_code=ident.reference_code,
        reference_name=ident.reference_name,
        reference_delta_e=ident.reference_delta_e,
        loupe_grid=loupe_grid,
        nearest_swatch_id=nearest_id,
        nearest_swatch_key=nearest_key,
        nearest_swatch_name=nearest_name,
        nearest_swatch_hex=nearest_hex,
        nearest_delta_e=nearest_de,
    )


def _despeckle_labels(
    label_map: NDArray[np.int32],
    *,
    rgb: NDArray[np.uint8],
    swatches: list[SwatchMatchRef],
    min_speckle_px: int,
    valid_mask: NDArray[np.bool_],
) -> NDArray[np.int32]:
    """
    Consolidate isolated low-contrast dithering fragments strictly using categorical majority mode
    while preserving high-contrast fine details (thin text, strokes, outlines, highlights).

    Never uses `cv2.medianBlur` on categorical plate indices (which invents false middle colours)
    and never leaves valid foreground pixels orphaned as `-1` transparent holes.
    """
    num_labels = len(swatches)
    if min_speckle_px <= 0 or num_labels <= 1:
        return label_map

    cleaned = label_map.copy()
    orphan_mask = np.zeros_like(valid_mask, dtype=np.bool_)

    for lbl in range(num_labels):
        region = (label_map == lbl) & valid_mask
        if not np.any(region):
            continue
        kept = remove_small_objects(region, max_size=max(1, min_speckle_px - 1))
        orphan_mask |= region & ~kept

    if not np.any(orphan_mask):
        return cleaned

    kept_mask = valid_mask & ~orphan_mask
    if not np.any(kept_mask):
        return cleaned

    # Compute majority kept-neighbor plate index per pixel cleanly across all swatches
    h, w = label_map.shape
    vote_counts = np.zeros((num_labels, h, w), dtype=np.float32)
    for lbl in range(num_labels):
        kept_layer = ((label_map == lbl) & kept_mask).astype(np.float32)
        if np.any(kept_layer):
            vote_counts[lbl] = cv2.boxFilter(
                kept_layer, -1, (5, 5), normalize=False, borderType=cv2.BORDER_CONSTANT
            )

    best_nbr = np.argmax(vote_counts, axis=0).astype(np.int32)
    has_nbr = np.max(vote_counts, axis=0) > 0.0

    # For orphan pixels far from any 5x5 kept neighbor, fall back cleanly via nearest kept Voronoi
    if np.any(orphan_mask & ~has_nbr):
        src_miss = (~kept_mask).astype(np.uint8)
        _, dt_labels = cv2.distanceTransformWithLabels(
            src_miss, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        kept_flat_idx = np.flatnonzero(kept_mask.reshape(-1))
        flat_lmap = label_map.reshape(-1)
        idx_map = np.clip(dt_labels.reshape(-1).astype(np.int64) - 1, 0, len(kept_flat_idx) - 1)
        voronoi_nbr = flat_lmap[kept_flat_idx[idx_map]].reshape(h, w)
        best_nbr = np.where(has_nbr, best_nbr, voronoi_nbr)

    # Protect distinct high-contrast fine details (typography, hairlines, curves, highlights):
    # only consolidate connected fragments whose perceptual cost relative to neighbor is low.
    sw_rgb = np.array([[s.rgb_r, s.rgb_g, s.rgb_b] for s in swatches], dtype=np.uint8)
    sw_lab = srgb_to_lab(sw_rgb)
    candidate_replace = orphan_mask & (best_nbr >= 0) & (best_nbr != label_map)
    if not np.any(candidate_replace):
        return cleaned

    n_comp, cc_map, stats, _ = cv2.connectedComponentsWithStats(
        candidate_replace.astype(np.uint8), connectivity=8
    )
    cand_coords = candidate_replace
    cand_rgb = rgb[cand_coords]
    cand_own = label_map[cand_coords]
    cand_nbr = best_nbr[cand_coords]
    cand_lab = srgb_to_lab(cand_rgb)
    de_own_all = np.asarray(
        colour.delta_E(cand_lab, sw_lab[cand_own], method="CIE 2000"), dtype=np.float64
    )
    de_nbr_all = np.asarray(
        colour.delta_E(cand_lab, sw_lab[cand_nbr], method="CIE 2000"), dtype=np.float64
    )
    delta_cost_map = np.zeros((h, w), dtype=np.float64)
    delta_cost_map[cand_coords] = de_nbr_all - de_own_all

    # Vectorized per-component median cost via fast group check
    protect_comp = np.zeros(n_comp, dtype=np.bool_)
    if n_comp > 1:
        ys_c, xs_c = np.where(cand_coords)
        comp_ids = cc_map[ys_c, xs_c]
        costs = delta_cost_map[ys_c, xs_c]
        areas = stats[:, cv2.CC_STAT_AREA]
        # Accumulate mean cost; protect components representing sharp distinct features
        sum_cost = np.bincount(comp_ids, weights=costs, minlength=n_comp)
        cnt_cost = np.maximum(np.bincount(comp_ids, minlength=n_comp), 1)
        mean_cost = sum_cost / cnt_cost
        # High contrast sharp detail guard: typography/lines usually differ by >= 14.0 DE00
        # unless isolated 1-2px noise in smooth transitions.
        for cid in range(1, n_comp):
            area_c = int(areas[cid])
            mc = float(mean_cost[cid])
            if (area_c >= 3 and mc >= 14.0) or mc >= 22.0:
                protect_comp[cid] = True

    apply_mask = candidate_replace & ~protect_comp[cc_map]
    cleaned[apply_mask] = best_nbr[apply_mask]
    return cleaned


def _unmatte_soft_alpha_edges(
    rgb: NDArray[np.uint8],
    alpha: NDArray[np.uint8] | None,
    visible_mask: NDArray[np.bool_],
    *,
    ignore_transparent: bool,
) -> NDArray[np.uint8]:
    """
    Recover true foreground hue/brightness on dark- or matte-blended partially transparent edges
    (`alpha_threshold <= alpha < 250`) adjacent to opaque pixels so transparent PNG logos never
    pick up false black/dark fringe necklaces when mapped to discrete plates.
    """
    if alpha is None or not ignore_transparent:
        return rgb
    opaque_core = visible_mask & (alpha >= _OPAQUE_ANCHOR_ALPHA)
    fringe_px = visible_mask & (alpha < _OPAQUE_ANCHOR_ALPHA)
    if not np.any(fringe_px) or not np.any(opaque_core):
        return rgb

    dilated_core = cv2.dilate(opaque_core.astype(np.uint8), np.ones((5, 5), dtype=np.uint8)) > 0
    edge_fringe = fringe_px & dilated_core
    if not np.any(edge_fringe):
        return rgb

    nbr_rgb = sanitize_transparent_rgb(rgb, opaque_core)
    out = rgb.copy()
    ys, xs = np.where(edge_fringe)
    f_rgb = rgb[ys, xs].astype(np.float64)
    n_rgb = nbr_rgb[ys, xs].astype(np.float64)
    a_frac = np.maximum(alpha[ys, xs].astype(np.float64) / 255.0, 1e-3)[:, None]

    # Check if edge pixel looks darker than nearby opaque ink (dark matte blending)
    f_luma = 0.299 * f_rgb[:, 0] + 0.587 * f_rgb[:, 1] + 0.114 * f_rgb[:, 2]
    n_luma = 0.299 * n_rgb[:, 0] + 0.587 * n_rgb[:, 1] + 0.114 * n_rgb[:, 2]
    unpremul = np.clip(np.rint(f_rgb / a_frac), 0.0, 255.0)
    dist_raw = np.sum((f_rgb - n_rgb) ** 2, axis=1)
    dist_unpremul = np.sum((unpremul - n_rgb) ** 2, axis=1)

    dark_matted = (f_luma + 12.0 < n_luma) & (dist_unpremul < 0.65 * dist_raw)
    if np.any(dark_matted):
        # Use nearest clean opaque neighbor ink RGB when fringe clearly belongs to dark-matted core
        out[ys[dark_matted], xs[dark_matted]] = nbr_rgb[ys[dark_matted], xs[dark_matted]]

    return out


def _partition_artwork_labels(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    ignore_transparent: bool,
    alpha_threshold: int,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int,
    max_dim: int | None,
    max_image_pixels: int | None,
) -> tuple[
    int,
    int,
    NDArray[np.uint8],
    NDArray[np.uint8] | None,
    NDArray[np.bool_],
    NDArray[np.int32],
]:
    """Decode, orient, sanitize alpha, and partition pixels cleanly by CIEDE2000."""
    if not swatches:
        raise PaletteEngineError(
            "EMPTY_PALETTE", "Palette contains no swatches to separate."
        )

    orig_w, orig_h, rgb, alpha = load_normalized_srgb_from_file(
        file_path,
        max_dim=max_dim,
        max_image_pixels=max_image_pixels,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        error_context="colour separation",
    )

    h, w = rgb.shape[:2]
    visible_mask, _ = compute_active_foreground_mask(
        rgb,
        alpha,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
    )

    match_rgb = _unmatte_soft_alpha_edges(
        rgb,
        alpha,
        visible_mask,
        ignore_transparent=ignore_transparent,
    )

    sw_rgb = np.array([[s.rgb_r, s.rgb_g, s.rgb_b] for s in swatches], dtype=np.uint8)
    sw_lab = srgb_to_lab(sw_rgb)
    flat_vis_rgb = match_rgb[visible_mask]
    label_map = np.full((h, w), -1, dtype=np.int32)

    if flat_vis_rgb.shape[0] > 0:
        packed = (
            (flat_vis_rgb[:, 0].astype(np.uint32) << 16)
            | (flat_vis_rgb[:, 1].astype(np.uint32) << 8)
            | flat_vis_rgb[:, 2].astype(np.uint32)
        )
        uniq_packed, inverse = np.unique(packed, return_inverse=True)
        uniq_rgb = np.stack(
            [
                ((uniq_packed >> 16) & 0xFF).astype(np.uint8),
                ((uniq_packed >> 8) & 0xFF).astype(np.uint8),
                (uniq_packed & 0xFF).astype(np.uint8),
            ],
            axis=1,
        )
        uniq_lab = srgb_to_lab(uniq_rgb)
        uniq_assign, _ = assign_pixels_ciede2000(uniq_lab, sw_lab)
        label_map[visible_mask] = uniq_assign[inverse]

    if cleanup_min_pixels > 0 and flat_vis_rgb.shape[0] > 0:
        label_map = _despeckle_labels(
            label_map,
            rgb=match_rgb,
            swatches=swatches,
            min_speckle_px=cleanup_min_pixels,
            valid_mask=visible_mask,
        )

    return orig_w, orig_h, rgb, alpha, visible_mask, label_map


def reconstruct_reduced_composite_rgba(
    *,
    swatches: list[SwatchMatchRef],
    label_map: NDArray[np.int32],
    alpha: NDArray[np.uint8] | None,
    ignore_transparent: bool,
    alpha_threshold: int,
) -> NDArray[np.uint8]:
    """
    Reconstruct the Reduced Composite RGBA array strictly from discrete binary plate masks
    (`label_map == idx`) and active palette RGB swatches while preserving source edge alpha.
    """
    h, w = label_map.shape
    comp_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    for idx, sw in enumerate(swatches):
        if not sw.is_selected:
            continue
        plate_mask = label_map == idx
        if not np.any(plate_mask):
            continue
        comp_rgba[plate_mask, 0] = sw.rgb_r
        comp_rgba[plate_mask, 1] = sw.rgb_g
        comp_rgba[plate_mask, 2] = sw.rgb_b
        if alpha is not None and ignore_transparent:
            comp_rgba[plate_mask, 3] = np.maximum(
                alpha[plate_mask], np.uint8(max(1, alpha_threshold))
            )
        else:
            comp_rgba[plate_mask, 3] = 255
    return comp_rgba


def _compute_underbase_mask(
    swatches: list[SwatchMatchRef],
    label_map: NDArray[np.int32],
    *,
    choke_px: int = 1,
) -> NDArray[np.bool_]:
    """Build choked white underbase union mask for selected colored inks (dark garment printing)."""
    selected_indices = [i for i, sw in enumerate(swatches) if sw.is_selected]
    if not selected_indices:
        return np.zeros(label_map.shape, dtype=np.bool_)

    sw_rgb = np.array([[s.rgb_r, s.rgb_g, s.rgb_b] for s in swatches], dtype=np.uint8)
    sw_lab = srgb_to_lab(sw_rgb)
    is_black_ground = (sw_lab[:, 0] < 14.0) & (
        np.hypot(sw_lab[:, 1], sw_lab[:, 2]) < 8.0
    )
    mask = np.zeros(label_map.shape, dtype=np.bool_)
    included_any = False
    for idx in selected_indices:
        if is_black_ground[idx] and len(selected_indices) > 1:
            continue
        mask |= label_map == idx
        included_any = True
    if not included_any:
        for idx in selected_indices:
            mask |= label_map == idx

    if choke_px > 0 and np.any(mask):
        k = max(3, choke_px * 2 + 1)
        kernel = np.ones((k, k), dtype=np.uint8)
        mask = cv2.erode(mask.astype(np.uint8), kernel) > 0
    return mask


def _compute_pixel_error_stats(
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    swatches: list[SwatchMatchRef],
    label_map: NDArray[np.int32],
) -> tuple[
    NDArray[np.float32],
    float,
    float,
    float,
    float,
    tuple[float, float, str, float] | None,
]:
    """
    Compute exact per-pixel CIEDE2000 reconstruction residuals plus coherent worst-hotspot coords.
    """
    h, w = rgb.shape[:2]
    de_map = np.zeros((h, w), dtype=np.float32)
    vis_coords = visible_mask & (label_map >= 0)
    if not np.any(vis_coords) or not swatches:
        return de_map, 0.0, 0.0, 0.0, 100.0, None

    sw_rgb = np.array([[s.rgb_r, s.rgb_g, s.rgb_b] for s in swatches], dtype=np.uint8)
    sw_lab = srgb_to_lab(sw_rgb)
    vis_rgb = rgb[vis_coords]
    vis_lbl = label_map[vis_coords].astype(np.uint64)

    keys = (
        (vis_rgb[:, 0].astype(np.uint64) << 32)
        | (vis_rgb[:, 1].astype(np.uint64) << 24)
        | (vis_rgb[:, 2].astype(np.uint64) << 16)
        | vis_lbl
    )
    uniq_keys, inverse = np.unique(keys, return_inverse=True)
    u_rgb = np.stack(
        [
            ((uniq_keys >> 32) & 0xFF).astype(np.uint8),
            ((uniq_keys >> 24) & 0xFF).astype(np.uint8),
            ((uniq_keys >> 16) & 0xFF).astype(np.uint8),
        ],
        axis=1,
    )
    u_lbl = (uniq_keys & 0xFFFF).astype(np.int64)
    u_lab = srgb_to_lab(u_rgb)
    u_de = np.asarray(
        colour.delta_E(u_lab, sw_lab[u_lbl], method="CIE 2000"),
        dtype=np.float32,
    )
    vis_de = u_de[inverse]
    de_map[vis_coords] = vis_de

    mean_de = round(float(np.mean(vis_de)), 2)
    p95_de = round(float(np.percentile(vis_de, 95)), 2)
    max_de = round(float(np.max(vis_de)), 2)
    within_tol = round(
        (float(np.count_nonzero(vis_de <= 12.0)) / float(vis_de.size)) * 100.0,
        2,
    )

    hotspot: tuple[float, float, str, float] | None = None
    if h >= 8 and w >= 8:
        smoothed = cv2.blur(de_map, (5, 5))
        scored = np.where(vis_coords, smoothed, -1.0)
    else:
        scored = np.where(vis_coords, de_map, -1.0)
    hy_raw, hx_raw = np.unravel_index(int(np.argmax(scored)), scored.shape)
    hy, hx = int(hy_raw), int(hx_raw)
    if vis_coords[hy, hx]:
        y0, y1 = max(0, hy - 1), min(h, hy + 2)
        x0, x1 = max(0, hx - 1), min(w, hx + 2)
        patch = rgb[y0:y1, x0:x1].reshape(-1, 3)
        med = np.rint(np.median(patch, axis=0)).astype(np.int32)
        dists = np.sum((patch.astype(np.int32) - med[None, :]) ** 2, axis=1)
        clean_rgb = patch[int(np.argmin(dists))]
        hot_hex = rgb_to_hex(int(clean_rgb[0]), int(clean_rgb[1]), int(clean_rgb[2]))
        hot_de = round(float(de_map[hy, hx]), 2)
        hotspot = (
            round(float(hx) / max(1, w - 1), 4),
            round(float(hy) / max(1, h - 1), 4),
            hot_hex,
            hot_de,
        )

    return de_map, mean_de, p95_de, max_de, within_tol, hotspot


def _apply_halftone_screen(
    mask: NDArray[np.bool_],
    rgb: NDArray[np.uint8],
    target_rgb: tuple[int, int, int] | None,
    *,
    lpi: int = 45,
) -> NDArray[np.bool_]:
    """
    Apply a deterministic 45-degree AM halftone dot matrix inside a binary ink mask so film
    positives show authentic halftone tone modulation at screen-printable frequencies.
    """
    if not np.any(mask):
        return mask
    h, w = mask.shape
    clamped_lpi = max(25, min(85, int(lpi)))
    period = max(3.6, min(14.0, (min(w, h) / 72.0) * (45.0 / clamped_lpi) + 2.4))

    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    theta = math.radians(45.0)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    u = (xs * cos_t + ys * sin_t) / period
    v = (-xs * sin_t + ys * cos_t) / period
    du = (u - np.floor(u)) - 0.5
    dv = (v - np.floor(v)) - 0.5
    radial = np.sqrt(du * du + dv * dv) / 0.70710678

    luma = (
        0.299 * rgb[:, :, 0].astype(np.float32)
        + 0.587 * rgb[:, :, 1].astype(np.float32)
        + 0.114 * rgb[:, :, 2].astype(np.float32)
    ) / 255.0
    if target_rgb is not None:
        target_luma = (
            0.299 * target_rgb[0] + 0.587 * target_rgb[1] + 0.114 * target_rgb[2]
        ) / 255.0
        duty = np.clip(0.86 - 0.55 * np.abs(luma - target_luma), 0.18, 0.88)
    else:
        duty = np.clip(0.55 + 0.35 * luma, 0.28, 0.90)

    return np.asarray(mask & (duty >= radial), dtype=bool)


def inspect_palette_plates_from_file(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int = 0,
    choke_px: int = 1,
    max_dim: int = 1280,
    max_image_pixels: int | None = None,
    expected_plate_count: int | None = None,
    recommended_target_colours: int | None = None,
) -> PalettePlateInventory:
    """Compute per-plate coverage, island counts, speckles, bounding boxes & validation report."""
    orig_w, orig_h, rgb, alpha, visible_mask, label_map = _partition_artwork_labels(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        max_dim=max_dim,
        max_image_pixels=max_image_pixels,
    )
    h, w = rgb.shape[:2]
    vis_count = int(np.count_nonzero(visible_mask))
    plates: list[PlateMetricItem] = []

    for idx, sw in enumerate(swatches):
        pmask = label_map == idx
        p_count = int(np.count_nonzero(pmask))
        cov_pct = round((p_count / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
        ident = identify_colour((sw.rgb_r, sw.rgb_g, sw.rgb_b))

        island_count = 0
        speckle_count = 0
        bbox: tuple[int, int, int, int] | None = None
        if p_count > 0:
            n_labels, _, stats, _ = cv2.connectedComponentsWithStats(
                pmask.astype(np.uint8), connectivity=8
            )
            island_count = max(0, int(n_labels) - 1)
            if island_count > 0:
                areas = stats[1:, cv2.CC_STAT_AREA]
                speckle_count = int(np.count_nonzero(areas < 16))
            ys, xs = np.where(pmask)
            if ys.size > 0:
                bbox = (
                    int(xs.min()),
                    int(ys.min()),
                    int(xs.max() - xs.min() + 1),
                    int(ys.max() - ys.min() + 1),
                )

        plates.append(
            PlateMetricItem(
                plate_index=idx + 1,
                swatch_id=sw.id,
                entry_key=sw.entry_key,
                display_name=sw.display_name,
                hex_value=sw.hex_value,
                rgb_r=sw.rgb_r,
                rgb_g=sw.rgb_g,
                rgb_b=sw.rgb_b,
                cmyk=ident.cmyk,
                hue_family=ident.hue_family,
                reference_code=ident.reference_code,
                reference_name=ident.reference_name,
                reference_delta_e=ident.reference_delta_e,
                is_selected=sw.is_selected,
                pixel_count=p_count,
                coverage_percent=cov_pct,
                island_count=island_count,
                speckle_count=speckle_count,
                bounding_box=bbox,
            )
        )

    underbase_mask = _compute_underbase_mask(swatches, label_map, choke_px=choke_px)
    ub_px = int(np.count_nonzero(underbase_mask))
    ub_pct = round((ub_px / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
    _, mean_de, p95_de, max_de, within_tol, hotspot = _compute_pixel_error_stats(
        rgb, visible_mask, swatches, label_map
    )

    comp_rgba = reconstruct_reduced_composite_rgba(
        swatches=swatches,
        label_map=label_map,
        alpha=alpha,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
    )
    validation_report = validate_composite_and_plates(
        comp_rgba=comp_rgba,
        visible_mask=visible_mask,
        label_map=label_map,
        plate_rgbs=[(s.rgb_r, s.rgb_g, s.rgb_b) for s in swatches],
        plate_selected=[s.is_selected for s in swatches],
        plate_speckle_counts=[p.speckle_count for p in plates],
        plate_island_counts=[p.island_count for p in plates],
        mean_delta_e=mean_de,
        p95_delta_e=p95_de,
        max_delta_e=max_de,
        coverage_within_tolerance_percent=within_tol,
        recommended_target_colours=recommended_target_colours,
        expected_plate_count=expected_plate_count,
        allow_unassigned=False,
        source_rgb=rgb,
    )

    return PalettePlateInventory(
        image_width=orig_w,
        image_height=orig_h,
        preview_width=w,
        preview_height=h,
        analyzed_pixels=vis_count,
        underbase_pixel_count=ub_px,
        underbase_coverage_percent=ub_pct,
        plates=plates,
        mean_delta_e=mean_de,
        p95_delta_e=p95_de,
        coverage_within_tolerance_percent=within_tol,
        worst_hotspot_x_norm=hotspot[0] if hotspot else None,
        worst_hotspot_y_norm=hotspot[1] if hotspot else None,
        worst_hotspot_hex=hotspot[2] if hotspot else None,
        worst_hotspot_delta_e=hotspot[3] if hotspot else None,
        validation=validation_report,
    )


def render_palette_preview_png(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    mode: Literal["composite", "plate"] = "composite",
    view_mode: PlateViewMode = "overlay",
    target_swatch_id: str | None = None,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int = 0,
    choke_px: int = 1,
    halftone: bool = False,
    halftone_lpi: int = 45,
    max_dim: int = 1280,
    max_image_pixels: int | None = None,
) -> tuple[bytes, float | None]:
    """
    Render a validated Reduced Composite from discrete plate masks, plate overlay, B&W positive
    film (with optional 45-degree AM halftone screening), cutout plate, underbase film, or
    CIEDE2000 error heatmap PNG.
    """
    _, _, rgb, alpha, visible_mask, label_map = _partition_artwork_labels(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        max_dim=max_dim,
        max_image_pixels=max_image_pixels,
    )
    h, w = rgb.shape[:2]
    vis_count = int(np.count_nonzero(visible_mask))
    matched_percent: float | None = None
    out_rgba = np.zeros((h, w, 4), dtype=np.uint8)

    if mode == "composite":
        out_rgba = reconstruct_reduced_composite_rgba(
            swatches=swatches,
            label_map=label_map,
            alpha=alpha,
            ignore_transparent=ignore_transparent,
            alpha_threshold=alpha_threshold,
        )
        validation = validate_composite_and_plates(
            comp_rgba=out_rgba,
            visible_mask=visible_mask,
            label_map=label_map,
            plate_rgbs=[(s.rgb_r, s.rgb_g, s.rgb_b) for s in swatches],
            plate_selected=[s.is_selected for s in swatches],
            allow_unassigned=False,
        )
        if not validation.is_valid:
            first_err = next(
                (iss.message for iss in validation.issues if iss.severity == "error"),
                None,
            )
            raise PaletteEngineError(
                code="COMPOSITE_VALIDATION_FAILED",
                message=(
                    first_err
                    or "Reduced composite failed structural plate-synchronization validation."
                ),
            )
    elif view_mode == "error_heatmap":
        de_map, _, _, _, within_tol, _ = _compute_pixel_error_stats(
            rgb, visible_mask, swatches, label_map
        )
        matched_percent = within_tol
        vis = visible_mask & (label_map >= 0)
        if np.any(vis):
            good_m = vis & (de_map <= 5.0)
            mild_m = vis & (de_map > 5.0) & (de_map <= 12.0)
            high_m = vis & (de_map > 12.0)
            out_rgba[good_m] = [15, 23, 42, 165]
            if np.any(mild_m):
                t_mild = np.clip((de_map[mild_m] - 5.0) / 7.0, 0.0, 1.0)
                mild_rgba = np.empty((t_mild.size, 4), dtype=np.uint8)
                mild_rgba[:, 0] = np.rint(184.0 + t_mild * (245.0 - 184.0)).astype(
                    np.uint8
                )
                mild_rgba[:, 1] = np.rint(154.0 + t_mild * (158.0 - 154.0)).astype(
                    np.uint8
                )
                mild_rgba[:, 2] = np.rint(88.0 - t_mild * 77.0).astype(np.uint8)
                mild_rgba[:, 3] = 215
                out_rgba[mild_m] = mild_rgba
            if np.any(high_m):
                t_high = np.clip((de_map[high_m] - 12.0) / 16.0, 0.0, 1.0)
                high_rgba = np.empty((t_high.size, 4), dtype=np.uint8)
                high_rgba[:, 0] = np.rint(239.0 + t_high * 16.0).astype(np.uint8)
                high_rgba[:, 1] = np.rint(68.0 - t_high * 42.0).astype(np.uint8)
                high_rgba[:, 2] = np.rint(68.0 + t_high * 18.0).astype(np.uint8)
                high_rgba[:, 3] = 240
                out_rgba[high_m] = high_rgba
    elif view_mode == "underbase_film":
        underbase_mask = _compute_underbase_mask(swatches, label_map, choke_px=choke_px)
        matched_count = int(np.count_nonzero(underbase_mask))
        matched_percent = (
            round((matched_count / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
        )
        screened_mask = (
            _apply_halftone_screen(underbase_mask, rgb, None, lpi=halftone_lpi)
            if halftone
            else underbase_mask
        )
        out_rgba[:, :] = [255, 255, 255, 255]
        out_rgba[screened_mask] = [0, 0, 0, 255]
    else:
        target_idx = next(
            (i for i, sw in enumerate(swatches) if sw.id == target_swatch_id),
            None,
        )
        if target_idx is None:
            raise PaletteEngineError(
                code="PALETTE_ENTRY_NOT_FOUND",
                message="Target swatch was not found in this palette.",
            )
        target_sw = swatches[target_idx]
        plate_mask = label_map == target_idx
        matched_count = int(np.count_nonzero(plate_mask))
        matched_percent = (
            round((matched_count / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
        )

        if view_mode == "film_positive":
            screened_mask = (
                _apply_halftone_screen(
                    plate_mask,
                    rgb,
                    (target_sw.rgb_r, target_sw.rgb_g, target_sw.rgb_b),
                    lpi=halftone_lpi,
                )
                if halftone
                else plate_mask
            )
            out_rgba[:, :] = [255, 255, 255, 255]
            out_rgba[screened_mask] = [0, 0, 0, 255]
        elif view_mode == "cutout_color":
            out_rgba[plate_mask, 0] = target_sw.rgb_r
            out_rgba[plate_mask, 1] = target_sw.rgb_g
            out_rgba[plate_mask, 2] = target_sw.rgb_b
            if alpha is not None and ignore_transparent:
                out_rgba[plate_mask, 3] = np.maximum(
                    alpha[plate_mask], np.uint8(max(1, alpha_threshold))
                )
            else:
                out_rgba[plate_mask, 3] = 255
        else:
            dim_mask = visible_mask & ~plate_mask
            out_rgba[dim_mask] = [15, 23, 42, 175]
            out_rgba[plate_mask] = [
                target_sw.rgb_r,
                target_sw.rgb_g,
                target_sw.rgb_b,
                240,
            ]

    vout = pyvips.Image.new_from_memory(out_rgba.tobytes(), w, h, 4, "uchar")
    return bytes(vout.write_to_buffer(".png")), matched_percent


def recount_palette_swatches_from_file(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    max_image_pixels: int | None = None,
) -> tuple[list[tuple[str, int, float]], int]:
    """
    Re-count exact full-resolution pixel memberships and coverage percentages across all swatches
    without mutating the immutable source image bytes.
    """
    _, _, _, _, visible_mask, label_map = _partition_artwork_labels(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=0,
        max_dim=None,
        max_image_pixels=max_image_pixels,
    )
    vis_count = int(np.count_nonzero(visible_mask))
    valid_labels = label_map[label_map >= 0]
    counts = (
        np.bincount(valid_labels, minlength=len(swatches))
        if valid_labels.size > 0
        else np.zeros(len(swatches), dtype=np.int64)
    )
    results: list[tuple[str, int, float]] = []
    for idx, sw in enumerate(swatches):
        px = int(counts[idx])
        cov = round((px / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
        cov = min(100.0, max(0.0, cov))
        results.append((sw.id, px, cov))
    return results, vis_count


def _plate_mask_to_svg_string(
    mask: NDArray[np.bool_],
    *,
    fill_rgb: tuple[int, int, int],
    speckle_filter: int = 2,
) -> str:
    """Vectorize one isolated binary plate mask into crisp, hole-aware SVG paths via OpenCV."""
    h, w = mask.shape
    fill_hex = rgb_to_hex(fill_rgb[0], fill_rgb[1], fill_rgb[2])
    empty_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}"></svg>'
    )
    if not np.any(mask):
        return empty_svg

    work_u8 = mask.astype(np.uint8)
    min_area = max(0, int(speckle_filter))
    if min_area > 1:
        num_labels, cc_labels, stats, _ = cv2.connectedComponentsWithStats(work_u8, connectivity=8)
        if num_labels > 1:
            areas = stats[:, cv2.CC_STAT_AREA]
            keep = areas >= min_area
            keep[0] = False
            work_u8 = keep[cc_labels].astype(np.uint8)
            if not np.any(work_u8):
                return empty_svg

    contours, _ = cv2.findContours(work_u8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return empty_svg

    path_parts: list[str] = []
    for cnt in contours:
        if len(cnt) >= 3:
            approx = cv2.approxPolyDP(cnt, 0.65, True).reshape(-1, 2)
            if len(approx) >= 3:
                x0, y0 = int(approx[0, 0]), int(approx[0, 1])
                segs = " ".join(f"L{int(x)} {int(y)}" for x, y in approx[1:])
                path_parts.append(f"M{x0} {y0} {segs} Z")
                continue
        bx, by, bw, bh = cv2.boundingRect(cnt)
        if bw > 0 and bh > 0:
            path_parts.append(
                f"M{bx} {by} L{bx + bw} {by} L{bx + bw} {by + bh} L{bx} {by + bh} Z"
            )

    if not path_parts:
        return empty_svg

    d_attr = " ".join(path_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">'
        f'<path d="{d_attr}" fill="{fill_hex}" fill-rule="evenodd"/>'
        "</svg>"
    )


def render_plate_svg_from_file(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    target_swatch_id: str,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int = 0,
    max_dim: int = 1280,
    max_image_pixels: int | None = None,
) -> str:
    """Vectorize one separated colour plate into clean SVG contours."""
    _, _, _, _, _, label_map = _partition_artwork_labels(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        max_dim=max_dim,
        max_image_pixels=max_image_pixels,
    )
    target_idx = next(
        (i for i, sw in enumerate(swatches) if sw.id == target_swatch_id),
        None,
    )
    if target_idx is None:
        raise PaletteEngineError(
            code="PALETTE_ENTRY_NOT_FOUND",
            message="Target swatch was not found in this palette.",
        )
    sw = swatches[target_idx]
    return _plate_mask_to_svg_string(
        label_map == target_idx,
        fill_rgb=(sw.rgb_r, sw.rgb_g, sw.rgb_b),
        speckle_filter=max(1, cleanup_min_pixels // 8),
    )


def _slug_filename(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip().lower()).strip("_")
    return cleaned[:40] or "plate"


def build_separation_export_zip_from_file(
    file_path: Path,
    *,
    swatches: list[SwatchMatchRef],
    palette_name: str,
    source_checksum_sha256: str | None,
    ignore_transparent: bool = True,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int = 0,
    choke_px: int = 1,
    include_underbase: bool = True,
    include_vectors: bool = True,
    max_export_dim: int = 2400,
    max_image_pixels: int | None = None,
) -> bytes:
    """
    Generate a complete production separation archive (film PNGs, colour cutouts, SVG vectors,
    validated composite preview, underbase film, and JSON ink & quality manifest).
    """
    orig_w, orig_h, rgb, alpha, visible_mask, label_map = _partition_artwork_labels(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        max_dim=max_export_dim,
        max_image_pixels=max_image_pixels,
    )
    h, w = rgb.shape[:2]
    vis_count = int(np.count_nonzero(visible_mask))

    comp_rgba = reconstruct_reduced_composite_rgba(
        swatches=swatches,
        label_map=label_map,
        alpha=alpha,
        ignore_transparent=ignore_transparent,
        alpha_threshold=alpha_threshold,
    )
    _, mean_de, p95_de, max_de, within_tol, _ = _compute_pixel_error_stats(
        rgb, visible_mask, swatches, label_map
    )
    validation = validate_composite_and_plates(
        comp_rgba=comp_rgba,
        visible_mask=visible_mask,
        label_map=label_map,
        plate_rgbs=[(s.rgb_r, s.rgb_g, s.rgb_b) for s in swatches],
        plate_selected=[s.is_selected for s in swatches],
        mean_delta_e=mean_de,
        p95_delta_e=p95_de,
        max_delta_e=max_de,
        coverage_within_tolerance_percent=within_tol,
        allow_unassigned=False,
        source_rgb=rgb,
    )
    if not validation.is_valid:
        first_err = next(
            (iss.message for iss in validation.issues if iss.severity == "error"),
            None,
        )
        raise PaletteEngineError(
            code="COMPOSITE_VALIDATION_FAILED",
            message=first_err or "Exported reduced composite failed structural plate validation.",
        )

    zip_buf = io.BytesIO()
    manifest_plates: list[dict[str, object]] = []

    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        comp_png = bytes(
            pyvips.Image.new_from_memory(
                comp_rgba.tobytes(), w, h, 4, "uchar"
            ).write_to_buffer(".png")
        )
        zf.writestr("composite_separated.png", comp_png)

        for idx, sw in enumerate(swatches):
            pmask = label_map == idx
            px_cnt = int(np.count_nonzero(pmask))
            cov_pct = round((px_cnt / vis_count) * 100.0, 2) if vis_count > 0 else 0.0
            slug = f"{idx + 1:02d}_{_slug_filename(sw.display_name)}"
            ident = identify_colour((sw.rgb_r, sw.rgb_g, sw.rgb_b))

            film_rgba = np.full((h, w, 4), 255, dtype=np.uint8)
            film_rgba[pmask] = [0, 0, 0, 255]
            film_png = bytes(
                pyvips.Image.new_from_memory(
                    film_rgba.tobytes(), w, h, 4, "uchar"
                ).write_to_buffer(".png")
            )
            zf.writestr(f"plates/{slug}_film.png", film_png)

            cut_rgba = np.zeros((h, w, 4), dtype=np.uint8)
            cut_rgba[pmask, 0] = sw.rgb_r
            cut_rgba[pmask, 1] = sw.rgb_g
            cut_rgba[pmask, 2] = sw.rgb_b
            if alpha is not None and ignore_transparent:
                cut_rgba[pmask, 3] = np.maximum(
                    alpha[pmask], np.uint8(max(1, alpha_threshold))
                )
            else:
                cut_rgba[pmask, 3] = 255
            cut_png = bytes(
                pyvips.Image.new_from_memory(
                    cut_rgba.tobytes(), w, h, 4, "uchar"
                ).write_to_buffer(".png")
            )
            zf.writestr(f"plates/{slug}_cutout.png", cut_png)

            vector_file: str | None = None
            if include_vectors and sw.is_selected and px_cnt > 0:
                svg_content = _plate_mask_to_svg_string(
                    pmask,
                    fill_rgb=(sw.rgb_r, sw.rgb_g, sw.rgb_b),
                    speckle_filter=max(1, cleanup_min_pixels // 8),
                )
                vector_file = f"vectors/{slug}.svg"
                zf.writestr(vector_file, svg_content.encode("utf-8"))

            manifest_plates.append(
                {
                    "plate_index": idx + 1,
                    "entry_key": sw.entry_key,
                    "display_name": sw.display_name,
                    "hex_value": sw.hex_value,
                    "rgb": [sw.rgb_r, sw.rgb_g, sw.rgb_b],
                    "cmyk": list(ident.cmyk),
                    "lab_d65": [ident.lab_l, ident.lab_a, ident.lab_b],
                    "hue_family": ident.hue_family,
                    "studio_ink_ref_approx": {
                        "code": ident.reference_code,
                        "name": ident.reference_name,
                        "delta_e_00": ident.reference_delta_e,
                    },
                    "is_selected": sw.is_selected,
                    "pixel_count": px_cnt,
                    "coverage_percent": cov_pct,
                    "film_file": f"plates/{slug}_film.png",
                    "cutout_file": f"plates/{slug}_cutout.png",
                    "vector_file": vector_file,
                }
            )

        underbase_file: str | None = None
        if include_underbase:
            ub_mask = _compute_underbase_mask(swatches, label_map, choke_px=choke_px)
            if np.any(ub_mask):
                ub_rgba = np.full((h, w, 4), 255, dtype=np.uint8)
                ub_rgba[ub_mask] = [0, 0, 0, 255]
                ub_png = bytes(
                    pyvips.Image.new_from_memory(
                        ub_rgba.tobytes(), w, h, 4, "uchar"
                    ).write_to_buffer(".png")
                )
                underbase_file = "underbase/00_white_underbase_film.png"
                zf.writestr(underbase_file, ub_png)

        manifest = {
            "palette_name": palette_name,
            "source_checksum_sha256": source_checksum_sha256,
            "original_dimensions": {"width": orig_w, "height": orig_h},
            "export_dimensions": {"width": w, "height": h},
            "speckle_cleanup_px": cleanup_min_pixels,
            "underbase_choke_px": choke_px if include_underbase else None,
            "underbase_file": underbase_file,
            "quality_validation": validation_report_to_dict(validation),
            "disclaimer": (
                "Extracted values represent artwork pixels and approximate reference matches "
                "only; not certified physical ink mixes."
            ),
            "plates": manifest_plates,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))

    return zip_buf.getvalue()
