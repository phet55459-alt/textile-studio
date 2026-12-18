"""Deterministic structural & perceptual quality validation for Reduced Composites & plate masks."""

import math
import warnings
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from engines.palette.quantizer import (
    assign_pixels_ciede2000,
    ciede2000_distance_matrix,
    srgb_to_lab,
)

QualityStatus = Literal["passed", "warning", "failed"]


@dataclass(frozen=True)
class QualityIssue:
    """Single structured validation error or advisory warning."""

    code: str
    severity: Literal["error", "warning"]
    message: str
    recommendation: str | None = None


@dataclass(frozen=True)
class PaletteQualitySummary:
    """Perceptual fidelity summary & plate-count guidance computed after palette reduction."""

    quality_status: QualityStatus
    mean_delta_e: float
    p95_delta_e: float
    max_delta_e: float
    coverage_within_tolerance_percent: float
    recommended_target_colours: int | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompositeValidationReport:
    """Complete structural & perceptual validation report for plates + Reduced Composite."""

    is_valid: bool
    quality_status: QualityStatus
    active_plate_count: int
    expected_plate_count: int | None
    opaque_source_pixels: int
    covered_opaque_pixels: int
    missing_opaque_pixels: int
    unexpected_transparent_holes: int
    unexpected_composite_colors: int
    invalid_alpha_pixels: int
    plate_composite_desync_pixels: int
    total_speckle_count: int
    excessive_speckles: bool
    fractured_plate_count: int
    mean_delta_e: float
    p95_delta_e: float
    max_delta_e: float
    coverage_within_tolerance_percent: float
    recommended_target_colours: int | None
    issues: tuple[QualityIssue, ...] = ()
    mae_rgb: float = 0.0
    mse_rgb: float = 0.0
    psnr_db: float = 0.0
    ssim: float = 0.0
    boundary_f1: float = 0.0
    boundary_mean_delta_e00: float = 0.0
    overlapping_pixels: int = 0
    pixel_accuracy_de5_pct: float = 0.0
    mask_representation: str = "binary"


def _estimate_recommended_target_count_from_lab(
    u_lab: NDArray[np.float64],
    counts: NDArray[np.int64],
    de_vals: NDArray[np.float64],
    *,
    current_count: int,
    max_target_colours: int = 16,
) -> int | None:
    """Compute recommended target plate count from precomputed CIEDE2000 pixel residuals."""
    total_px = float(np.sum(counts))
    if total_px <= 0.0:
        return None

    # Sort descending by residual magnitude to identify uncovered distinct clusters.
    high_mask = de_vals >= 11.5
    if not np.any(high_mask):
        return None

    hi_lab = u_lab[high_mask]
    hi_counts = counts[high_mask]
    hi_de = de_vals[high_mask]
    order = np.argsort(-(hi_counts.astype(np.float64) * hi_de))
    hi_lab = hi_lab[order]
    hi_counts = hi_counts[order]
    hi_de_sorted = hi_de[order]

    min_share = 0.0020 * total_px
    limit = min(len(hi_lab), 1500)
    max_extra = max(0, min(max_target_colours, 16) - current_count)

    eligible = (hi_counts[:limit].astype(np.float64) >= min_share) | (
        hi_de_sorted[:limit] >= 18.0
    )
    rem = hi_lab[:limit][eligible]
    extra_count = 0
    while len(rem) > 0 and extra_count < max_extra:
        center = rem[0:1]
        extra_count += 1
        if extra_count >= max_extra or len(rem) == 1:
            break
        d_rem = ciede2000_distance_matrix(rem[1:], center)[:, 0]
        rem = rem[1:][d_rem >= 11.5]

    if extra_count == 0:
        # At least +2 if significant residual area failed 11.5 DE threshold
        if float(hi_counts.sum()) / total_px >= 0.06:
            return min(max_target_colours, current_count + 2)
        return None

    suggested = min(max_target_colours, current_count + max(2, extra_count))
    return suggested if suggested > current_count else None


