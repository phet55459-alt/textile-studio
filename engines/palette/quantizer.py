"""Deterministic spatial CIE L*a*b* + CIEDE2000 quantization and spot ink extraction."""

import math
import warnings
from typing import Any, Literal, Protocol

import cv2
import numpy as np
from numpy.typing import NDArray
from skimage.segmentation import slic

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import colour

# IEC 61966-2-1 sRGB -> CIE XYZ (D65 illuminant) matrix
_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)

_XYZ_TO_SRGB = np.array(
    [
        [3.2404542, -1.5371385, -0.4985314],
        [-0.9692660, 1.8760108, 0.0415560],
        [0.0556434, -0.2040259, 1.0572252],
    ],
    dtype=np.float64,
)

_D65_WHITE = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)
_LAB_EPSILON = 216.0 / 24389.0
_LAB_KAPPA = 24389.0 / 27.0

_DIRECT_EXACT_THRESHOLD = 8192
_MAX_FINE_BINS = 18000
_NEUTRAL_CHROMA_CUTOFF = 9.5
_DARK_LUMA_CUTOFF = 28.0
_NEUTRAL_SEED_MIN_DE_SQ = 240.0
_CIEDE2000_RESEED_MIN_ERROR = 6.5
_RESIDUAL_HIGH_DE2000_THRESHOLD = 13.0
_CIEDE2000_OUTPUT_DEDUP_THRESHOLD = 0.8


def _pack_rgb(colors_uint8: NDArray[np.uint8]) -> NDArray[np.uint32]:
    r = colors_uint8[:, 0].astype(np.uint32)
    g = colors_uint8[:, 1].astype(np.uint32)
    b = colors_uint8[:, 2].astype(np.uint32)
    return np.asarray((r << 16) | (g << 8) | b, dtype=np.uint32)