def estimate_recommended_target_count(
    unique_rgb: NDArray[np.uint8],
    counts: NDArray[np.int64],
    palette_rgb: NDArray[np.uint8],
    *,
    current_count: int,
    max_target_colours: int = 16,
) -> int | None:
    """
    Estimate whether increasing target plate count materially improves perceptual fidelity.

    Computes how many additional CIEDE2000-distinct residual clusters (`DE00 >= 11.5`) carry
    meaningful pixel weight when current `target_colour_count` leaves high reconstruction error.
    """
    if len(unique_rgb) == 0 or len(palette_rgb) == 0:
        return None
    u_lab = srgb_to_lab(unique_rgb)
    p_lab = srgb_to_lab(palette_rgb)
    _, de_vals = assign_pixels_ciede2000(u_lab, p_lab)
    return _estimate_recommended_target_count_from_lab(
        u_lab,
        counts,
        de_vals,
        current_count=current_count,
        max_target_colours=max_target_colours,
    )


def evaluate_palette_quality_summary(
    unique_rgb: NDArray[np.uint8],
    counts: NDArray[np.int64],
    palette_rgb: NDArray[np.uint8],
    *,
    requested_target_count: int | None,
    unique_colour_count: int,
    max_target_colours: int = 64,
) -> PaletteQualitySummary:
    """Measure pixel-weighted CIEDE2000 error and warn when target count is tight."""
    if len(unique_rgb) == 0 or len(palette_rgb) == 0:
        return PaletteQualitySummary(
            quality_status="failed",
            mean_delta_e=0.0,
            p95_delta_e=0.0,
            max_delta_e=0.0,
            coverage_within_tolerance_percent=0.0,
            recommended_target_colours=None,
            warnings=("Palette contains no extracted swatches.",),
        )

    eval_rgb = unique_rgb
    eval_counts = counts
    if len(unique_rgb) > 65_536:
        # Bin millions of photographic/gradient shades into <=32,768 weighted 5-bit bins so
        # CIEDE2000 evaluation runs in milliseconds and <10 MiB while keeping exact counts sum.
        q_rgb = (unique_rgb >> 3).astype(np.uint32)
        q_key = (q_rgb[:, 0] << 10) | (q_rgb[:, 1] << 5) | q_rgb[:, 2]
        del q_rgb
        _, q_inv = np.unique(q_key, return_inverse=True)
        del q_key
        n_q = int(q_inv.max()) + 1
        bc_f = np.bincount(q_inv, weights=counts, minlength=n_q)
        den = np.maximum(bc_f, 1.0)
        br = np.bincount(q_inv, weights=unique_rgb[:, 0] * counts, minlength=n_q) / den
        bg = np.bincount(q_inv, weights=unique_rgb[:, 1] * counts, minlength=n_q) / den
        bb = np.bincount(q_inv, weights=unique_rgb[:, 2] * counts, minlength=n_q) / den
        eval_rgb = np.clip(np.rint(np.stack([br, bg, bb], axis=1)), 0, 255).astype(np.uint8)
        eval_counts = np.rint(bc_f).astype(np.int64)
        del q_inv, bc_f, br, bg, bb, den

    u_lab = srgb_to_lab(eval_rgb)
    p_lab = srgb_to_lab(palette_rgb)
    _, de_vals = assign_pixels_ciede2000(u_lab, p_lab)

    counts_f = eval_counts.astype(np.float64)
    total = float(np.sum(counts_f)) or 1.0
    mean_de = round(float(np.sum(de_vals * counts_f) / total), 2)
    max_de = round(float(np.max(de_vals)), 2)
    within_tol = round(
        (float(np.sum(counts_f[de_vals <= 12.0])) / total) * 100.0,
        2,
    )

    # Exact weighted 95th percentile
    sort_idx = np.argsort(de_vals)
    sorted_de = de_vals[sort_idx]
    cum_w = np.cumsum(counts_f[sort_idx]) / total
    p95_pos = int(np.searchsorted(cum_w, 0.95, side="left"))
    p95_pos = min(max(0, p95_pos), len(sorted_de) - 1)
    p95_de = round(float(sorted_de[p95_pos]), 2)

    warnings_list: list[str] = []
    status: QualityStatus = "passed"
    recommended: int | None = None

    if (
        requested_target_count is not None
        and unique_colour_count > len(palette_rgb)
        and len(palette_rgb) < requested_target_count
    ):
        status = "warning"
        warnings_list.append(
            f"Generated {len(palette_rgb)} distinct plates instead of requested "
            f"{requested_target_count} due to strict similarity merging."
        )

    if within_tol < 90.0 or p95_de > 13.5 or (mean_de > 8.0 and max_de > 20.0):
        status = "warning"
        recommended = _estimate_recommended_target_count_from_lab(
            u_lab,
            eval_counts,
            de_vals,
            current_count=len(palette_rgb),
            max_target_colours=min(max_target_colours, 16),
        )
        if recommended is not None:
            warnings_list.append(
                f"{len(palette_rgb)} plates leave noticeable colour loss "
                f"(95th pct ΔE00 {p95_de:.1f}, within-tolerance {within_tol:.1f}%). "
                f"Try {recommended} plates for higher colour fidelity."
            )
        else:
            warnings_list.append(
                f"{len(palette_rgb)} plates leave elevated colour error "
                f"(95th pct ΔE00 {p95_de:.1f}, within-tolerance {within_tol:.1f}%)."
            )

    return PaletteQualitySummary(
        quality_status=status,
        mean_delta_e=mean_de,
        p95_delta_e=p95_de,
        max_delta_e=max_de,
        coverage_within_tolerance_percent=within_tol,
        recommended_target_colours=recommended,
        warnings=tuple(warnings_list),
    )


def _ssim_gaussian_accumulate(
    src_rgb: NDArray[np.uint8],
    rec_rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    *,
    win: int,
    sigma: float,
) -> float:
    """Compute exact separable Gaussian RGB SSIM over overlapping row strips (bounded RAM)."""
    import cv2

    h, w = visible_mask.shape
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    pad = (win // 2) + 1
    strip_h = max(32, min(256, 262_144 // max(1, w)))
    vis_total = 0
    ch_sums = [0.0, 0.0, 0.0]

    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        sy0 = max(0, y0 - pad)
        sy1 = min(h, y1 + pad)
        iy0 = y0 - sy0
        iy1 = iy0 + (y1 - y0)
        vis_strip = visible_mask[y0:y1]
        v_cnt = int(np.count_nonzero(vis_strip))
        if v_cnt == 0:
            continue
        vis_total += v_cnt
        vis_ext = visible_mask[sy0:sy1]
        for c in range(3):
            x = src_rgb[sy0:sy1, :, c].astype(np.float32)
            y = np.where(vis_ext, rec_rgb[sy0:sy1, :, c].astype(np.float32), x)
            mu_x = cv2.GaussianBlur(x, (win, win), sigma)
            mu_y = cv2.GaussianBlur(y, (win, win), sigma)
            mu_x2 = mu_x * mu_x
            mu_y2 = mu_y * mu_y
            mu_xy = mu_x * mu_y
            sig_x2 = np.maximum(0.0, cv2.GaussianBlur(x * x, (win, win), sigma) - mu_x2)
            sig_y2 = np.maximum(0.0, cv2.GaussianBlur(y * y, (win, win), sigma) - mu_y2)
            sig_xy = cv2.GaussianBlur(x * y, (win, win), sigma) - mu_xy
            ssim_map = ((2.0 * mu_xy + c1) * (2.0 * sig_xy + c2)) / (
                (mu_x2 + mu_y2 + c1) * (sig_x2 + sig_y2 + c2)
            )
            ch_sums[c] += float(np.sum(ssim_map[iy0:iy1][vis_strip], dtype=np.float64))
    if vis_total == 0:
        return 1.0
    return float(sum(s / vis_total for s in ch_sums) / 3.0)


def _ciede2000_for_pairs(uniq_k: NDArray[np.uint64]) -> NDArray[np.float64]:
    """Compute exact CIEDE2000 for packed uint64 (src_rgb, rec_rgb) keys in bounded batches."""
    de_uniq = np.zeros(len(uniq_k), dtype=np.float64)
    if len(uniq_k) == 0:
        return de_uniq
    u_src = np.stack(
        [
            ((uniq_k >> 40) & 0xFF).astype(np.uint8),
            ((uniq_k >> 32) & 0xFF).astype(np.uint8),
            ((uniq_k >> 24) & 0xFF).astype(np.uint8),
        ],
        axis=1,
    )
    u_rec = np.stack(
        [
            ((uniq_k >> 16) & 0xFF).astype(np.uint8),
            ((uniq_k >> 8) & 0xFF).astype(np.uint8),
            (uniq_k & 0xFF).astype(np.uint8),
        ],
        axis=1,
    )
    same_u = np.all(u_src == u_rec, axis=1)
    diff_idx = np.flatnonzero(~same_u)
    if diff_idx.size > 0:
        u_src_lab = srgb_to_lab(u_src[diff_idx])
        u_rec_lab = srgb_to_lab(u_rec[diff_idx])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import colour

            for s in range(0, len(diff_idx), 16384):
                e = min(len(diff_idx), s + 16384)
                de_uniq[diff_idx[s:e]] = np.asarray(
                    colour.delta_E(u_src_lab[s:e], u_rec_lab[s:e], method="CIE 2000"),
                    dtype=np.float64,
                )
    return de_uniq


def compute_reconstruction_fidelity(
    *,
    source_rgb: NDArray[np.uint8],
    reconstructed_rgba: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    plate_masks_u8: list[NDArray[np.uint8]] | None = None,
) -> dict[str, float | int]:
    """
    Compute full-canvas quantitative reconstruction fidelity metrics against source artwork.

    Processes row strips so multi-megapixel canvases stay within bounded RAM (~<60 MB extra).
    Returns MAE, MSE, PSNR, Gaussian SSIM, boundary F1, boundary mean CIEDE2000,
    percentage of pixels within <= 5.0 CIEDE2000, and multi-layer overlapping pixel count.
    """
    import cv2

    h, w = visible_mask.shape
    vis_count = int(np.count_nonzero(visible_mask))
    if vis_count == 0:
        return {
            "mae_rgb": 0.0,
            "mse_rgb": 0.0,
            "psnr_db": 99.0,
            "ssim": 1.0,
            "boundary_f1": 1.0,
            "boundary_mean_delta_e00": 0.0,
            "pixel_accuracy_de5_pct": 100.0,
            "overlapping_pixels": 0,
        }

    rec_rgb = reconstructed_rgba[:, :, :3]
    strip_h = max(32, min(256, 262_144 // max(1, w)))

    # Chunked MAE / MSE (avoids full-frame float32 src/rec/diff copies).
    abs_sum = 0.0
    sq_sum = 0.0
    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        vm = visible_mask[y0:y1]
        if not np.any(vm):
            continue
        diff = source_rgb[y0:y1][vm].astype(np.float32)
        diff = diff - rec_rgb[y0:y1][vm].astype(np.float32)
        np.abs(diff, out=diff)
        abs_sum += float(np.sum(diff, dtype=np.float64))
        sq_sum += float(np.sum(diff * diff, dtype=np.float64))
        del diff
    denom = float(vis_count) * 3.0
    mae_rgb = abs_sum / denom
    mse_rgb = sq_sum / denom
    psnr_db = (
        99.0
        if mse_rgb <= 1e-8
        else float(20.0 * math.log10(255.0) - 10.0 * math.log10(mse_rgb))
    )

    # Separable Gaussian SSIM over RGB channels (safe for small grids < 7x7 too)
    if h < 3 or w < 3:
        ssim_val = 1.0 if mae_rgb <= 1e-5 else max(0.0, 1.0 - (mae_rgb / 255.0))
    else:
        win = min(7, h if h % 2 == 1 else h - 1, w if w % 2 == 1 else w - 1)
        win = max(3, win)
        sigma = 1.5 if win >= 7 else 0.9
        ssim_val = _ssim_gaussian_accumulate(
            source_rgb, rec_rgb, visible_mask, win=win, sigma=sigma
        )

    # Boundary detection & edge localization (compact uint8 strips + exact CIEDE2000).
    k3 = np.ones((3, 3), dtype=np.uint8)
    src_e_cnt = 0
    rec_e_cnt = 0
    tp_p = 0
    tp_r = 0
    de_le5_count = 0
    edge_de_sum = 0.0
    edge_de_count = 0
    edge_pad = 2

    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        sy0 = max(0, y0 - edge_pad)
        sy1 = min(h, y1 + edge_pad)
        iy0 = y0 - sy0
        iy1 = iy0 + (y1 - y0)

        src_strip = source_rgb[sy0:sy1]
        rec_strip = rec_rgb[sy0:sy1]
        vis_ext = visible_mask[sy0:sy1]
        src_g = cv2.cvtColor(src_strip, cv2.COLOR_RGB2GRAY)
        rec_masked = np.where(vis_ext[:, :, None], rec_strip, src_strip)
        rec_g = cv2.cvtColor(rec_masked, cv2.COLOR_RGB2GRAY)
        del rec_masked

        src_edge_ext = ((cv2.dilate(src_g, k3) - cv2.erode(src_g, k3)) >= 18) & vis_ext
        rec_edge_ext = ((cv2.dilate(rec_g, k3) - cv2.erode(rec_g, k3)) >= 18) & vis_ext
        src_edge = src_edge_ext[iy0:iy1]
        rec_edge = rec_edge_ext[iy0:iy1]
        src_e_cnt += int(np.count_nonzero(src_edge))
        rec_e_cnt += int(np.count_nonzero(rec_edge))
        if np.any(rec_edge):
            dil_src = cv2.dilate(src_edge_ext.astype(np.uint8), k3)[iy0:iy1] > 0
            tp_p += int(np.count_nonzero(rec_edge & dil_src))
        if np.any(src_edge):
            dil_rec = cv2.dilate(rec_edge_ext.astype(np.uint8), k3)[iy0:iy1] > 0
            tp_r += int(np.count_nonzero(src_edge & dil_rec))
        del src_g, rec_g, src_edge_ext, rec_edge_ext, rec_edge

        vm = visible_mask[y0:y1]
        if not np.any(vm):
            continue
        vis_src_u8 = source_rgb[y0:y1][vm]
        vis_rec_u8 = rec_rgb[y0:y1][vm]
        edge_vis_mask = src_edge[vm]
        pair_key = (
            (vis_src_u8[:, 0].astype(np.uint64) << 40)
            | (vis_src_u8[:, 1].astype(np.uint64) << 32)
            | (vis_src_u8[:, 2].astype(np.uint64) << 24)
            | (vis_rec_u8[:, 0].astype(np.uint64) << 16)
            | (vis_rec_u8[:, 1].astype(np.uint64) << 8)
            | vis_rec_u8[:, 2].astype(np.uint64)
        )
        del vis_src_u8, vis_rec_u8
        uniq_k, cnt_k = np.unique(pair_key, return_counts=True)
        de_arr = _ciede2000_for_pairs(uniq_k)
        de_le5_count += int(np.sum(cnt_k[de_arr <= 5.0]))
        if np.any(edge_vis_mask):
            ek, ec = np.unique(pair_key[edge_vis_mask], return_counts=True)
            pos = np.searchsorted(uniq_k, ek)
            edge_de_sum += float(np.sum(de_arr[pos] * ec, dtype=np.float64))
            edge_de_count += int(np.sum(ec))
        del pair_key, edge_vis_mask, uniq_k, cnt_k, de_arr

    if src_e_cnt == 0 and rec_e_cnt == 0:
        boundary_f1 = 1.0
    elif src_e_cnt == 0 or rec_e_cnt == 0:
        boundary_f1 = 0.0
    else:
        prec = tp_p / rec_e_cnt
        rec_r = tp_r / src_e_cnt
        boundary_f1 = (2.0 * prec * rec_r / (prec + rec_r)) if (prec + rec_r) > 0 else 0.0

    acc_de5 = (float(de_le5_count) / float(vis_count)) * 100.0
    bnd_de = (edge_de_sum / float(edge_de_count)) if edge_de_count > 0 else 0.0

    overlapping = 0
    if plate_masks_u8:
        for y0 in range(0, h, strip_h):
            y1 = min(h, y0 + strip_h)
            active_cnt = np.zeros((y1 - y0, w), dtype=np.uint8)
            for pm in plate_masks_u8:
                active_cnt += (pm[y0:y1] > 0)
            overlapping += int(np.count_nonzero((active_cnt > 1) & visible_mask[y0:y1]))

    return {
        "mae_rgb": round(mae_rgb, 3),
        "mse_rgb": round(mse_rgb, 3),
        "psnr_db": round(psnr_db, 2),
        "ssim": round(ssim_val, 4),
        "boundary_f1": round(boundary_f1, 4),
        "boundary_mean_delta_e00": round(bnd_de, 2),
        "pixel_accuracy_de5_pct": round(acc_de5, 2),
        "overlapping_pixels": overlapping,
    }


def validate_composite_and_plates(
    *,
    comp_rgba: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    label_map: NDArray[np.integer],
    plate_rgbs: list[tuple[int, int, int]],
    plate_selected: list[bool],
    plate_speckle_counts: list[int] | None = None,
    plate_island_counts: list[int] | None = None,
    mean_delta_e: float = 0.0,
    p95_delta_e: float = 0.0,
    max_delta_e: float = 0.0,
    coverage_within_tolerance_percent: float = 100.0,
    recommended_target_colours: int | None = None,
    expected_plate_count: int | None = None,
    allow_unassigned: bool = False,
    source_rgb: NDArray[np.uint8] | None = None,
    plate_masks_u8: list[NDArray[np.uint8]] | None = None,
    mask_representation: str = "binary",
) -> CompositeValidationReport:
    """
    Deterministically audit structural plate-to-composite consistency and perceptual accuracy.

    Critical structural defects mark `is_valid = False` and `quality_status = "failed"`.
    """
    h, w = visible_mask.shape
    opaque_source_pixels = int(np.count_nonzero(visible_mask))
    selected_indices = [i for i, sel in enumerate(plate_selected) if sel]
    all_selected = len(selected_indices) == len(plate_selected)

    active_union = np.zeros((h, w), dtype=np.bool_)
    rgb_mismatch = np.zeros((h, w), dtype=np.bool_)
    comp_r = comp_rgba[:, :, 0]
    comp_g = comp_rgba[:, :, 1]
    comp_b = comp_rgba[:, :, 2]
    is_grayscale_mode = mask_representation == "grayscale" and plate_masks_u8 is not None
    if is_grayscale_mode and plate_masks_u8 is not None:
        comp_f = np.zeros((h, w, 3), dtype=np.float32)
        for idx in reversed(selected_indices):
            pm = plate_masks_u8[idx]
            has_px = pm > 0
            if np.any(has_px):
                active_union |= has_px
                af = (pm.astype(np.float32) / 255.0)[:, :, None]
                r, g, b = plate_rgbs[idx]
                lrgb = np.array([r, g, b], dtype=np.float32)[None, None, :]
                comp_f = lrgb * af + comp_f * (1.0 - af)
        exp_rgb = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
        rgb_mismatch = active_union & (
            (np.abs(comp_r.astype(np.int16) - exp_rgb[:, :, 0].astype(np.int16)) > 2)
            | (np.abs(comp_g.astype(np.int16) - exp_rgb[:, :, 1].astype(np.int16)) > 2)
            | (np.abs(comp_b.astype(np.int16) - exp_rgb[:, :, 2].astype(np.int16)) > 2)
        )
    else:
        for idx in selected_indices:
            m = label_map == idx
            if np.any(m):
                active_union |= m
                r, g, b = plate_rgbs[idx]
                rgb_mismatch |= m & ((comp_r != r) | (comp_g != g) | (comp_b != b))
            del m

    covered_opaque_pixels = int(np.count_nonzero(visible_mask & active_union))
    if allow_unassigned or not all_selected:
        missing_opaque_pixels = 0
        unexpected_transparent_holes = int(
            np.count_nonzero(active_union & (comp_rgba[:, :, 3] == 0))
        )
    else:
        missing_opaque_pixels = (
            int(np.count_nonzero(visible_mask & ~active_union))
            if is_grayscale_mode
            else int(np.count_nonzero(visible_mask & (label_map < 0)))
        )
        unexpected_transparent_holes = int(
            np.count_nonzero(visible_mask & (comp_rgba[:, :, 3] == 0))
        )

    comp_alpha = comp_rgba[:, :, 3]
    comp_opaque = comp_alpha > 0
    invalid_alpha_pixels = int(
        np.count_nonzero(
            (comp_opaque & ~active_union) | (active_union & ~comp_opaque)
        )
    )

    plate_composite_desync_pixels = int(
        np.count_nonzero((comp_opaque != active_union) | (active_union & rgb_mismatch))
    )
    del active_union, rgb_mismatch

    allowed_packed = {
        ((int(plate_rgbs[idx][0]) << 16) | (int(plate_rgbs[idx][1]) << 8) | int(plate_rgbs[idx][2]))
        for idx in selected_indices
    }
    unexpected_composite_colors = 0
    if np.any(comp_opaque) and not is_grayscale_mode:
        vis_packed = comp_r[comp_opaque].astype(np.uint32)
        vis_packed <<= 8
        vis_packed |= comp_g[comp_opaque]
        vis_packed <<= 8
        vis_packed |= comp_b[comp_opaque]
        uniq_vis = np.unique(vis_packed)
        disallowed = [int(v) for v in uniq_vis.tolist() if int(v) not in allowed_packed]
        if disallowed:
            unexpected_composite_colors = int(np.count_nonzero(np.isin(vis_packed, disallowed)))
        del vis_packed
    del comp_opaque

    total_speckles = int(sum(plate_speckle_counts)) if plate_speckle_counts else 0
    # Relative threshold normalized by canvas area & plate count
    speckle_limit = max(350, int((h * w) * 0.0020))
    excessive_speckles = total_speckles > speckle_limit

    fractured_plate_count = 0
    if plate_island_counts:
        fractured_plate_count = sum(1 for c in plate_island_counts if c > 450)

    issues: list[QualityIssue] = []
    if plate_composite_desync_pixels > 0:
        issues.append(
            QualityIssue(
                code="PLATE_COMPOSITE_DESYNC",
                severity="error",
                message=(
                    f"{plate_composite_desync_pixels:,} pixels differ between active plate masks "
                    "and the reconstructed composite."
                ),
                recommendation="Rebuild the reduced composite directly from active plate masks.",
            )
        )
    if unexpected_composite_colors > 0:
        issues.append(
            QualityIssue(
                code="UNEXPECTED_COMPOSITE_COLORS",
                severity="error",
                message=(
                    f"Reduced composite contains {unexpected_composite_colors:,} pixels outside "
                    "the approved active palette."
                ),
                recommendation="Ensure composite rendering avoids blended or interpolated colors.",
            )
        )
    if unexpected_transparent_holes > 0 or missing_opaque_pixels > 0:
        issues.append(
            QualityIssue(
                code="MISSING_OPAQUE_PIXELS",
                severity="error",
                message=(
                    f"Detected {unexpected_transparent_holes:,} unexpected transparent holes and "
                    f"{missing_opaque_pixels:,} unassigned opaque pixels."
                ),
                recommendation="Verify alpha thresholds and ensure full pixel-to-plate coverage.",
            )
        )
    if invalid_alpha_pixels > 0:
        issues.append(
            QualityIssue(
                code="INVALID_ALPHA_VALUES",
                severity="error",
                message=(
                    f"{invalid_alpha_pixels:,} pixels have mismatched alpha vs active plates."
                ),
                recommendation="Preserve source alpha cleanly on active pixels only.",
            )
        )
    if (
        expected_plate_count is not None
        and len(plate_rgbs) != expected_plate_count
        and opaque_source_pixels > 0
    ):
        issues.append(
            QualityIssue(
                code="PLATE_COUNT_MISMATCH",
                severity="warning",
                message=(
                    f"Generated {len(plate_rgbs)} plates against target of {expected_plate_count}."
                ),
                recommendation="Re-run analysis or adjust target plate count.",
            )
        )
    if excessive_speckles or fractured_plate_count > 0:
        issues.append(
            QualityIssue(
                code="EXCESSIVE_FRAGMENTS",
                severity="warning",
                message=(
                    f"Detected {total_speckle_count_label(total_speckles)} isolated fragments "
                    f"across {len(plate_rgbs)} plates."
                ),
                recommendation=(
                    "Enable Light (16 px) speckle cleanup or increase target palette size."
                ),
            )
        )
    if (
        coverage_within_tolerance_percent < 90.0
        or p95_delta_e > 13.5
        or (mean_delta_e > 8.0 and max_delta_e > 20.0)
    ):
        rec = (
            f"Increase palette target to {recommended_target_colours} plates "
            "to capture missed tones."
            if recommended_target_colours is not None
            else "Increase target plate count or pin missing hotspot colours from Heatmap."
        )
        issues.append(
            QualityIssue(
                code="HIGH_RECONSTRUCTION_ERROR",
                severity="warning",
                message=(
                    f"Perceptual colour difference is elevated (95th pct ΔE00 {p95_delta_e:.1f}, "
                    f"{coverage_within_tolerance_percent:.1f}% within ≤12 ΔE)."
                ),
                recommendation=rec,
            )
        )

    has_error = any(item.severity == "error" for item in issues)
    has_warning = any(item.severity == "warning" for item in issues)
    status: QualityStatus = "failed" if has_error else ("warning" if has_warning else "passed")

    fidelity: dict[str, float | int] = {}
    if source_rgb is not None:
        fidelity = compute_reconstruction_fidelity(
            source_rgb=source_rgb,
            reconstructed_rgba=comp_rgba,
            visible_mask=visible_mask,
            plate_masks_u8=plate_masks_u8,
        )

    return CompositeValidationReport(
        is_valid=not has_error,
        quality_status=status,
        active_plate_count=len(selected_indices),
        expected_plate_count=expected_plate_count,
        opaque_source_pixels=opaque_source_pixels,
        covered_opaque_pixels=covered_opaque_pixels,
        missing_opaque_pixels=missing_opaque_pixels,
        unexpected_transparent_holes=unexpected_transparent_holes,
        unexpected_composite_colors=unexpected_composite_colors,
        invalid_alpha_pixels=invalid_alpha_pixels,
        plate_composite_desync_pixels=plate_composite_desync_pixels,
        total_speckle_count=total_speckles,
        excessive_speckles=excessive_speckles,
        fractured_plate_count=fractured_plate_count,
        mean_delta_e=round(float(mean_delta_e), 2),
        p95_delta_e=round(float(p95_delta_e), 2),
        max_delta_e=round(float(max_delta_e), 2),
        coverage_within_tolerance_percent=round(float(coverage_within_tolerance_percent), 2),
        recommended_target_colours=recommended_target_colours,
        issues=tuple(issues),
        mae_rgb=float(fidelity.get("mae_rgb", 0.0)),
        mse_rgb=float(fidelity.get("mse_rgb", 0.0)),
        psnr_db=float(fidelity.get("psnr_db", 0.0)),
        ssim=float(fidelity.get("ssim", 0.0)),
        boundary_f1=float(fidelity.get("boundary_f1", 0.0)),
        boundary_mean_delta_e00=float(fidelity.get("boundary_mean_delta_e00", 0.0)),
        overlapping_pixels=int(fidelity.get("overlapping_pixels", 0)),
        pixel_accuracy_de5_pct=float(fidelity.get("pixel_accuracy_de5_pct", 0.0)),
        mask_representation=str(mask_representation),
    )


def total_speckle_count_label(count: int) -> str:
    return f"{count:,}"


def validation_report_to_dict(report: CompositeValidationReport) -> dict[str, Any]:
    """Serialize validation report safely into JSON-compatible dict."""
    return {
        "is_valid": report.is_valid,
        "quality_status": report.quality_status,
        "active_plate_count": report.active_plate_count,
        "expected_plate_count": report.expected_plate_count,
        "opaque_source_pixels": report.opaque_source_pixels,
        "covered_opaque_pixels": report.covered_opaque_pixels,
        "missing_opaque_pixels": report.missing_opaque_pixels,
        "unexpected_transparent_holes": report.unexpected_transparent_holes,
        "unexpected_composite_colors": report.unexpected_composite_colors,
        "invalid_alpha_pixels": report.invalid_alpha_pixels,
        "plate_composite_desync_pixels": report.plate_composite_desync_pixels,
        "total_speckle_count": report.total_speckle_count,
        "excessive_speckles": report.excessive_speckles,
        "fractured_plate_count": report.fractured_plate_count,
        "mean_delta_e": report.mean_delta_e,
        "p95_delta_e": report.p95_delta_e,
        "max_delta_e": report.max_delta_e,
        "coverage_within_tolerance_percent": report.coverage_within_tolerance_percent,
        "recommended_target_colours": report.recommended_target_colours,
        "mae_rgb": report.mae_rgb,
        "mse_rgb": report.mse_rgb,
        "psnr_db": report.psnr_db,
        "ssim": report.ssim,
        "boundary_f1": report.boundary_f1,
        "boundary_mean_delta_e00": report.boundary_mean_delta_e00,
        "overlapping_pixels": report.overlapping_pixels,
        "pixel_accuracy_de5_pct": report.pixel_accuracy_de5_pct,
        "mask_representation": report.mask_representation,
        "issues": [
            {
                "code": issue.code,
                "severity": issue.severity,
                "message": issue.message,
                "recommendation": issue.recommendation,
            }
            for issue in report.issues
        ],
    }