def sanitize_transparent_rgb(
    rgb: NDArray[np.uint8],
    valid_mask: NDArray[np.bool_],
) -> NDArray[np.uint8]:
    """
    Fill non-visible / transparent pixel RGB channels from nearest visible neighbor.

    Prevents arbitrary hidden RGB payloads in `alpha == 0` pixels (e.g., `#000000` or `#FF00FF`)
    from bleeding black, white, or colour fringes into adjacent visible artwork during
    filtering, SLIC superpixel extraction, or area downsampling.
    """
    if np.all(valid_mask):
        return rgb
    if not np.any(valid_mask):
        return np.zeros_like(rgb)

    src = (~valid_mask).astype(np.uint8)
    _, labels = cv2.distanceTransformWithLabels(
        src, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    valid_flat_indices = np.flatnonzero(valid_mask.reshape(-1))
    flat_rgb = rgb.reshape(-1, 3)
    label_idx = np.clip(labels.reshape(-1).astype(np.int64) - 1, 0, len(valid_flat_indices) - 1)
    filled_flat = flat_rgb[valid_flat_indices[label_idx]]
    return np.asarray(filled_flat.reshape(rgb.shape), dtype=np.uint8)


def srgb_to_lab(rgb_u8: NDArray[np.uint8]) -> NDArray[np.float64]:
    """Convert uint8 sRGB (N, 3) array deterministically to CIE L*a*b* (D65)."""
    scaled = rgb_u8.astype(np.float64) / 255.0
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


def lab_to_srgb_u8(lab: NDArray[np.float64]) -> NDArray[np.uint8]:
    """Convert CIE L*a*b* (D65) (K, 3) array back to clamped uint8 sRGB."""
    fy = (lab[:, 0] + 16.0) / 116.0
    fx = lab[:, 1] / 500.0 + fy
    fz = fy - lab[:, 2] / 200.0

    f = np.stack([fx, fy, fz], axis=1)
    f_cubed = f * f * f
    xyz_norm = np.where(
        f_cubed > _LAB_EPSILON,
        f_cubed,
        (116.0 * f - 16.0) / _LAB_KAPPA,
    )
    xyz = xyz_norm * _D65_WHITE
    linear = xyz @ _XYZ_TO_SRGB.T
    linear_clipped = np.clip(linear, 0.0, 1.0)
    srgb = np.where(
        linear_clipped <= 0.0031308,
        linear_clipped * 12.92,
        1.055 * np.power(linear_clipped, 1.0 / 2.4) - 0.055,
    )
    return np.asarray(np.clip(np.rint(srgb * 255.0), 0, 255), dtype=np.uint8)


def ciede2000_distance_matrix(
    lab_a: NDArray[np.float64],
    lab_b: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Compute pairwise CIEDE2000 distances between (M, 3) and (K, 3) CIE L*a*b* arrays."""
    raw: Any = colour.delta_E(lab_a[:, None, :], lab_b[None, :, :], method="CIE 2000")
    return np.asarray(raw, dtype=np.float64)


def assign_pixels_ciede2000(
    unique_lab: NDArray[np.float64],
    centroids_lab: NDArray[np.float64],
) -> tuple[NDArray[np.int32], NDArray[np.float64]]:
    """
    Assign each unique CIE L*a*b* colour deterministically to its nearest centroid by CIEDE2000.

    Uses exact full-matrix CIEDE2000 for <=10 centroids or small inputs, and exact top-8
    CIE76 candidate reranking in CIEDE2000 for large palettes to stay fast on 12MP images.
    Ties break strictly by lowest centroid index.
    """
    n_colors = unique_lab.shape[0]
    k_centroids = centroids_lab.shape[0]
    assignments = np.empty(n_colors, dtype=np.int32)
    min_de = np.empty(n_colors, dtype=np.float64)
    if n_colors == 0 or k_centroids == 0:
        return assignments, min_de

    if k_centroids == 1:
        assignments.fill(0)
        chunk = 32768
        for start in range(0, n_colors, chunk):
            end = min(start + chunk, n_colors)
            d = np.asarray(
                colour.delta_E(
                    unique_lab[start:end],
                    np.broadcast_to(centroids_lab[0], (end - start, 3)),
                    method="CIE 2000",
                ),
                dtype=np.float64,
            )
            min_de[start:end] = d
        return assignments, min_de

    if k_centroids <= 10 or (n_colors * k_centroids) <= 250_000:
        chunk_size = max(1024, 240_000 // max(1, k_centroids))
        for start in range(0, n_colors, chunk_size):
            end = min(start + chunk_size, n_colors)
            de_mat = ciede2000_distance_matrix(unique_lab[start:end], centroids_lab)
            best = np.argmin(de_mat, axis=1)
            assignments[start:end] = best.astype(np.int32)
            min_de[start:end] = de_mat[np.arange(end - start), best]
        return assignments, min_de

    top_m = min(k_centroids, 8)
    chunk_size = 12288
    for start in range(0, n_colors, chunk_size):
        end = min(start + chunk_size, n_colors)
        block = unique_lab[start:end]
        diffs = block[:, None, :] - centroids_lab[None, :, :]
        dist_sq = (diffs * diffs).sum(axis=2)
        cand_indices = np.argpartition(dist_sq, kth=top_m - 1, axis=1)[:, :top_m]
        cand_indices.sort(axis=1)
        cand_labs = centroids_lab[cand_indices]
        cand_de = np.asarray(
            colour.delta_E(block[:, None, :], cand_labs, method="CIE 2000"),
            dtype=np.float64,
        )
        local_best = np.argmin(cand_de, axis=1)
        row_arange = np.arange(end - start)
        assignments[start:end] = cand_indices[row_arange, local_best].astype(np.int32)
        min_de[start:end] = cand_de[row_arange, local_best]

    return assignments, min_de


def fast_ciede2000_top_k(
    src_lab: NDArray[np.float64],
    pal_lab: NDArray[np.float64],
    *,
    top_k: int = 3,
    pre_candidates: int = 8,
) -> tuple[NDArray[np.int32], NDArray[np.float64]]:
    """
    Fast deterministic hierarchical top-k CIEDE2000 lookup:
    shortlists `pre_candidates` nearest entries in CIE76 L*a*b* and reranks via exact CIEDE2000.
    """
    import warnings

    n_u = int(src_lab.shape[0])
    k_cnt = int(pal_lab.shape[0])
    keep_k = min(max(1, int(top_k)), k_cnt)
    if n_u == 0 or k_cnt == 0:
        return np.empty((0, keep_k), dtype=np.int32), np.empty((0, keep_k), dtype=np.float64)

    if (n_u * k_cnt) <= 120_000:
        de_mat = ciede2000_distance_matrix(src_lab, pal_lab)
        order = np.argsort(de_mat, axis=1)[:, :keep_k]
        rows = np.arange(n_u)[:, None]
        return order.astype(np.int32), de_mat[rows, order]

    if k_cnt <= pre_candidates:
        cand_idx = np.empty((n_u, keep_k), dtype=np.int32)
        cand_de = np.empty((n_u, keep_k), dtype=np.float64)
        chunk = max(1024, 120_000 // k_cnt)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for s in range(0, n_u, chunk):
                e = min(n_u, s + chunk)
                de_mat = ciede2000_distance_matrix(src_lab[s:e], pal_lab)
                order = np.argsort(de_mat, axis=1)[:, :keep_k]
                rows = np.arange(e - s)[:, None]
                cand_idx[s:e] = order.astype(np.int32)
                cand_de[s:e] = de_mat[rows, order]
        return cand_idx, cand_de

    m_pre = min(k_cnt, max(keep_k, int(pre_candidates)))
    cand_idx = np.empty((n_u, m_pre), dtype=np.int32)
    chunk = 32768
    for s in range(0, n_u, chunk):
        e = min(n_u, s + chunk)
        diff = src_lab[s:e, None, :] - pal_lab[None, :, :]
        d2 = np.sum(diff * diff, axis=2)
        part = np.argpartition(d2, m_pre - 1, axis=1)[:, :m_pre]
        part.sort(axis=1)
        cand_idx[s:e] = part.astype(np.int32)

    cand_de = np.empty((n_u, m_pre), dtype=np.float64)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for s in range(0, n_u, 16384):
            e = min(n_u, s + 16384)
            cand_labs = pal_lab[cand_idx[s:e]]
            cand_de[s:e] = np.asarray(
                colour.delta_E(src_lab[s:e, None, :], cand_labs, method="CIE 2000"),
                dtype=np.float64,
            )

    local_order = np.argsort(cand_de, axis=1)[:, :keep_k]
    rows = np.arange(n_u)[:, None]
    return cand_idx[rows, local_order], cand_de[rows, local_order]


class RegionGuidanceProvider(Protocol):
    """
    Extensible region segmentation interface (support-only, never generative redrawing).

    Implementations may wrap classical CV graph segmentation or external AI vision
    encoders (e.g. SAM2 / semantic masks) to supply spatial object/motif region labels.
    """

    def segment_regions(
        self,
        rgb: NDArray[np.uint8],
        visible_mask: NDArray[np.bool_],
    ) -> NDArray[np.int32]:
        """Return integer region IDs matching `(H, W)` with `-1` outside visible areas."""
        ...


class StructuralRegionProvider:
    """Zero-dependency CV Felzenszwalb superpixel/region proposal provider."""

    def __init__(self, *, max_proxy_dim: int = 480, scale: float = 85.0) -> None:
        self.max_proxy_dim = max_proxy_dim
        self.scale = scale

    def segment_regions(
        self,
        rgb: NDArray[np.uint8],
        visible_mask: NDArray[np.bool_],
    ) -> NDArray[np.int32]:
        import cv2
        from skimage.segmentation import felzenszwalb

        h, w = rgb.shape[:2]
        if h < 16 or w < 16 or not np.any(visible_mask):
            return np.where(visible_mask, 0, -1).astype(np.int32)

        clean = sanitize_transparent_rgb(rgb, visible_mask)
        longest = max(h, w)
        if longest > self.max_proxy_dim:
            sc = float(self.max_proxy_dim) / float(longest)
            pw, ph = max(16, round(w * sc)), max(16, round(h * sc))
            small = np.asarray(
                cv2.resize(clean, (pw, ph), interpolation=cv2.INTER_AREA),
                dtype=np.uint8,
            )
        else:
            pw, ph = w, h
            small = clean

        seg_small = felzenszwalb(
            small,
            scale=self.scale,
            sigma=0.6,
            min_size=max(24, (pw * ph) // 320),
        ).astype(np.int32)
        if (pw, ph) != (w, h):
            seg = cv2.resize(seg_small, (w, h), interpolation=cv2.INTER_NEAREST).astype(np.int32)
        else:
            seg = seg_small
        return np.where(visible_mask, seg, -1).astype(np.int32)


def _structure_maps_block(
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    import cv2

    clean = sanitize_transparent_rgb(rgb, visible_mask)
    gray = cv2.cvtColor(clean, cv2.COLOR_RGB2GRAY).astype(np.float32)
    k3 = np.ones((3, 3), dtype=np.uint8)
    dil = cv2.dilate(clean, k3)
    ero = cv2.erode(clean, k3)
    if clean is not rgb:
        del clean
    local_range = np.max(dil - ero, axis=2).astype(np.float32)
    del dil, ero

    k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    k9 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    blackhat = np.maximum(
        cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, k5),
        cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, k9),
    )
    tophat = np.maximum(
        cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, k5),
        cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, k9),
    )
    del gray
    thin_stroke = np.maximum(blackhat, tophat)
    del blackhat, tophat
    return local_range, thin_stroke


def compute_fullres_structure_maps(
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """
    Compute full-resolution 3x3 colour range and multi-scale BlackHat/TopHat thin-vein ridges.

    Preserves 1-2 px dark petal veins, metallic highlights, and fine outlines without proxy blur.
    """
    h, w = rgb.shape[:2]
    if h * w <= 600_000:
        return _structure_maps_block(rgb, visible_mask)

    local_range = np.empty((h, w), dtype=np.float32)
    thin_stroke = np.empty((h, w), dtype=np.float32)
    pad = 8
    strip_h = 512
    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        sy0, sy1 = max(0, y0 - pad), min(h, y1 + pad)
        lr_b, ts_b = _structure_maps_block(rgb[sy0:sy1], visible_mask[sy0:sy1])
        local_range[y0:y1] = lr_b[y0 - sy0 : y1 - sy0]
        thin_stroke[y0:y1] = ts_b[y0 - sy0 : y1 - sy0]
        del lr_b, ts_b
    return local_range, thin_stroke


def _extract_structure_bins_tiled(
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    active_mask: NDArray[np.bool_],
    *,
    region_provider: RegionGuidanceProvider | None,
) -> tuple[
    NDArray[np.uint8],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.uint8],
    NDArray[np.float64],
]:
    """
    Accumulate full-resolution structure-weighted 5-bit colour bins across 512-row tiles.

    Keeps peak RAM under ~35 MiB on 12+ MP images while retaining exact 1-2 px vein
    and flat-interior weights across every full-res pixel.
    """
    n_bins = 32_768
    bc = np.zeros(n_bins, dtype=np.float64)
    bw = np.zeros(n_bins, dtype=np.float64)
    bf = np.zeros(n_bins, dtype=np.float64)
    bv = np.zeros(n_bins, dtype=np.float64)
    br = np.zeros(n_bins, dtype=np.float64)
    bg = np.zeros(n_bins, dtype=np.float64)
    bb = np.zeros(n_bins, dtype=np.float64)
    vis_bc = np.zeros(n_bins, dtype=np.float64)
    vr = np.zeros(n_bins, dtype=np.float64)
    vg = np.zeros(n_bins, dtype=np.float64)
    vb = np.zeros(n_bins, dtype=np.float64)

    reg_map_custom: NDArray[np.int32] | None = None
    if region_provider is not None and type(region_provider) is not StructuralRegionProvider:
        reg_map_custom = region_provider.segment_regions(rgb, active_mask)

    h = int(rgb.shape[0])
    pad = 8
    strip_h = 512
    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        sy0, sy1 = max(0, y0 - pad), min(h, y1 + pad)
        act_strip = active_mask[y0:y1]
        if np.any(act_strip):
            lr_b, ts_b = _structure_maps_block(rgb[sy0:sy1], active_mask[sy0:sy1])
            inner_sl = slice(y0 - sy0, y1 - sy0)
            v_range = lr_b[inner_sl][act_strip]
            v_stroke = ts_b[inner_sl][act_strip]
            del lr_b, ts_b

            is_flat = v_range <= 4.0
            is_vein = (~is_flat) & (v_stroke >= 14.0)
            is_aa = (v_range > 10.0) & (~is_vein)
            w_px = np.ones(v_range.shape[0], dtype=np.float64)
            w_px[is_flat] = 2.6
            w_px[is_vein] = 5.5
            w_px[is_aa] = 0.08
            if reg_map_custom is not None:
                reg_vis = reg_map_custom[y0:y1][act_strip]
                if reg_vis.size > 0 and int(np.max(reg_vis)) > 0:
                    w_px = np.where(reg_vis >= 0, w_px * 1.15, w_px)
                del reg_vis

            act_rgb = rgb[y0:y1][act_strip]
            q_key = (
                ((act_rgb[:, 0].astype(np.uint16) >> 3) << 10)
                | ((act_rgb[:, 1].astype(np.uint16) >> 3) << 5)
                | (act_rgb[:, 2].astype(np.uint16) >> 3)
            )
            bc += np.bincount(q_key, minlength=n_bins)
            bw += np.bincount(q_key, weights=w_px, minlength=n_bins)
            bf += np.bincount(q_key, weights=is_flat, minlength=n_bins)
            bv += np.bincount(q_key, weights=is_vein, minlength=n_bins)
            br += np.bincount(q_key, weights=act_rgb[:, 0] * w_px, minlength=n_bins)
            bg += np.bincount(q_key, weights=act_rgb[:, 1] * w_px, minlength=n_bins)
            bb += np.bincount(q_key, weights=act_rgb[:, 2] * w_px, minlength=n_bins)
            del act_rgb, q_key, w_px, is_flat, is_vein, is_aa, v_range, v_stroke

        vis_strip = visible_mask[y0:y1]
        if np.any(vis_strip):
            vis_rgb = rgb[y0:y1][vis_strip]
            vq_key = (
                ((vis_rgb[:, 0].astype(np.uint16) >> 3) << 10)
                | ((vis_rgb[:, 1].astype(np.uint16) >> 3) << 5)
                | (vis_rgb[:, 2].astype(np.uint16) >> 3)
            )
            vis_bc += np.bincount(vq_key, minlength=n_bins)
            vr += np.bincount(vq_key, weights=vis_rgb[:, 0], minlength=n_bins)
            vg += np.bincount(vq_key, weights=vis_rgb[:, 1], minlength=n_bins)
            vb += np.bincount(vq_key, weights=vis_rgb[:, 2], minlength=n_bins)
            del vis_rgb, vq_key

    nz = bc > 0
    denom_bw = np.maximum(bw[nz], 1e-6)
    work_rgb = np.clip(
        np.rint(
            np.stack([br[nz] / denom_bw, bg[nz] / denom_bw, bb[nz] / denom_bw], axis=1)
        ),
        0,
        255,
    ).astype(np.uint8)
    work_w = bw[nz]
    work_counts = bc[nz]
    work_pure = bf[nz] + bv[nz]

    vnz = vis_bc > 0
    v_den = np.maximum(vis_bc[vnz], 1.0)
    all_uniq_rgb = np.clip(
        np.rint(np.stack([vr[vnz] / v_den, vg[vnz] / v_den, vb[vnz] / v_den], axis=1)),
        0,
        255,
    ).astype(np.uint8)
    all_counts = vis_bc[vnz]
    return work_rgb, work_w, work_counts, work_pure, all_uniq_rgb, all_counts


def estimate_perceptual_target_count(
    unique_rgb: NDArray[np.uint8],
    counts: NDArray[np.int64],
    *,
    min_colours: int = 8,
    max_colours: int = 32,
) -> int:
    """
    Estimate perceptual plate budget for complex multi-colour artworks without hitting
    arbitrary low limits, adapting smoothly from spot motifs up to rich florals/gradients.
    """
    n_uniq = len(unique_rgb)
    if n_uniq <= max_colours:
        return max(1, n_uniq)
    raw_est = round(math.sqrt(float(n_uniq)) * 0.45)
    return max(min_colours, min(max_colours, raw_est))


def extract_structure_aware_palette(
    rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    *,
    target_colour_count: int,
    locked_colours: list[tuple[int, int, int]] | None = None,
    foreground_mask: NDArray[np.bool_] | None = None,
    region_provider: RegionGuidanceProvider | None = None,
) -> list[tuple[tuple[int, int, int], int]]:
    """
    Structure-aware deterministic palette extractor in CIE L*a*b* / CIEDE2000.

    Combines full-resolution flat-interior purity, multi-scale BlackHat/TopHat thin-vein
    protection, optional structural/AI region seeds, balanced seeding without dark/neutral
    starvation, weighted Lloyd convergence, density-mode snapping, and residual peak reclaim.
    """
    if target_colour_count < 1:
        raise ValueError("target_colour_count must be >= 1.")

    active_mask = visible_mask & foreground_mask if foreground_mask is not None else visible_mask
    if not np.any(active_mask):
        active_mask = visible_mask
    if not np.any(active_mask):
        return []

    dedup_locked: list[tuple[int, int, int]] = []
    seen_locked: set[tuple[int, int, int]] = set()
    for c in locked_colours or []:
        norm = (int(c[0]), int(c[1]), int(c[2]))
        if norm not in seen_locked:
            seen_locked.add(norm)
            dedup_locked.append(norm)
    if len(dedup_locked) > target_colour_count:
        raise ValueError(
            f"target_colour_count ({target_colour_count}) cannot be less than "
            f"locked colour count ({len(dedup_locked)})."
        )

    if int(rgb.shape[0] * rgb.shape[1]) > 1_500_000:
        # Check cleanly in 2 MiB bitset whether this multi-megapixel raster already fits within
        # target_colour_count (rare vector spot prints), otherwise use tiled 5-bit binning.
        seen_bits = np.zeros(1 << 24, dtype=np.bool_)
        h_img = int(rgb.shape[0])
        for y0 in range(0, h_img, 1024):
            y1 = min(h_img, y0 + 1024)
            v_sl = visible_mask[y0:y1]
            if np.any(v_sl):
                sub_rgb = rgb[y0:y1][v_sl]
                p_sub = _pack_rgb(sub_rgb)
                seen_bits[p_sub] = True
                del sub_rgb, p_sub
        exact_cnt = int(np.count_nonzero(seen_bits))
        if exact_cnt <= (target_colour_count - len(dedup_locked)) and not dedup_locked:
            exact_packed = np.flatnonzero(seen_bits).astype(np.uint32)
            del seen_bits
            ex_counts = np.zeros(exact_packed.shape[0], dtype=np.int64)
            for y0 in range(0, h_img, 1024):
                y1 = min(h_img, y0 + 1024)
                v_sl = visible_mask[y0:y1]
                if np.any(v_sl):
                    p_sub = _pack_rgb(rgb[y0:y1][v_sl])
                    idx_sub = np.searchsorted(exact_packed, p_sub)
                    ex_counts += np.bincount(idx_sub, minlength=exact_packed.shape[0])
                    del p_sub, idx_sub
            order_u = np.lexsort((exact_packed, -ex_counts))
            return [
                (
                    (
                        int((exact_packed[i] >> 16) & 0xFF),
                        int((exact_packed[i] >> 8) & 0xFF),
                        int(exact_packed[i] & 0xFF),
                    ),
                    int(ex_counts[i]),
                )
                for i in order_u
            ]
        del seen_bits
        work_rgb, work_w, work_counts, work_pure, all_uniq_rgb, all_counts = (
            _extract_structure_bins_tiled(
                rgb,
                visible_mask,
                active_mask,
                region_provider=region_provider,
            )
        )
    else:
        vis_rgb_all = rgb[visible_mask]
        vis_packed_all = _pack_rgb(vis_rgb_all)
        del vis_rgb_all
        all_uniq_packed, all_counts_i = np.unique(vis_packed_all, return_counts=True)
        del vis_packed_all
        all_counts = all_counts_i.astype(np.float64)
        all_uniq_rgb = np.stack(
            [
                ((all_uniq_packed >> 16) & 0xFF).astype(np.uint8),
                ((all_uniq_packed >> 8) & 0xFF).astype(np.uint8),
                (all_uniq_packed & 0xFF).astype(np.uint8),
            ],
            axis=1,
        )

        if len(all_uniq_rgb) <= (target_colour_count - len(dedup_locked)) and not dedup_locked:
            order_u = np.lexsort((all_uniq_packed, -all_counts_i))
            return [
                (
                    (int(all_uniq_rgb[i, 0]), int(all_uniq_rgb[i, 1]), int(all_uniq_rgb[i, 2])),
                    int(all_counts_i[i]),
                )
                for i in order_u
            ]
        del all_uniq_packed, all_counts_i

        act_rgb = rgb[active_mask]
        local_range, thin_stroke = compute_fullres_structure_maps(rgb, active_mask)
        v_range = local_range[active_mask]
        v_stroke = thin_stroke[active_mask]
        del local_range, thin_stroke

        is_flat = v_range <= 4.0
        is_vein = (~is_flat) & (v_stroke >= 14.0)
        is_aa = (v_range > 10.0) & (~is_vein)
        del v_range, v_stroke

        w_px = np.ones(len(act_rgb), dtype=np.float32)
        w_px[is_flat] = 2.6
        w_px[is_vein] = 5.5
        w_px[is_aa] = 0.08
        del is_aa

        if region_provider is not None and type(region_provider) is not StructuralRegionProvider:
            reg_map = region_provider.segment_regions(rgb, active_mask)
            reg_vis = reg_map[active_mask]
            del reg_map
            if reg_vis.size > 0 and int(np.max(reg_vis)) > 0:
                # Slightly boost pixels sitting inside coherent segmented regions
                w_px = np.where(reg_vis >= 0, w_px * 1.15, w_px)
            del reg_vis

        packed = _pack_rgb(act_rgb)
        del act_rgb
        uniq_packed, inv, counts = np.unique(packed, return_inverse=True, return_counts=True)
        del packed
        uniq_rgb = np.stack(
            [
                ((uniq_packed >> 16) & 0xFF).astype(np.uint8),
                ((uniq_packed >> 8) & 0xFF).astype(np.uint8),
                (uniq_packed & 0xFF).astype(np.uint8),
            ],
            axis=1,
        )
        del uniq_packed
        w_sum = np.bincount(inv, weights=w_px, minlength=len(uniq_rgb)).astype(np.float64)
        del w_px
        flat_counts = np.bincount(
            inv, weights=is_flat.astype(np.float64), minlength=len(uniq_rgb)
        )
        vein_counts = np.bincount(
            inv, weights=is_vein.astype(np.float64), minlength=len(uniq_rgb)
        )
        del inv, is_flat, is_vein

        if len(uniq_rgb) > 4096:
            q_rgb = (uniq_rgb >> 3).astype(np.uint32)
            q_key = (q_rgb[:, 0] << 10) | (q_rgb[:, 1] << 5) | q_rgb[:, 2]
            del q_rgb
            _, q_inv = np.unique(q_key, return_inverse=True)
            del q_key
            n_q = int(q_inv.max()) + 1
            bc = np.bincount(q_inv, weights=counts, minlength=n_q)
            bw = np.bincount(q_inv, weights=w_sum, minlength=n_q)
            bf = np.bincount(q_inv, weights=flat_counts, minlength=n_q)
            bv = np.bincount(q_inv, weights=vein_counts, minlength=n_q)
            denom_bw = np.maximum(bw, 1e-6)
            br = np.bincount(q_inv, weights=uniq_rgb[:, 0] * w_sum, minlength=n_q) / denom_bw
            bg = np.bincount(q_inv, weights=uniq_rgb[:, 1] * w_sum, minlength=n_q) / denom_bw
            bb = np.bincount(q_inv, weights=uniq_rgb[:, 2] * w_sum, minlength=n_q) / denom_bw
            work_rgb = np.clip(np.rint(np.stack([br, bg, bb], axis=1)), 0, 255).astype(np.uint8)
            work_w, work_counts, work_pure = bw, bc, bf + bv
            del q_inv, uniq_rgb, counts, w_sum, flat_counts, vein_counts
        else:
            work_rgb = uniq_rgb
            work_w, work_counts, work_pure = (
                w_sum,
                counts.astype(np.float64),
                flat_counts + vein_counts,
            )

    work_packed = _pack_rgb(work_rgb)
    order = np.lexsort((work_packed, -work_w))
    work_rgb = work_rgb[order]
    work_w = work_w[order]
    work_counts = work_counts[order]
    work_pure = work_pure[order]
    work_lab = srgb_to_lab(work_rgb)

    total_px = float(np.sum(work_counts)) or 1.0
    purity = work_pure / np.maximum(work_counts, 1.0)
    seed_mask = (purity >= 0.25) | (work_counts >= 0.008 * total_px)
    if int(np.count_nonzero(seed_mask)) < target_colour_count:
        seed_mask = np.ones(len(work_lab), dtype=np.bool_)

    seed_lab = work_lab[seed_mask]
    seed_w = work_w[seed_mask]
    s_chroma = np.hypot(seed_lab[:, 1], seed_lab[:, 2])
    seed_score_w = np.power(np.maximum(seed_w, 1.0), 0.35) * (1.0 + 0.045 * s_chroma)

    centroids: list[NDArray[np.float64]] = []
    if dedup_locked:
        locked_lab = srgb_to_lab(np.array(dedup_locked, dtype=np.uint8))
        for row_l in locked_lab:
            centroids.append(row_l.copy())
        diffs0 = seed_lab[:, None, :] - locked_lab[None, :, :]
        min_d2 = np.min(np.sum(diffs0 * diffs0, axis=2), axis=1)
    else:
        centroids.append(seed_lab[0].copy())
        diffs0 = seed_lab - centroids[0][None, :]
        min_d2 = np.sum(diffs0 * diffs0, axis=1)

    while len(centroids) < min(target_colour_count, len(seed_lab) + len(dedup_locked)):
        if seed_lab.shape[0] == 0:
            break
        idx = int(np.argmax(min_d2 * seed_score_w))
        if float(min_d2[idx]) <= 0.0 and len(centroids) >= len(dedup_locked) + 1:
            break
        c_new = seed_lab[idx].copy()
        centroids.append(c_new)
        nd = seed_lab - c_new[None, :]
        min_d2 = np.minimum(min_d2, np.sum(nd * nd, axis=1))

    cent_arr = np.vstack(centroids)
    n_locked = len(dedup_locked)

    train_w = np.power(np.maximum(work_w, 0.1), 0.72) * np.where(purity >= 0.20, 2.0, 0.35)
    for _ in range(18):
        diffs_k = work_lab[:, None, :] - cent_arr[None, :, :]
        assign = np.argmin(np.sum(diffs_k * diffs_k, axis=2), axis=1)
        changed = False
        for k_i in range(n_locked, len(cent_arr)):
            m = assign == k_i
            if np.any(m):
                wk = train_w[m]
                denom = float(np.sum(wk))
                if denom > 0.0:
                    nxt = np.sum(work_lab[m] * wk[:, None], axis=0) / denom
                    if float(np.sum((nxt - cent_arr[k_i]) ** 2)) > 0.02:
                        cent_arr[k_i] = nxt
                        changed = True
        if not changed:
            break

    final_rgbs: list[tuple[int, int, int]] = list(dedup_locked)
    diffs_f = work_lab[:, None, :] - cent_arr[None, :, :]
    assign_f = np.argmin(np.sum(diffs_f * diffs_f, axis=2), axis=1)
    cent_u8 = lab_to_srgb_u8(cent_arr)
    for k_i in range(n_locked, len(cent_arr)):
        m = assign_f == k_i
        if np.any(m):
            m_pure = work_pure[m]
            m_cnt = work_counts[m]
            m_rgb = work_rgb[m]
            tot_m = float(np.sum(m_cnt))
            best_p = int(np.argmax(m_pure * 2.0 + m_cnt * 0.2))
            if m_pure[best_p] >= max(8.0, 0.18 * tot_m):
                r, g, b = m_rgb[best_p]
                final_rgbs.append((int(r), int(g), int(b)))
                continue
        final_rgbs.append((int(cent_u8[k_i, 0]), int(cent_u8[k_i, 1]), int(cent_u8[k_i, 2])))

    # Residual error reclaim: recover dropped fine veins / rare accents (>11 DE00)
    if len(final_rgbs) > n_locked + 1:
        pal_u8_chk = np.array(final_rgbs, dtype=np.uint8)
        pal_lab_chk = srgb_to_lab(pal_u8_chk)
        _, cur_de_arr = fast_ciede2000_top_k(work_lab, pal_lab_chk, top_k=1)
        cur_de = cur_de_arr[:, 0]
        reclaim_candidates = (work_pure >= 10.0) & (cur_de >= 11.0)
        if np.any(reclaim_candidates):
            r_scores = np.where(
                reclaim_candidates,
                cur_de * np.power(np.maximum(work_pure, 1.0), 0.35),
                0.0,
            )
            de_mat = ciede2000_distance_matrix(pal_lab_chk, pal_lab_chk)
            np.fill_diagonal(de_mat, 999.0)
            nn_de = np.min(de_mat, axis=1)
            unlocked_nn = nn_de[n_locked:]
            if len(unlocked_nn) > 0 and float(np.min(unlocked_nn)) < 4.5:
                sac_idx = n_locked + int(np.argmin(unlocked_nn))
                best_rec = int(np.argmax(r_scores))
                r, g, b = work_rgb[best_rec]
                cand_rec = (int(r), int(g), int(b))
                if cand_rec not in final_rgbs:
                    final_rgbs[sac_idx] = cand_rec

    dedup: list[tuple[int, int, int]] = []
    seen_out: set[tuple[int, int, int]] = set()
    for c in final_rgbs:
        if c not in seen_out:
            seen_out.add(c)
            dedup.append(c)

    # Backfill if exact dedup dropped any slot and distinct source colours remain
    target_cap = min(target_colour_count, len(all_uniq_rgb))
    if len(dedup) < target_cap:
        for i_u in np.argsort(-all_counts):
            cand_u = (
                int(all_uniq_rgb[i_u, 0]),
                int(all_uniq_rgb[i_u, 1]),
                int(all_uniq_rgb[i_u, 2]),
            )
            if cand_u not in seen_out:
                seen_out.add(cand_u)
                dedup.append(cand_u)
                if len(dedup) >= target_cap:
                    break

    if not dedup:
        return []

    final_u8 = np.array(dedup, dtype=np.uint8)
    final_lab = srgb_to_lab(final_u8)
    if len(all_uniq_rgb) > 65_536:
        mq_rgb = (all_uniq_rgb >> 3).astype(np.uint32)
        mq_key = (mq_rgb[:, 0] << 10) | (mq_rgb[:, 1] << 5) | mq_rgb[:, 2]
        del mq_rgb
        _, mq_inv = np.unique(mq_key, return_inverse=True)
        del mq_key
        n_mq = int(mq_inv.max()) + 1
        mass_cnt = np.bincount(mq_inv, weights=all_counts, minlength=n_mq)
        den_mc = np.maximum(mass_cnt, 1.0)
        mr = np.bincount(mq_inv, weights=all_uniq_rgb[:, 0] * all_counts, minlength=n_mq) / den_mc
        mg = np.bincount(mq_inv, weights=all_uniq_rgb[:, 1] * all_counts, minlength=n_mq) / den_mc
        mb = np.bincount(mq_inv, weights=all_uniq_rgb[:, 2] * all_counts, minlength=n_mq) / den_mc
        mass_rgb = np.clip(np.rint(np.stack([mr, mg, mb], axis=1)), 0, 255).astype(np.uint8)
        del mq_inv, mr, mg, mb, den_mc
        mass_lab = srgb_to_lab(mass_rgb)
        nn_idx, _ = fast_ciede2000_top_k(mass_lab, final_lab, top_k=1)
        pixel_mass = np.bincount(nn_idx[:, 0], weights=mass_cnt, minlength=len(dedup))
        del mass_rgb, mass_lab, mass_cnt, nn_idx
    else:
        all_uniq_lab = srgb_to_lab(all_uniq_rgb)
        nn_idx, _ = fast_ciede2000_top_k(all_uniq_lab, final_lab, top_k=1)
        pixel_mass = np.bincount(nn_idx[:, 0], weights=all_counts, minlength=len(dedup))

    # Keep locked colours in place; sort unlocked descending by pixel coverage for layer order.
    locked_items = [(dedup[i], int(pixel_mass[i])) for i in range(min(n_locked, len(dedup)))]
    unlocked_indices = sorted(
        range(n_locked, len(dedup)),
        key=lambda i: (-int(pixel_mass[i]), dedup[i]),
    )
    unlocked_items = [(dedup[i], int(pixel_mass[i])) for i in unlocked_indices]
    return locked_items + unlocked_items


def _assign_chunks_lab(
    unique_lab: NDArray[np.float64],
    centroids_lab: NDArray[np.float64],
    chunk_size: int = 16384,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Assign each colour to nearest centroid in CIE L*a*b* Delta-E^2 (ties break lowest index)."""
    n_colors = unique_lab.shape[0]
    assignments = np.empty(n_colors, dtype=np.int64)
    min_dists = np.empty(n_colors, dtype=np.float64)
    for start in range(0, n_colors, chunk_size):
        end = min(start + chunk_size, n_colors)
        block = unique_lab[start:end]
        diffs = block[:, None, :] - centroids_lab[None, :, :]
        dist_sq = (diffs * diffs).sum(axis=2)
        assignments[start:end] = np.argmin(dist_sq, axis=1)
        min_dists[start:end] = np.min(dist_sq, axis=1)
    return assignments, min_dists


def extract_slic_region_colours(
    proxy_rgb: NDArray[np.uint8],
    proxy_alpha: NDArray[np.uint8] | None = None,
    *,
    ignore_transparent: bool = True,
    alpha_threshold: int = 128,
    proxy_mask: NDArray[np.bool_] | None = None,
) -> tuple[NDArray[np.float64], NDArray[np.float64]] | None:
    """
    Denoise texture speckle cleanly on alpha-sanitized RGB via bilateral filtering and extract
    spatial-saliency-weighted SLIC superpixels so logos, collars, stripes, and accents keep strong
    representation alongside neutral stone/cloth grounds without transparent RGB bleeding.
    """
    h, w = proxy_rgb.shape[:2]
    if h < 24 or w < 24:
        return None

    visible = (
        proxy_alpha >= alpha_threshold
        if (proxy_alpha is not None and ignore_transparent)
        else np.ones((h, w), dtype=np.bool_)
    )
    if proxy_mask is not None:
        visible = visible & proxy_mask
    vis_labels_count = int(np.count_nonzero(visible))
    if vis_labels_count == 0:
        return None

    clean_proxy_rgb = sanitize_transparent_rgb(proxy_rgb, visible)
    smoothed = np.asarray(
        cv2.bilateralFilter(clean_proxy_rgb, d=7, sigmaColor=24, sigmaSpace=24),
        dtype=np.uint8,
    )
    n_segments = max(64, min(600, (h * w) // 160))
    labels = slic(
        smoothed,
        n_segments=n_segments,
        compactness=12.0,
        sigma=0.5,
        start_label=0,
        channel_axis=-1,
    )

    vis_labels = labels[visible]
    gray_f = cv2.cvtColor(smoothed, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray_f, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray_f, cv2.CV_32F, 0, 1, ksize=3)
    edge_mag = np.hypot(gx, gy)
    interior_w = np.where(edge_mag <= 18.0, 1.0, 0.22).astype(np.float64)

    smoothed_lab = srgb_to_lab(smoothed.reshape(-1, 3)).reshape(h, w, 3)
    sigma_spatial = max(8.0, min(h, w) * 0.08)
    local_bg_lab = cv2.GaussianBlur(
        smoothed_lab.astype(np.float32),
        (0, 0),
        sigmaX=sigma_spatial,
        sigmaY=sigma_spatial,
    ).astype(np.float64)

    vis_rgb = smoothed[visible]
    vis_interior = interior_w[visible]
    vis_bg_lab = local_bg_lab[visible]

    unique_labels, inverse, region_counts = np.unique(
        vis_labels, return_inverse=True, return_counts=True
    )
    n_reg = len(unique_labels)
    if n_reg == 0:
        return None

    cnt_f = region_counts.astype(np.float64)
    w_sum = np.maximum(
        np.bincount(inverse, weights=vis_interior, minlength=n_reg), 1e-6
    )
    r_mean = (
        np.bincount(
            inverse,
            weights=vis_rgb[:, 0].astype(np.float64) * vis_interior,
            minlength=n_reg,
        )
        / w_sum
    )
    g_mean = (
        np.bincount(
            inverse,
            weights=vis_rgb[:, 1].astype(np.float64) * vis_interior,
            minlength=n_reg,
        )
        / w_sum
    )
    b_mean = (
        np.bincount(
            inverse,
            weights=vis_rgb[:, 2].astype(np.float64) * vis_interior,
            minlength=n_reg,
        )
        / w_sum
    )

    reg_rgb_u8 = np.asarray(
        np.clip(np.rint(np.stack([r_mean, g_mean, b_mean], axis=1)), 0, 255),
        dtype=np.uint8,
    )
    reg_lab = srgb_to_lab(reg_rgb_u8)

    bg_l = np.bincount(inverse, weights=vis_bg_lab[:, 0], minlength=n_reg) / cnt_f
    bg_a = np.bincount(inverse, weights=vis_bg_lab[:, 1], minlength=n_reg) / cnt_f
    bg_b = np.bincount(inverse, weights=vis_bg_lab[:, 2], minlength=n_reg) / cnt_f
    bg_lab = np.stack([bg_l, bg_a, bg_b], axis=1)

    local_contrast = np.linalg.norm(reg_lab - bg_lab, axis=1)
    reg_chroma = np.hypot(reg_lab[:, 1], reg_lab[:, 2])
    total_vis = max(1.0, float(vis_labels.size))
    reg_share = cnt_f / total_vis

    saliency_mult = np.ones(n_reg, dtype=np.float64)
    coherent_motif = (
        (cnt_f >= max(6.0, 0.0008 * total_vis))
        & (reg_share <= 0.14)
        & (
            (local_contrast >= 12.0)
            | (reg_chroma >= 14.0)
            | ((reg_lab[:, 0] >= 86.0) & (local_contrast >= 9.0))
            | ((reg_lab[:, 0] <= 18.0) & (local_contrast >= 10.0))
        )
    )
    saliency_mult = np.where(
        coherent_motif,
        np.minimum(7.0, 2.5 + local_contrast / 13.0),
        saliency_mult,
    )
    saliency_mult = np.where(cnt_f < 4.0, 0.25, saliency_mult)

    return reg_lab, cnt_f * saliency_mult


def _build_weighted_work_bins(
    colors_u8: NDArray[np.uint8],
    weights_sorted: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Compress large histograms (>8k colours) into exact area-weighted perceptual micro-bins."""
    if len(colors_u8) <= _DIRECT_EXACT_THRESHOLD:
        packed_small = _pack_rgb(colors_u8)
        order_small = np.lexsort((packed_small, -weights_sorted))
        return srgb_to_lab(colors_u8[order_small]), weights_sorted[order_small]

    shift = 2
    bits = 6
    keys = (
        ((colors_u8[:, 0].astype(np.uint32) >> shift) << (2 * bits))
        | ((colors_u8[:, 1].astype(np.uint32) >> shift) << bits)
        | (colors_u8[:, 2].astype(np.uint32) >> shift)
    )
    unique_keys, inverse = np.unique(keys, return_inverse=True)

    if len(unique_keys) > _MAX_FINE_BINS:
        shift = 3
        bits = 5
        keys = (
            ((colors_u8[:, 0].astype(np.uint32) >> shift) << (2 * bits))
            | ((colors_u8[:, 1].astype(np.uint32) >> shift) << bits)
            | (colors_u8[:, 2].astype(np.uint32) >> shift)
        )
        unique_keys, inverse = np.unique(keys, return_inverse=True)

    n_bins = len(unique_keys)
    bin_weights = np.bincount(inverse, weights=weights_sorted, minlength=n_bins).astype(
        np.float64
    )
    safe_weights = np.maximum(bin_weights, 1e-9)

    r_sum = np.bincount(
        inverse,
        weights=colors_u8[:, 0].astype(np.float64) * weights_sorted,
        minlength=n_bins,
    )
    g_sum = np.bincount(
        inverse,
        weights=colors_u8[:, 1].astype(np.float64) * weights_sorted,
        minlength=n_bins,
    )
    b_sum = np.bincount(
        inverse,
        weights=colors_u8[:, 2].astype(np.float64) * weights_sorted,
        minlength=n_bins,
    )
    mean_rgb_u8 = np.asarray(
        np.clip(
            np.rint(
                np.stack(
                    [r_sum / safe_weights, g_sum / safe_weights, b_sum / safe_weights],
                    1,
                )
            ),
            0,
            255,
        ),
        dtype=np.uint8,
    )
    packed_bins = _pack_rgb(mean_rgb_u8)
    bin_order = np.lexsort((packed_bins, -bin_weights))
    return srgb_to_lab(mean_rgb_u8[bin_order]), bin_weights[bin_order]


def estimate_optimal_ink_count(
    colors_u8: NDArray[np.uint8],
    counts_sorted: NDArray[np.int64],
    quality_weights: NDArray[np.float64],
    *,
    strategy: Literal["spot_graphic", "photographic"],
    min_colours: int = 2,
    max_colours: int = 16,
    locked_count: int = 0,
) -> int:
    """
    Estimate the intrinsic print/spot ink count deterministically using CIE L*a*b* + CIEDE2000.

    In `spot_graphic` mode, inspects flat interior quality peaks so anti-aliased graphics with
    thousands of transition pixels settle cleanly on their true solid inks.
    """
    if strategy == "spot_graphic":
        purity = quality_weights / np.maximum(counts_sorted.astype(np.float64), 1.0)
        pure_mask = purity >= 1.35
        if int(np.count_nonzero(pure_mask)) >= 2:
            work_rgb = colors_u8[pure_mask]
            work_q = quality_weights[pure_mask]
        else:
            work_rgb = colors_u8
            work_q = quality_weights
    else:
        work_rgb = colors_u8
        work_q = quality_weights

    work_lab, work_weights = _build_weighted_work_bins(work_rgb, work_q)
    total_w = float(work_weights.sum())
    if total_w <= 0.0 or len(work_lab) <= 1:
        return max(min_colours, locked_count, 2)

    de_gap = 10.5 if strategy == "spot_graphic" else 14.0
    major_share = 0.0025 if strategy == "spot_graphic" else 0.0075
    accent_share = 0.0003 if strategy == "spot_graphic" else 0.0015

    discovery_weights = (
        np.power(np.maximum(work_weights, 1e-6), 0.72)
        if strategy == "spot_graphic"
        else work_weights
    )
    disc_total = float(discovery_weights.sum()) or 1.0
    candidate_limit = min(len(work_lab), 1200)
    cand_lab = work_lab[:candidate_limit]
    cand_w = discovery_weights[:candidate_limit]
    cand_chroma = np.hypot(cand_lab[:, 1], cand_lab[:, 2])

    peaks: list[NDArray[np.float64]] = [cand_lab[0]]
    for idx in range(1, candidate_limit):
        if len(peaks) >= max_colours:
            break
        share = float(cand_w[idx]) / disc_total
        is_distinct_accent = cand_chroma[idx] >= 12.0 and share >= accent_share
        if share < major_share and not is_distinct_accent:
            continue
        existing = np.vstack(peaks)
        min_de = float(
            np.min(ciede2000_distance_matrix(cand_lab[idx : idx + 1], existing))
        )
        min_needed = de_gap + (
            4.5 if cand_chroma[idx] < _NEUTRAL_CHROMA_CUTOFF else 0.0
        )
        if min_de >= min_needed:
            peaks.append(cand_lab[idx])

    estimated = max(min_colours, locked_count, len(peaks))
    if strategy == "photographic":
        estimated = max(estimated, min(max_colours, 6))
    return min(max_colours, estimated)


def _neutral_merge_threshold(k_total: int) -> float:
    if k_total <= 8:
        return 7.5
    if k_total <= 12:
        return 5.8
    return 4.0


def _chromatic_merge_threshold(k_total: int) -> float:
    if k_total <= 8:
        return 4.5
    if k_total <= 12:
        return 3.4
    return 2.6


def _seed_diverse_centroids_lab(
    seed_lab: NDArray[np.float64],
    seed_weights: NDArray[np.float64],
    *,
    target_colour_count: int,
    locked_lab: NDArray[np.float64] | None,
) -> NDArray[np.float64]:
    """
    Chroma-diverse farthest-point seeding in CIE L*a*b*.

    Balances dominant backdrop area against vivid chroma, bright highlights (`L* >= 86`), and
    dark-ink saturation ratio (`C / max(L*, 12)`) without starving essential lights or darks.
    """
    chroma = np.hypot(seed_lab[:, 1], seed_lab[:, 2])
    is_dark = seed_lab[:, 0] < _DARK_LUMA_CUTOFF
    dark_sat_ratio = np.where(
        is_dark,
        np.minimum(chroma / np.maximum(seed_lab[:, 0], 12.0), 2.2),
        0.0,
    )
    highlight_accent_boost = np.where(
        seed_lab[:, 0] >= 86.0,
        np.where(chroma >= 10.0, 0.70, 0.45),
        np.where((seed_lab[:, 0] >= 75.0) & (chroma >= 10.0), 0.40, 0.0),
    )
    total_w = float(seed_weights.sum())
    chromatic_w = float(seed_weights[chroma >= _NEUTRAL_CHROMA_CUTOFF].sum())
    has_chromatic_signal = total_w > 0 and (chromatic_w / total_w) >= 0.004

    area_factor = (
        np.power(np.maximum(seed_weights, 1.0), 0.30)
        if (has_chromatic_signal and target_colour_count >= 5)
        else np.sqrt(np.maximum(seed_weights, 1.0))
    )
    chroma_factor = 1.0 + (
        (0.085 if (has_chromatic_signal and target_colour_count >= 5) else 0.025)
        * chroma
        + (
            0.48 * dark_sat_ratio + highlight_accent_boost
            if has_chromatic_signal
            else highlight_accent_boost * 0.5
        )
    )
    tempered_weight = area_factor * chroma_factor

    def _effective_dist_sq(
        pts_lab: NDArray[np.float64], ref_lab: NDArray[np.float64]
    ) -> NDArray[np.float64]:
        diff = pts_lab - ref_lab[None, :]
        sq = (diff * diff).sum(axis=1)
        if float(ref_lab[0]) < _DARK_LUMA_CUTOFF:
            both_dark = (pts_lab[:, 0] < _DARK_LUMA_CUTOFF) & (
                np.hypot(pts_lab[:, 1], pts_lab[:, 2]) >= 6.0
            )
            ab_diff_sq = diff[:, 1] * diff[:, 1] + diff[:, 2] * diff[:, 2]
            sq = np.where(both_dark, sq + 1.35 * ab_diff_sq, sq)
        return sq

    centroids_list: list[NDArray[np.float64]] = []
    if locked_lab is not None and len(locked_lab) > 0:
        centroids_list = [locked_lab[i].copy() for i in range(len(locked_lab))]
        min_dist_sq = _effective_dist_sq(seed_lab, centroids_list[0])
        for locked_row in centroids_list[1:]:
            min_dist_sq = np.minimum(
                min_dist_sq, _effective_dist_sq(seed_lab, locked_row)
            )
    else:
        first_lab = seed_lab[0].copy()
        centroids_list.append(first_lab)
        min_dist_sq = _effective_dist_sq(seed_lab, first_lab)

    max_unique = min(
        target_colour_count,
        len(seed_lab) + (len(locked_lab) if locked_lab is not None else 0),
    )
    is_neutral = chroma < _NEUTRAL_CHROMA_CUTOFF
    is_chromatic = ~is_neutral
    hue_angles = np.mod(np.degrees(np.arctan2(seed_lab[:, 2], seed_lab[:, 1])), 360.0)
    seed_hue_bins = np.floor(hue_angles / 45.0).astype(np.int32) % 8

    while len(centroids_list) < max_unique:
        scores = min_dist_sq * tempered_weight
        chosen_neutrals = [
            c
            for c in centroids_list
            if math.hypot(float(c[1]), float(c[2])) < _NEUTRAL_CHROMA_CUTOFF
        ]
        if chosen_neutrals:
            scores = scores.copy()
            neutral_arr = np.vstack(chosen_neutrals)
            n_candidates = seed_lab[is_neutral]
            if len(n_candidates) > 0:
                n_diffs = n_candidates[:, None, :] - neutral_arr[None, :, :]
                n_dist_sq = np.min((n_diffs * n_diffs).sum(axis=2), axis=1)
                too_close = n_dist_sq < _NEUTRAL_SEED_MIN_DE_SQ
                is_extreme = (n_candidates[:, 0] >= 88.0) | (n_candidates[:, 0] <= 16.0)
                far_factor = np.where(is_extreme, 0.80, 0.45)
                neutral_penalty = np.where(too_close, 0.03, far_factor)
                scores[is_neutral] *= neutral_penalty

        if has_chromatic_signal and target_colour_count >= 5:
            scores = scores.copy()
            hue_counts: dict[int, int] = {}
            for c in centroids_list:
                if math.hypot(float(c[1]), float(c[2])) >= _NEUTRAL_CHROMA_CUTOFF:
                    hb = (
                        math.floor(
                            (math.degrees(math.atan2(float(c[2]), float(c[1]))) % 360.0)
                            / 45.0
                        )
                        % 8
                    )
                    hue_counts[hb] = hue_counts.get(hb, 0) + 1
            for hb, cnt in hue_counts.items():
                factor = 0.22 if cnt == 1 else (0.06 ** (cnt - 1)) * 0.22
                scores[is_chromatic & (seed_hue_bins == hb)] *= factor

        max_score = float(np.max(scores))
        if max_score <= 0.0:
            break
        next_idx = int(np.argmax(scores))
        chosen = seed_lab[next_idx].copy()
        centroids_list.append(chosen)
        min_dist_sq = np.minimum(min_dist_sq, _effective_dist_sq(seed_lab, chosen))

    return np.vstack(centroids_list)


def _run_lloyd_iterations(
    work_lab: NDArray[np.float64],
    work_weights: NDArray[np.float64],
    tempered_weight: NDArray[np.float64],
    centroids_lab: NDArray[np.float64],
    *,
    n_locked: int,
    max_iterations: int,
    protected_indices: set[int] | None = None,
) -> None:
    """In-place deterministic area & chroma-balanced CIE L*a*b* Lloyd refinement."""
    k_total = centroids_lab.shape[0]
    prev_assignments: NDArray[np.int64] | None = None
    chroma = np.hypot(work_lab[:, 1], work_lab[:, 2])
    total_w = float(work_weights.sum())
    has_chromatic = (
        total_w > 0
        and (float(work_weights[chroma >= _NEUTRAL_CHROMA_CUTOFF].sum()) / total_w)
        >= 0.004
    )
    chroma_fit_weights = (
        np.power(np.maximum(work_weights, 1.0), 0.50) * (1.0 + 0.075 * chroma)
        if (has_chromatic and k_total >= 5)
        else work_weights
    )
    skip = protected_indices or set()

    for _ in range(max_iterations):
        assignments, min_dists = _assign_chunks_lab(work_lab, centroids_lab)
        if prev_assignments is not None and np.array_equal(
            assignments, prev_assignments
        ):
            break
        prev_assignments = assignments.copy()

        for cluster_idx in range(n_locked, k_total):
            if cluster_idx in skip:
                continue
            member_mask = assignments == cluster_idx
            if not np.any(member_mask):
                worst_idx = int(np.argmax(min_dists * tempered_weight))
                centroids_lab[cluster_idx] = work_lab[worst_idx]
                continue
            curr_chroma = float(
                math.hypot(
                    float(centroids_lab[cluster_idx, 1]),
                    float(centroids_lab[cluster_idx, 2]),
                )
            )
            if curr_chroma < _NEUTRAL_CHROMA_CUTOFF:
                # Keep neutral clusters (black, grey, white) tightly anchored by natural mass
                # and downweight tinted fringes so navy outlines never tint pure black grounds.
                m_chroma = chroma[member_mask]
                member_w = work_weights[member_mask] * np.where(
                    m_chroma < _NEUTRAL_CHROMA_CUTOFF, 1.0, 0.35
                )
                if float(member_w.sum()) <= 0.0:
                    member_w = work_weights[member_mask]
            else:
                member_w = chroma_fit_weights[member_mask]
                if has_chromatic and curr_chroma >= 14.0:
                    m_chroma = chroma[member_mask]
                    sat_w = member_w * np.where(m_chroma >= 10.0, 2.4, 0.25)
                    if float(sat_w.sum()) > 0.0:
                        member_w = sat_w
            w_col = member_w[:, None]
            total_w_cluster = float(w_col.sum())
            if total_w_cluster > 0:
                centroids_lab[cluster_idx] = (
                    work_lab[member_mask] * w_col
                ).sum(axis=0) / total_w_cluster


def _reallocate_ciede2000_near_duplicates(
    work_lab: NDArray[np.float64],
    work_weights: NDArray[np.float64],
    tempered_weight: NDArray[np.float64],
    centroids_lab: NDArray[np.float64],
    *,
    n_locked: int,
    spatial_regions: tuple[NDArray[np.float64], NDArray[np.float64]] | None = None,
) -> set[int]:
    """
    Merge perceptually redundant centroids (including near-duplicate greys/blacks/whites) AND
    recover missed salient motifs/highlights/saturated collars where ΔE00 >= 11.5.

    Returns centroid indices anchored onto recovered salient modes so downstream global Lloyd/snaps
    preserve saturated small regions (like a blue collar or white highlight) cleanly.
    """
    k_total = centroids_lab.shape[0]
    protected_reseeded: set[int] = set()
    if k_total - n_locked <= 1:
        return protected_reseeded

    de_centroids = ciede2000_distance_matrix(centroids_lab, centroids_lab)
    assignments, _ = _assign_chunks_lab(work_lab, centroids_lab)
    cluster_mass = np.bincount(assignments, weights=work_weights, minlength=k_total)
    unlocked_order = sorted(
        range(n_locked, k_total),
        key=lambda idx: (-float(cluster_mass[idx]), idx),
    )

    chroma = np.hypot(work_lab[:, 1], work_lab[:, 2])
    total_w = float(work_weights.sum())
    neutral_merge_limit = _neutral_merge_threshold(k_total)
    chromatic_merge_limit = _chromatic_merge_threshold(k_total)

    kept: list[int] = list(range(n_locked))
    redundant: list[int] = []
    for idx in unlocked_order:
        is_idx_neutral = (
            float(np.hypot(centroids_lab[idx, 1], centroids_lab[idx, 2]))
            < _NEUTRAL_CHROMA_CUTOFF
        )
        matched_dup = False
        for prev in kept:
            is_prev_neutral = (
                float(np.hypot(centroids_lab[prev, 1], centroids_lab[prev, 2]))
                < _NEUTRAL_CHROMA_CUTOFF
            )
            limit = (
                neutral_merge_limit
                if (is_idx_neutral and is_prev_neutral)
                else chromatic_merge_limit
            )
            if de_centroids[idx, prev] < limit:
                matched_dup = True
                break
        if matched_dup:
            redundant.append(idx)
        else:
            kept.append(idx)

    reseeded_any = False
    for slot_idx in redundant:
        active_indices = np.array(kept, dtype=np.int64)
        active_centroids = centroids_lab[active_indices]
        _, active_dist_sq = _assign_chunks_lab(work_lab, active_centroids)
        reclaim_scores = (
            active_dist_sq
            * np.power(np.maximum(work_weights, 1.0), 0.30)
            * (1.0 + 0.08 * chroma)
        )
        best_idx = int(np.argmax(reclaim_scores))
        worst_de = float(
            np.min(
                ciede2000_distance_matrix(
                    work_lab[best_idx : best_idx + 1], active_centroids
                )
            )
        )
        min_reseed = min(_CIEDE2000_RESEED_MIN_ERROR, neutral_merge_limit)
        if worst_de < min_reseed:
            continue
        centroids_lab[slot_idx] = work_lab[best_idx]
        kept.append(slot_idx)
        reseeded_any = True

    if reseeded_any:
        _run_lloyd_iterations(
            work_lab,
            work_weights,
            tempered_weight,
            centroids_lab,
            n_locked=n_locked,
            max_iterations=2,
        )

    if total_w > 0 and k_total - n_locked >= 2:
        if spatial_regions is not None and len(spatial_regions[0]) >= 4:
            reg_lab, reg_w = spatial_regions
            reg_scale = max(1.0, total_w / max(1.0, float(reg_w.sum())))
            probe_lab = np.vstack([reg_lab, work_lab])
            probe_w = np.concatenate([reg_w * reg_scale, work_weights])
        else:
            probe_lab = work_lab
            probe_w = work_weights

        probe_total_w = float(probe_w.sum()) or 1.0
        probe_chroma = np.hypot(probe_lab[:, 1], probe_lab[:, 2])
        is_bright_hl = (probe_lab[:, 0] >= 89.0) & (probe_w >= max(1.0, 0.0005 * probe_total_w))
        coherent_mask = (probe_w >= max(1.0, 0.0008 * probe_total_w)) | is_bright_hl
        if np.any(coherent_mask):
            _, residual_dist_sq = _assign_chunks_lab(probe_lab, centroids_lab)
            cand_scores = np.where(
                coherent_mask,
                residual_dist_sq
                * np.power(np.maximum(probe_w, 1.0), 0.30)
                * (
                    1.0
                    + 0.08 * probe_chroma
                    + np.where(probe_lab[:, 0] >= 89.0, 0.85, 0.0)
                ),
                0.0,
            )
            top_n = min(420, int(np.count_nonzero(cand_scores > 0)))
            if top_n > 0:
                cand_indices = np.argsort(-cand_scores)[:top_n]
                cand_de = ciede2000_distance_matrix(
                    probe_lab[cand_indices], centroids_lab
                )
                min_de_cand = np.min(cand_de, axis=1)

                used_sacrificial: set[int] = set()
                max_reclaims = min(4, max(2, k_total // 2))
                for _ in range(max_reclaims):
                    cand_l = probe_lab[cand_indices, 0]
                    cand_c = probe_chroma[cand_indices]
                    # Bright highlight white (>89) gets distinct boost if brightest slot < 86
                    max_cur_l = float(np.max(centroids_lab[:, 0]))
                    hl_boost = np.where((cand_l >= 89.0) & (max_cur_l < 86.0), 1.30, 1.0)
                    miss_rank = (
                        min_de_cand
                        * hl_boost
                        * np.power(
                            np.maximum(probe_w[cand_indices] / probe_total_w, 1e-6),
                            0.12,
                        )
                        * (1.0 + 0.025 * cand_c)
                    )
                    worst_pos = int(np.argmax(miss_rank))
                    worst_de_val = float(min_de_cand[worst_pos])
                    is_bright_missed = float(cand_l[worst_pos]) >= 89.0 and max_cur_l < 86.0
                    needed_de = 10.8 if is_bright_missed else _RESIDUAL_HIGH_DE2000_THRESHOLD
                    if worst_de_val < needed_de:
                        break
                    target_idx = int(cand_indices[worst_pos])
                    target_l = float(probe_lab[target_idx, 0])
                    target_c = float(probe_chroma[target_idx])

                    curr_assign, _ = _assign_chunks_lab(work_lab, centroids_lab)
                    curr_mass = np.bincount(
                        curr_assign, weights=work_weights, minlength=k_total
                    )
                    de_mat = ciede2000_distance_matrix(centroids_lab, centroids_lab)
                    np.fill_diagonal(de_mat, 999.0)
                    nearest_neighbor_de = np.min(de_mat, axis=1)

                    sac_candidates: list[tuple[float, int]] = []
                    for c_idx in range(n_locked, k_total):
                        if c_idx in used_sacrificial:
                            continue
                        mass_share = float(curr_mass[c_idx]) / total_w
                        nn_de = float(nearest_neighbor_de[c_idx])
                        c_l = float(centroids_lab[c_idx, 0])
                        c_chroma = float(
                            np.hypot(centroids_lab[c_idx, 1], centroids_lab[c_idx, 2])
                        )
                        is_extreme = c_l < 16.0 or c_l > 90.0 or c_chroma > 35.0
                        merge_cost = (0.28 + mass_share) * (nn_de / 16.0) * (
                            1.35 if is_extreme else 1.0
                        )
                        gain_val = (worst_de_val / 15.0) * (
                            1.30
                            if (target_l >= 89.0 or target_l <= 18.0 or target_c >= 22.0)
                            else 1.0
                        )
                        if (
                            nn_de < 15.0
                            or mass_share < 0.08
                            or (
                                c_chroma < _NEUTRAL_CHROMA_CUTOFF
                                and nn_de < 18.5
                                and mass_share < 0.35
                            )
                            or gain_val > merge_cost * 1.15
                        ):
                            sac_candidates.append((merge_cost, c_idx))

                    if not sac_candidates:
                        break
                    sac_candidates.sort(key=lambda item: (item[0], item[1]))
                    sac_idx = sac_candidates[0][1]

                    # Refine locally around the newly recovered salient mode using only
                    # work bins within ΔE76 <= 15 so surrounding grey walls cannot wash it out!
                    target_vec = probe_lab[target_idx : target_idx + 1]
                    local_d_sq = np.sum((work_lab - target_vec) ** 2, axis=1)
                    local_mask = local_d_sq <= 225.0
                    if target_c >= 16.0:
                        local_mask &= chroma >= 12.0
                    if int(np.count_nonzero(local_mask)) >= 1:
                        loc_w = work_weights[local_mask] * np.exp(-local_d_sq[local_mask] / 120.0)
                        w_sum = float(loc_w.sum())
                        if w_sum > 0.0:
                            centroids_lab[sac_idx] = (
                                work_lab[local_mask] * loc_w[:, None]
                            ).sum(axis=0) / w_sum
                        else:
                            centroids_lab[sac_idx] = probe_lab[target_idx]
                    else:
                        centroids_lab[sac_idx] = probe_lab[target_idx]

                    used_sacrificial.add(sac_idx)
                    protected_reseeded.add(sac_idx)
                    extra_de = ciede2000_distance_matrix(
                        probe_lab[cand_indices], centroids_lab[sac_idx : sac_idx + 1]
                    )[:, 0]
                    min_de_cand = np.minimum(min_de_cand, extra_de)

    return protected_reseeded


def quantize_histogram_deterministic(
    unique_colors_u8: NDArray[np.uint8],
    counts: NDArray[np.int64],
    *,
    target_colour_count: int,
    locked_colours: list[tuple[int, int, int]] | None = None,
    quality_weights: NDArray[np.float64] | None = None,
    spatial_regions: tuple[NDArray[np.float64], NDArray[np.float64]] | None = None,
    strategy: Literal["spot_graphic", "photographic"] = "photographic",
    max_iterations: int = 25,
) -> list[tuple[tuple[int, int, int], int]]:
    """
    Deterministically quantize colours using spatial interior weighting, chroma-balanced CIE L*a*b*
    seeding, CIEDE2000 pruning/recovery, pure-ink snapping, and exact target-count completion.
    """
    if target_colour_count < 1:
        raise ValueError("target_colour_count must be >= 1.")
    if len(unique_colors_u8) == 0:
        return []

    dedup_locked: list[tuple[int, int, int]] = []
    seen_locked: set[tuple[int, int, int]] = set()
    for rgb in locked_colours or []:
        normalized = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        if normalized not in seen_locked:
            seen_locked.add(normalized)
            dedup_locked.append(normalized)

    if len(dedup_locked) > target_colour_count:
        raise ValueError(
            f"target_colour_count ({target_colour_count}) cannot be less than "
            f"locked colour count ({len(dedup_locked)})."
        )

    packed = _pack_rgb(unique_colors_u8)
    sort_order = np.lexsort((packed, -counts))
    colors_u8 = unique_colors_u8[sort_order]
    packed_sorted = packed[sort_order]
    counts_sorted = counts[sort_order]
    raw_weights = (
        quality_weights[sort_order].astype(np.float64)
        if quality_weights is not None
        else counts_sorted.astype(np.float64)
    )

    free_slots = target_colour_count - len(dedup_locked)
    if len(colors_u8) <= free_slots and not dedup_locked:
        return [
            (
                (
                    int(colors_u8[idx, 0]),
                    int(colors_u8[idx, 1]),
                    int(colors_u8[idx, 2]),
                ),
                int(counts_sorted[idx]),
            )
            for idx in range(len(colors_u8))
        ]

    work_lab, work_weights = _build_weighted_work_bins(colors_u8, raw_weights)
    work_chroma = np.hypot(work_lab[:, 1], work_lab[:, 2])
    tempered_weight = np.sqrt(np.maximum(work_weights, 1.0)) * (
        1.0 + 0.045 * work_chroma
    )

    locked_lab = (
        srgb_to_lab(np.array(dedup_locked, dtype=np.uint8)) if dedup_locked else None
    )

    if spatial_regions is not None and len(spatial_regions[0]) >= 4:
        reg_lab, reg_w = spatial_regions
        scale = max(1.0, float(work_weights.sum()) / max(1.0, float(reg_w.sum())))
        top_work_n = min(len(work_lab), 1500)
        seed_lab = np.vstack([reg_lab, work_lab[:top_work_n]])
        reg_ratio = 0.65 if strategy == "photographic" else 0.45
        seed_w = np.concatenate(
            [reg_w * scale * reg_ratio, work_weights[:top_work_n] * (1.0 - reg_ratio)]
        )
    else:
        seed_lab, seed_w = work_lab, work_weights

    centroids_lab = _seed_diverse_centroids_lab(
        seed_lab,
        seed_w,
        target_colour_count=target_colour_count,
        locked_lab=locked_lab,
    )
    n_locked = len(dedup_locked)

    _run_lloyd_iterations(
        work_lab,
        work_weights,
        tempered_weight,
        centroids_lab,
        n_locked=n_locked,
        max_iterations=max_iterations,
    )
    protected_reseeded = _reallocate_ciede2000_near_duplicates(
        work_lab,
        work_weights,
        tempered_weight,
        centroids_lab,
        n_locked=n_locked,
        spatial_regions=spatial_regions,
    )

    colors_lab = srgb_to_lab(colors_u8)
    # Fast CIE76 initial cluster-member lookup for snapping & weighted density-mode anchoring
    final_assignments, _ = _assign_chunks_lab(colors_lab, centroids_lab)

    k_total = centroids_lab.shape[0]
    unlocked_centroids_u8 = (
        lab_to_srgb_u8(centroids_lab[n_locked:])
        if k_total > n_locked
        else np.empty((0, 3), dtype=np.uint8)
    )
    candidate_rgbs: list[tuple[int, int, int]] = list(dedup_locked)

    for cluster_idx in range(n_locked, k_total):
        u8_row = unlocked_centroids_u8[cluster_idx - n_locked]
        chosen_rgb = (int(u8_row[0]), int(u8_row[1]), int(u8_row[2]))

        member_mask = final_assignments == cluster_idx
        if np.any(member_mask):
            member_q = raw_weights[member_mask]
            member_counts = counts_sorted[member_mask]
            member_u8 = colors_u8[member_mask]
            member_lab = colors_lab[member_mask]
            q_best_pos = int(np.argmax(member_q))
            q_total = float(member_q.sum())
            cluster_total = int(member_counts.sum())
            if strategy == "spot_graphic":
                if q_total > 0 and (
                    float(member_q[q_best_pos]) / q_total >= 0.08
                    or len(member_counts) <= 64
                ):
                    dom = member_u8[q_best_pos]
                    chosen_rgb = (int(dom[0]), int(dom[1]), int(dom[2]))
            elif cluster_total > 0:
                if (float(member_counts[0]) / float(cluster_total)) >= 0.28:
                    dom = member_u8[0]
                    chosen_rgb = (int(dom[0]), int(dom[1]), int(dom[2]))
                elif cluster_idx in protected_reseeded:
                    # Anchor directly to sharpest matching colour near recovered salient mode
                    center_lab = centroids_lab[cluster_idx : cluster_idx + 1]
                    diffs_sq = np.sum((member_lab - center_lab) ** 2, axis=1)
                    in_core = diffs_sq <= 144.0
                    if np.any(in_core):
                        core_idx = np.flatnonzero(in_core)
                        core_score = (
                            np.maximum(member_counts[core_idx].astype(np.float64), 1.0) ** 0.35
                            * np.exp(-diffs_sq[core_idx] / 72.0)
                        )
                        dom = member_u8[int(core_idx[int(np.argmax(core_score))])]
                        chosen_rgb = (int(dom[0]), int(dom[1]), int(dom[2]))
                else:
                    center_lab = centroids_lab[cluster_idx : cluster_idx + 1]
                    diffs_sq = np.sum((member_lab - center_lab) ** 2, axis=1)
                    in_core = diffs_sq <= 196.0
                    if not np.any(in_core):
                        in_core = np.ones(len(member_lab), dtype=np.bool_)
                    core_indices = np.flatnonzero(in_core)
                    core_chroma = np.hypot(
                        member_lab[core_indices, 1], member_lab[core_indices, 2]
                    )
                    is_neutral_c = (
                        math.hypot(float(center_lab[0, 1]), float(center_lab[0, 2]))
                        < _NEUTRAL_CHROMA_CUTOFF
                    )
                    density_score = (
                        member_counts[core_indices].astype(np.float64)
                        * np.maximum(member_q[core_indices], 1.0) ** 0.25
                        * (1.0 if is_neutral_c else (1.0 + 0.06 * core_chroma))
                        * np.exp(-diffs_sq[core_indices] / 144.0)
                    )
                    best_core_pos = int(core_indices[int(np.argmax(density_score))])
                    cand_de = float(
                        ciede2000_distance_matrix(
                            member_lab[best_core_pos : best_core_pos + 1], center_lab
                        )[0, 0]
                    )
                    if cand_de <= 7.5 and (
                        cluster_total <= 50 or int(member_counts[best_core_pos]) >= 2
                    ):
                        dom = member_u8[best_core_pos]
                        chosen_rgb = (int(dom[0]), int(dom[1]), int(dom[2]))

        candidate_rgbs.append(chosen_rgb)

    final_rgbs: list[tuple[int, int, int]] = []
    final_labs: list[NDArray[np.float64]] = []
    seen_final: set[tuple[int, int, int]] = set()
    candidate_labs = srgb_to_lab(np.array(candidate_rgbs, dtype=np.uint8))

    dup_floor = (
        2.8
        if target_colour_count <= 8
        else (1.8 if target_colour_count <= 12 else _CIEDE2000_OUTPUT_DEDUP_THRESHOLD)
    )
    for idx, rgb in enumerate(candidate_rgbs):
        if rgb in seen_final:
            continue
        is_locked = idx < n_locked
        cand_lab = candidate_labs[idx : idx + 1]
        if not is_locked and final_labs:
            existing_labs = np.vstack(final_labs)
            existing_chroma = np.hypot(existing_labs[:, 1], existing_labs[:, 2])
            cand_chroma = float(
                math.hypot(float(cand_lab[0, 1]), float(cand_lab[0, 2]))
            )
            des = ciede2000_distance_matrix(cand_lab, existing_labs)[0]
            min_idx = int(np.argmin(des))
            pair_floor = (
                dup_floor
                if (
                    cand_chroma < _NEUTRAL_CHROMA_CUTOFF
                    and float(existing_chroma[min_idx]) < _NEUTRAL_CHROMA_CUTOFF
                )
                else min(dup_floor, 2.0)
            )
            if float(des[min_idx]) < pair_floor:
                continue
        seen_final.add(rgb)
        final_rgbs.append(rgb)
        final_labs.append(candidate_labs[idx])

    # Vectorized slot backfill when distinct visible colours >= target_colour_count
    expected_final = min(
        target_colour_count,
        len(colors_u8) + sum(1 for lc in dedup_locked if lc not in seen_final),
    )
    if len(final_rgbs) < expected_final and len(colors_u8) > 0:
        cur_labs = np.vstack(final_labs)
        _, min_de_all = assign_pixels_ciede2000(colors_lab, cur_labs)
        colors_chroma = np.hypot(colors_lab[:, 1], colors_lab[:, 2])
        base_salience = (
            np.power(np.maximum(raw_weights, 1.0), 0.25)
            * (1.0 + 0.04 * colors_chroma)
        )
        seen_packed = {
            (int(r) << 16) | (int(g) << 8) | int(b) for r, g, b in seen_final
        }
        already_mask = np.isin(packed_sorted, list(seen_packed))
        for threshold in (dup_floor, 1.5, 0.5, 0.0):
            while len(final_rgbs) < expected_final:
                eligible = (~already_mask) & (min_de_all >= threshold)
                if not np.any(eligible):
                    break
                fill_scores = np.where(eligible, min_de_all * base_salience, -1.0)
                best_pos = int(np.argmax(fill_scores))
                if float(fill_scores[best_pos]) < 0.0:
                    break
                new_rgb = (
                    int(colors_u8[best_pos, 0]),
                    int(colors_u8[best_pos, 1]),
                    int(colors_u8[best_pos, 2]),
                )
                new_lab = colors_lab[best_pos : best_pos + 1]
                seen_final.add(new_rgb)
                already_mask[best_pos] = True
                final_rgbs.append(new_rgb)
                final_labs.append(new_lab[0])
                extra_de = ciede2000_distance_matrix(colors_lab, new_lab)[:, 0]
                min_de_all = np.minimum(min_de_all, extra_de)
            if len(final_rgbs) >= expected_final:
                break

    final_centroids_lab = srgb_to_lab(np.array(final_rgbs, dtype=np.uint8))
    reassigned, _ = assign_pixels_ciede2000(colors_lab, final_centroids_lab)
    counts_f = counts_sorted.astype(np.float64)
    cluster_pixel_totals = np.bincount(
        reassigned,
        weights=counts_f,
        minlength=len(final_rgbs),
    )

    locked_set = set(dedup_locked)
    results: list[tuple[tuple[int, int, int], int]] = []
    for idx, rgb in enumerate(final_rgbs):
        px_count = round(float(cluster_pixel_totals[idx]))
        if px_count > 0 or rgb in locked_set:
            results.append((rgb, px_count))

    results.sort(
        key=lambda item: (-item[1], (item[0][0] << 16) | (item[0][1] << 8) | item[0][2])
    )
    return results
