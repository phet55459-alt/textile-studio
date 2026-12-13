"""
Rotary-screen spot-colour separation core.

Assigns every visible pixel of an artwork to exactly one ink / screen so that each screen
can be engraved as a clean 1-bit image. Designed for the inputs textile studios actually
receive -- anti-aliased exports, JPEG re-saves with 4:2:0 chroma, scanned paper and fabric
artwork -- and for the defects engravers reject:

* **halos**    anti-aliased transitions between ink A and ink B whose blended colour happens
               to be close to an unrelated ink C. Nearest-colour matching puts a thin ring of
               C around every A/B edge. Here each uncertain pixel is explained as a blend of
               the inks that are *locally present*, and assigned to the dominant blend end.
* **speckle**  JPEG blocking, scanner grain and fabric weave flip isolated pixels to a
               neighbouring shade. A contrast-sensitive Potts smoothing step (ICM) removes
               them without rounding off real corners, then a minimum-feature pass merges any
               island or pinhole below the engraving limit into its surround.
* **hairline loss**  1-2 px outlines and veins never reach their pure ink colour. They are
               kept because a blend of (local ground, line ink) explains them far better than
               any single ink, and smoothing weights fall to ~0 across strong edges.

Everything is deterministic, works in fixed-size overlapping tiles so memory stays bounded
on 100 MP repeat files, and returns a per-pixel label map plus a confidence map that the
UI can show as an "areas to check" overlay.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Literal, cast

import cv2
import numpy as np
from numpy.typing import NDArray

DenoiseLevel = Literal["off", "auto", "light", "medium", "strong"]

# sRGB -> XYZ (D65) and reference white
_M_RGB2XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float32,
)
_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float32)
_MN = (_M_RGB2XYZ / _WHITE[:, None]).astype(np.float32)
_A_LAB = np.array([[0.0, 116.0, 0.0], [500.0, -500.0, 0.0], [0.0, 200.0, -200.0]], dtype=np.float32)
_EPS = 216.0 / 24389.0
_KAPPA = 24389.0 / 27.0

TILE_CORE = 1024  # tile interior size (px); each tile is processed with a TILE_PAD halo
TILE_PAD = 24
MAX_TILE_WORKERS = 4  # overridable with SPOT_SEPARATION_WORKERS


def _tile_workers() -> int:
    raw = os.environ.get("SPOT_SEPARATION_WORKERS", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return max(1, min(MAX_TILE_WORKERS, os.cpu_count() or 1))


def _tile_core() -> int:
    raw = os.environ.get("SPOT_SEPARATION_TILE_SIZE", "").strip()
    if raw.isdigit():
        val = int(raw)
        if 256 <= val <= 2048:
            return val
    return TILE_CORE


@dataclass(frozen=True)
class SpotSeparationParams:
    """User-facing controls for spot separation (all have production-safe defaults)."""

    denoise: DenoiseLevel = "auto"
    # Connected regions smaller than this (pixels) are merged into their surround unless they
    # are a confident, genuine design element (e.g. an accent dot that matches its ink).
    min_feature_px: int = 4
    # Regions smaller than this are merged unless they are an unmistakable accent: a pixel
    # group that matches its own ink far better than anything around it (decision margin of
    # at least `accent_margin_de`, scaled up on noisy input). Such pixels are deliberate
    # artwork in clean files and essentially never arise from JPEG/scan noise.
    hard_min_feature_px: int = 2
    accent_margin_de: float = 20.0
    halo_suppression: bool = True
    smoothing: float = 1.0  # Potts strength multiplier (0 disables spatial smoothing)
    local_radius_px: int = 3  # how far to look for "locally present" inks
    icm_iterations: int = 4
    # A flat pixel whose nearest ink is this much closer than the runner-up is confident
    # even when the ink itself is a few dE off (customer-standard inks vs file colours).
    core_relative_ratio: float = 0.5
    # Where no ink is locally present, only blends between this many nearest inks are tried.
    nolocal_pair_inks: int = 64
    # Recover hairlines, outlines between two inks and small dots with a three-ink model.
    thin_recovery: bool = True


@dataclass
class SpotAssignment:
    labels: NDArray[np.int16]  # (H, W) ink index, -1 for excluded / transparent
    confidence: NDArray[np.uint8]  # (H, W) 0..255, low = worth a visual check
    noise_sigma: float  # estimated input noise (Lab units)
    denoise_applied: str
    # (H, W) dE of the best one-ink / two-ink-blend explanation per pixel (0 = excluded)
    residual: NDArray[np.float32] | None = None


# ----------------------------------------------------------------------------------------
# Colour conversion helpers (float32, vectorised)
# ----------------------------------------------------------------------------------------


def _srgb01_to_linear(c: NDArray[np.float32]) -> NDArray[np.float32]:
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4)).astype(np.float32)


def _lab_f(t: NDArray[np.float32]) -> NDArray[np.float32]:
    return np.where(t > _EPS, np.cbrt(t), (_KAPPA * t + 16.0) / 116.0).astype(np.float32)


_LIN_LUT = _srgb01_to_linear(np.arange(256, dtype=np.float32) / 255.0)


def rgb_to_lab_f32(rgb: NDArray[np.floating] | NDArray[np.uint8]) -> NDArray[np.float32]:
    """sRGB (0..255, any float/uint8 array (..., 3)) -> CIE L*a*b* D65 float32."""
    arr = np.asarray(rgb)
    if arr.dtype == np.uint8:
        lin = _LIN_LUT[arr]  # exact for 8-bit input and ~10x faster than power()
    else:
        c = arr.astype(np.float32) / 255.0
        lin = _srgb01_to_linear(np.clip(c, 0.0, 1.0))
    xyz = lin @ _MN.T
    f = _lab_f(xyz)
    lab = f @ _A_LAB.T
    lab[..., 0] -= 16.0
    return lab.astype(np.float32)


def _lab_jacobian(rgb01: NDArray[np.float32]) -> NDArray[np.float32]:
    """Per-pixel 3x3 Jacobian d(Lab)/d(sRGB01) used to turn RGB residuals into Delta-E."""
    c = np.clip(rgb01, 0.0, 1.0)
    dlin = np.where(c <= 0.04045, 1.0 / 12.92, 2.4 / 1.055 * np.power((c + 0.055) / 1.055, 1.4))
    xyz = _srgb01_to_linear(c) @ _MN.T
    dg = np.where(
        xyz > _EPS, (1.0 / 3.0) * np.power(np.maximum(xyz, 1e-6), -2.0 / 3.0), _KAPPA / 116.0
    )
    # J = A . diag(dg) . MN . diag(dlin)
    inner = _MN[None, :, :] * dlin.reshape(-1, 1, 3)  # (N, 3, 3)
    inner = inner * dg.reshape(-1, 3, 1)
    jac: NDArray[np.float32] = np.einsum("ij,njk->nik", _A_LAB, inner).astype(np.float32)
    return jac


# ----------------------------------------------------------------------------------------
# Noise estimation and edge-preserving denoise
# ----------------------------------------------------------------------------------------


def estimate_noise_sigma(rgb_u8: NDArray[np.uint8], visible: NDArray[np.bool_]) -> float:
    """Robust per-pixel noise estimate in Lab units from flat-ish regions."""
    h, w = rgb_u8.shape[:2]
    step = max(1, int(math.sqrt((h * w) / 1_500_000)))
    sub = rgb_u8[::step, ::step]
    vis = visible[::step, ::step]
    lab = rgb_to_lab_f32(sub)
    med = np.asarray(cv2.medianBlur(sub, 3), dtype=np.uint8)
    lab_m = rgb_to_lab_f32(med)
    resid = np.linalg.norm(lab - lab_m, axis=2)
    grad = cv2.morphologyEx(lab_m[:, :, 0], cv2.MORPH_GRADIENT, np.ones((5, 5), np.uint8))
    flat = vis & (grad < 6.0)
    if np.count_nonzero(flat) < 500:
        flat = vis
    vals = resid[flat]
    if vals.size == 0:
        return 0.0
    return float(1.4826 * np.median(vals) + 0.5 * np.mean(vals))


def detect_chroma_subsampling(file_path: object) -> bool:
    """True when the file is a JPEG stored with 4:2:0 / 4:2:2 chroma subsampling."""
    try:
        from PIL import Image, JpegImagePlugin

        with Image.open(file_path) as im:  # type: ignore[arg-type]
            if im.format != "JPEG":
                return False
            return int(JpegImagePlugin.get_sampling(im)) in (1, 2)
    except Exception:  # pragma: no cover - unreadable header: treat as not subsampled
        return False


def _restore_chroma_block(
    rgb_u8: NDArray[np.uint8], radius: int, eps: float
) -> NDArray[np.uint8]:
    f = rgb_u8.astype(np.float32)
    y = 0.299 * f[:, :, 0] + 0.587 * f[:, :, 1] + 0.114 * f[:, :, 2]
    cb = -0.168736 * f[:, :, 0] - 0.331264 * f[:, :, 1] + 0.5 * f[:, :, 2]
    cr = 0.5 * f[:, :, 0] - 0.418688 * f[:, :, 1] - 0.081312 * f[:, :, 2]
    del f
    ks = (2 * radius + 1, 2 * radius + 1)

    def box(a: NDArray[np.floating]) -> NDArray[np.float32]:
        return np.asarray(
            cv2.boxFilter(a, cv2.CV_32F, ks, borderType=cv2.BORDER_REFLECT), dtype=np.float32
        )

    m_y = box(y)
    var_y = box(y * y) - m_y * m_y
    out_c = []
    for c in (cb, cr):
        m_c = box(c)
        cov = box(y * c) - m_y * m_c
        a = cov / (var_y + eps)
        b = m_c - a * m_y
        out_c.append(box(a) * y + box(b))
    cb2, cr2 = out_c
    r = y + 1.402 * cr2
    g = y - 0.344136 * cb2 - 0.714136 * cr2
    bl = y + 1.772 * cb2
    return np.clip(np.rint(np.stack([r, g, bl], axis=2)), 0, 255).astype(np.uint8)


def restore_subsampled_chroma(
    rgb_u8: NDArray[np.uint8], radius: int = 2, eps: float = 12.0
) -> NDArray[np.uint8]:
    """
    Rebuild full-resolution chroma from full-resolution luma with a guided filter.

    JPEG 4:2:0 (the default for almost every JPEG export) stores colour at half resolution,
    so coloured dots and hairlines bleed their colour into the surround while brightness
    stays sharp. Within a small window a two-ink edge has chroma that is a linear function
    of luma, so the guided filter (He et al.) re-aligns colour edges with the sharp luma
    edges. This removes most of the bleed *around* detail (about 15-20% lower dE over a
    dot or hairline and its halo); colour *inside* features smaller than the 2x2 chroma
    block was discarded by the encoder and cannot be fully recovered.
    """
    h, w = rgb_u8.shape[:2]
    if h * w <= 600_000:
        return _restore_chroma_block(rgb_u8, radius, eps)

    out = np.empty((h, w, 3), dtype=np.uint8)
    pad = max(6, radius * 2 + 2)
    strip_h = 512
    for y0 in range(0, h, strip_h):
        y1 = min(h, y0 + strip_h)
        sy0, sy1 = max(0, y0 - pad), min(h, y1 + pad)
        block = _restore_chroma_block(rgb_u8[sy0:sy1], radius, eps)
        out[y0:y1] = block[y0 - sy0 : y1 - sy0]
    return out


def _denoise(
    rgb_u8: NDArray[np.uint8], level: DenoiseLevel, sigma: float
) -> tuple[NDArray[np.uint8], str]:
    if level == "off":
        return rgb_u8, "off"
    if level == "auto":
        if sigma < 0.8:
            level = "off"
        elif sigma < 2.0:
            level = "light"
        elif sigma < 4.0:
            level = "medium"
        else:
            level = "strong"
        if level == "off":
            return rgb_u8, "off"
    if level == "light":
        out = cv2.bilateralFilter(rgb_u8, 5, 18, 2.0)
    elif level == "medium":
        out = cv2.bilateralFilter(rgb_u8, 7, 24, 2.5)
    else:
        out = cv2.bilateralFilter(cv2.bilateralFilter(rgb_u8, 7, 28, 2.5), 7, 22, 2.5)
    return np.asarray(out, dtype=np.uint8), level


# ----------------------------------------------------------------------------------------
# Core assignment on one tile
# ----------------------------------------------------------------------------------------

_N8 = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
_RIDGE_DIRS = ((0, 1), (1, 0), (1, 1), (1, -1))


def _shift(a: NDArray[np.generic], dy: int, dx: int, fill: float | int) -> NDArray[np.generic]:
    """out[y, x] = a[y - dy, x - dx] (zero-copy views are not possible with fill semantics)."""
    out = np.full_like(a, fill)
    h, w = a.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def _at(
    a: NDArray[Any],
    ys: NDArray[np.intp],
    xs: NDArray[np.intp],
    dy: int,
    dx: int,
    fill: float | int,
) -> NDArray[Any]:
    """Gather a[ys+dy, xs+dx] with out-of-bounds -> fill."""
    h, w = a.shape[:2]
    yy, xx = ys + dy, xs + dx
    ok = (yy >= 0) & (yy < h) & (xx >= 0) & (xx < w)
    out = np.full(ys.shape, fill, dtype=a.dtype)
    out[ok] = a[yy[ok], xx[ok]]
    return out


@dataclass
class _TileResult:
    labels: NDArray[np.int16]
    margin: NDArray[np.float32]  # cost(2nd best) - cost(best); 99 for confident core
    ridge: NDArray[np.bool_]  # pixel recovered as part of a hairline / small dot
    # dE of the best explanation (one locally present ink, or a blend of two); large values
    # mean the palette is missing an ink here.
    residual: NDArray[np.float32]


def _core_pixels(
    rgb_den: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    ink_lab: NDArray[np.float32],
    params: SpotSeparationParams,
    sigma: float,
) -> tuple[NDArray[np.float32], NDArray[np.int16], NDArray[np.bool_]]:
    """Lab image, nearest ink, and confident "core" pixels (flat and clearly one ink)."""
    h, w = rgb_den.shape[:2]
    k_cnt = ink_lab.shape[0]
    lab = rgb_to_lab_f32(rgb_den)
    inf = np.float32(1e9)

    # --- direct distances: running top-2 over inks (memory O(HW)) -----------------------
    # squared distances via |x|^2 - 2 x.c + |c|^2 (BLAS matvec), sqrt only for the top two
    d1 = np.full((h, w), inf, dtype=np.float32)
    d2 = np.full((h, w), inf, dtype=np.float32)
    nearest = np.zeros((h, w), dtype=np.int16)
    lab_flat = lab.reshape(-1, 3)
    lab_sq = np.einsum("ij,ij->i", lab_flat, lab_flat).reshape(h, w)
    for k in range(k_cnt):
        d = lab_sq - 2.0 * (lab_flat @ ink_lab[k]).reshape(h, w) + float(ink_lab[k] @ ink_lab[k])
        lt0 = d < d1
        np.copyto(d2, np.where(lt0, d1, np.minimum(d2, d)))
        nearest[lt0] = k
        np.copyto(d1, np.where(lt0, d, d1))
    d1 = np.sqrt(np.maximum(d1, 0.0))
    d2 = np.sqrt(np.maximum(d2, 0.0))

    # --- confident "core" pixels ---------------------------------------------------------
    k3 = np.ones((3, 3), np.uint8)
    lrange = cv2.morphologyEx(lab[:, :, 0], cv2.MORPH_GRADIENT, k3)
    for ch in (1, 2):
        lrange = np.maximum(lrange, cv2.morphologyEx(lab[:, :, ch], cv2.MORPH_GRADIENT, k3))
    tau_core = max(4.0, 2.5 * sigma + 2.0)
    flat_lim = max(5.0, 3.0 * sigma + 3.0)
    near_ok = (d1 < tau_core) | (d1 < float(params.core_relative_ratio) * d2)
    core = visible & near_ok & ((d2 - d1) > 0.5 * tau_core) & (lrange < flat_lim)
    return lab, nearest, core


def _assign_tile(
    rgb_den: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    ink_rgb: NDArray[np.float32],
    ink_lab: NDArray[np.float32],
    params: SpotSeparationParams,
    sigma: float,
    *,
    chroma_subsampled: bool = False,
) -> _TileResult:
    h, w = rgb_den.shape[:2]
    k_cnt = ink_lab.shape[0]
    inf = np.float32(1e9)
    lab, nearest, core = _core_pixels(rgb_den, visible, ink_lab, params, sigma)

    if k_cnt == 1:
        return _TileResult(
            labels=np.where(visible, 0, -1).astype(np.int16),
            margin=np.full((h, w), 99.0, np.float32),
            ridge=np.zeros((h, w), dtype=bool),
            residual=np.where(visible, np.linalg.norm(lab - ink_lab[0], axis=2), 0.0).astype(
                np.float32
            ),
        )

    # --- locally present inks (bitset, K <= 63) ------------------------------------------
    r = max(1, int(params.local_radius_px))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    local = np.zeros((h, w), dtype=np.int64)
    for k in range(k_cnt):
        ck = (core & (nearest == k)).astype(np.uint8)
        if ck.any():
            local |= cv2.dilate(ck, kern).astype(np.int64) << np.int64(k)

    # --- data costs for uncertain pixels --------------------------------------------------
    uncertain = visible & ~core
    uy, ux = np.nonzero(uncertain)
    n_u = uy.size
    lam = max(6.0, 2.0 * sigma + 4.0)  # penalty for an ink that is not locally present
    fit_tol = max(4.0, 2.0 * sigma + 3.0)

    lab_u = lab[uy, ux]
    loc_bits = ((local[uy, ux][:, None] >> np.arange(k_cnt, dtype=np.int64)[None, :]) & 1).astype(
        bool
    )
    any_local = loc_bits.any(axis=1)
    d_all = np.empty((n_u, k_cnt), dtype=np.float32)
    for k in range(k_cnt):
        d_all[:, k] = np.sqrt(((lab_u - ink_lab[k]) ** 2).sum(axis=1))

    p01 = rgb_den[uy, ux].astype(np.float32) / 255.0
    jac = _lab_jacobian(p01) if n_u > 0 else np.zeros((0, 3, 3), np.float32)
    ink01 = ink_rgb / 255.0
    # Spread of colours around each pixel: a genuine edge blend between inks a and b has
    # neighbours on both sides, so the farthest 3x3 neighbour is roughly
    # max(alpha, 1-alpha) * dE(a, b) away. A flat small region whose colour merely lies
    # between two inks (a rust dot amid saffron/maroon) has no such spread.
    spread = np.zeros(n_u, dtype=np.float32)
    for dy, dx in _N8:
        nb = np.stack([_at(lab[:, :, c], uy, ux, dy, dx, np.nan) for c in range(3)], axis=1)
        dd = np.sqrt(((lab_u - nb) ** 2).sum(axis=1))
        spread = np.fmax(spread, np.nan_to_num(dd, nan=0.0)).astype(np.float32)
    ink_de = np.sqrt(((ink_lab[:, None, :] - ink_lab[None, :, :]) ** 2).sum(axis=2))

    def blend_fit(
        a: int,
        b: int,
        idx: NDArray[np.intp],
        p01_arr: NDArray[np.float32] = p01,
        jac_arr: NDArray[np.float32] = jac,
        spread_arr: NDArray[np.float32] = spread,
    ) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
        """(alpha toward a, residual dE incl. implausibility) of pixels idx on blend a<->b."""
        pa, pb = ink01[a], ink01[b]
        ab = pa - pb
        denom = max(float(ab @ ab), 1e-8)
        pp = p01_arr[idx]
        alpha = np.clip(((pp - pb) @ ab) / denom, 0.0, 1.0).astype(np.float32)
        res = pp - (pb[None, :] + alpha[:, None] * ab[None, :])
        de = np.linalg.norm(np.einsum("nij,nj->ni", jac_arr[idx], res), axis=1)
        expect = 0.55 * float(ink_de[a, b]) * np.maximum(alpha, 1.0 - alpha)
        implaus = np.maximum(0.0, expect - spread_arr[idx] - sigma)
        return alpha, (de + implaus).astype(np.float32)

    loc_eff = loc_bits | (~any_local)[:, None]
    # Blend-pair eligibility: pairs touching a locally present ink; for pixels with no local
    # ink at all, pairs among their few nearest inks (keeps the pair loop ~O(n_u * T^2)).
    t_near = max(2, min(k_cnt, int(params.nolocal_pair_inks)))
    near_mask = np.zeros((n_u, k_cnt), dtype=bool)
    if n_u > 0:
        near_idx = np.argpartition(d_all, t_near - 1, axis=1)[:, :t_near]
        np.put_along_axis(near_mask, near_idx, True, axis=1)
    nolocal = ~any_local

    cost = d_all + np.where(loc_eff, 0.0, lam).astype(np.float32)

    # best blend explanation per pixel: (a, b, alpha_a, residual, penalised cost)
    bp_cost = np.full(n_u, inf, dtype=np.float32)
    bp_a = np.full(n_u, -1, dtype=np.int16)
    bp_b = np.full(n_u, -1, dtype=np.int16)
    bp_alpha = np.zeros(n_u, dtype=np.float32)
    bp_res = np.full(n_u, inf, dtype=np.float32)
    for a in range(k_cnt):
        for b in range(a + 1, k_cnt):
            sel = (any_local & (loc_bits[:, a] | loc_bits[:, b])) | (
                nolocal & near_mask[:, a] & near_mask[:, b]
            )
            if not sel.any():
                continue
            idx = np.nonzero(sel)[0]
            alpha, fit = blend_fit(a, b, idx)
            pen = np.where(loc_eff[idx, a], 0.0, lam) + np.where(loc_eff[idx, b], 0.0, lam)
            pair_cost = (fit + pen + 0.75).astype(np.float32)
            if params.halo_suppression:
                to_a = alpha >= 0.5
                cost[idx, a] = np.minimum(cost[idx, a], np.where(to_a, pair_cost, inf))
                cost[idx, b] = np.minimum(cost[idx, b], np.where(~to_a, pair_cost, inf))
            better = pair_cost < bp_cost[idx]
            if better.any():
                bi = idx[better]
                bp_cost[bi] = pair_cost[better]
                bp_a[bi] = a
                bp_b[bi] = b
                bp_alpha[bi] = alpha[better]
                bp_res[bi] = fit[better]

    # Explanation residual: core pixels sit on their ink; uncertain pixels take the better of
    # their closest locally present ink and their best two-ink blend.
    residual = np.zeros((h, w), dtype=np.float32)
    if np.any(core):
        cy, cx = np.nonzero(core)
        residual[cy, cx] = np.linalg.norm(lab[cy, cx] - ink_lab[nearest[cy, cx]], axis=1)
    if n_u > 0:
        single = np.where(loc_eff, d_all, inf).min(axis=1)
        residual[uy, ux] = np.minimum(single, bp_res)

    m = min(3, k_cnt)
    order = np.argsort(cost, axis=1, kind="stable")[:, :m].astype(np.int16)
    c_top = np.take_along_axis(cost, order.astype(np.intp), axis=1)

    labels = np.where(visible, nearest, -1).astype(np.int16)
    labels[uy, ux] = order[:, 0]
    margin = np.where(core, 99.0, 0.0).astype(np.float32)
    if m > 1 and n_u > 0:
        margin[uy, ux] = c_top[:, 1] - c_top[:, 0]

    # Free dense feature/blend matrices no longer needed before Potts ICM and thin recovery.
    del (
        d_all,
        p01,
        jac,
        spread,
        loc_bits,
        loc_eff,
        near_mask,
        any_local,
        nolocal,
        bp_cost,
        c_top,
        nearest,
    )

    # --- contrast-sensitive Potts smoothing (ICM, checkerboard) --------------------------
    beta = 1.6 * float(params.smoothing) * max(1.0, 0.6 * sigma + 0.6)
    if beta > 0 and n_u > 0 and params.icm_iterations > 0:
        sig_c = max(6.0, 3.0 * sigma + 4.0)
        w_cols = []
        for dy, dx in _N8:
            nb_lab = np.stack([_at(lab[:, :, c], uy, ux, dy, dx, 0.0) for c in range(3)], axis=1)
            nb_vis = _at(visible, uy, ux, dy, dx, False)
            dist2 = ((lab_u - nb_lab) ** 2).sum(axis=1)
            wgt = np.exp(-dist2 / (2.0 * sig_c * sig_c)).astype(np.float32)
            if dy != 0 and dx != 0:
                wgt *= 0.7071
            wgt[np.logical_not(nb_vis)] = 0.0
            w_cols.append(wgt)
        w_stack = np.stack(w_cols, axis=1)
        parity = ((uy + ux) & 1).astype(bool)
        for _ in range(params.icm_iterations):
            changed = 0
            for par in (False, True):
                sel = np.nonzero(parity == par)[0]
                if sel.size == 0:
                    continue
                sy, sx = uy[sel], ux[sel]
                nb = np.stack([_at(labels, sy, sx, dy, dx, -1) for dy, dx in _N8], axis=1)
                ws = w_stack[sel]
                # candidates: own top-m by data cost, plus every neighbour's current ink
                cand = np.concatenate([order[sel], nb], axis=1).astype(np.int16)
                cand_ok = cand >= 0
                cand_c = np.where(cand_ok, cand, 0).astype(np.intp)
                data = np.take_along_axis(cost[sel], cand_c, axis=1)
                data = np.where(cand_ok, data, inf)
                ws_sum = ws.sum(axis=1, dtype=np.float32)[:, None]
                same_w = np.zeros(cand.shape, dtype=np.float32)
                for nb_i in range(8):
                    same_w += (nb[:, nb_i : nb_i + 1] == cand) * ws[:, nb_i : nb_i + 1]
                tot = data + beta * (ws_sum - same_w)
                pick = np.argmin(tot, axis=1)
                new_lab = cand[np.arange(sel.size), pick]
                changed += int(np.count_nonzero(new_lab != labels[sy, sx]))
                labels[sy, sx] = new_lab
            if changed == 0:
                break
        del w_stack, w_cols, parity

    del cost, order, lab_u, lab

    # --- hairline / dot recovery ("ridge" pass) ------------------------------------------
    ridge = np.zeros((h, w), dtype=bool)
    if n_u > 0:
        cur = labels[uy, ux]
        # the ink this pixel partially carries, when the pixel sits on a blend with its label
        sec = np.where(bp_a == cur, bp_b, np.where(bp_b == cur, bp_a, np.int16(-1))).astype(
            np.int16
        )
        frac = np.where(bp_a == cur, 1.0 - bp_alpha, bp_alpha).astype(np.float32)
        ok = (sec >= 0) & (bp_res < fit_tol)
        sec_map = np.full((h, w), -1, dtype=np.int16)
        frac_map = np.zeros((h, w), dtype=np.float32)
        sec_map[uy[ok], ux[ok]] = sec[ok]
        frac_map[uy[ok], ux[ok]] = frac[ok]

        rc = np.nonzero(ok & (frac >= 0.22) & (frac < 0.5))[0]
        if rc.size:
            cy, cx = uy[rc], ux[rc]
            s = sec[rc]
            f0 = frac[rc]

            def field(dy: int, dx: int) -> NDArray[np.float32]:
                lq = _at(labels, cy, cx, dy, dx, -1)
                sq = _at(sec_map, cy, cx, dy, dx, -1)
                fq = _at(frac_map, cy, cx, dy, dx, 0.0)
                return np.where(lq == s, 1.0, np.where(sq == s, fq, 0.0)).astype(np.float32)

            is_ridge = np.zeros(rc.size, dtype=bool)
            for dy, dx in _RIDGE_DIRS:
                fa = field(dy, dx)
                fb = field(-dy, -dx)
                is_ridge |= (
                    (f0 >= fa) & (f0 >= fb) & ((f0 + fa + fb) >= 0.62) & (np.maximum(fa, fb) < 1.0)
                )
            ry, rx = cy[is_ridge], cx[is_ridge]
            labels[ry, rx] = s[is_ridge]
            ridge[ry, rx] = True
            margin[ry, rx] = np.maximum(margin[ry, rx], 6.0)
        del sec_map, frac_map, rc, sec, frac, ok
    del bp_a, bp_b, bp_alpha, bp_res, uy, ux

    if params.thin_recovery and n_u > 0:
        _recover_thin_structures(
            rgb_den,
            labels,
            visible,
            core,
            ink_rgb,
            sigma,
            margin,
            ridge,
            fit_tol,
            chroma_weight=THIN_SUBSAMPLED_CHROMA_WEIGHT if chroma_subsampled else 1.0,
        )

    labels[~visible] = -1
    return _TileResult(labels=labels, margin=margin, ridge=ridge, residual=residual)


# ----------------------------------------------------------------------------------------
# Thin-structure recovery: hairlines, outlines between two inks, small dots
# ----------------------------------------------------------------------------------------

# (dy, dx, k): read the side inks k pixels to both sides of a pixel across direction (dy, dx).
# k = 2 covers 1-2 px lines (the pixel next door may be the other half of a straddling line);
# k = 1 sides were measured to add only false positives (JPEG ringing) and cost ~20% time.
_THIN_SIDES = tuple((dy, dx, 2) for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)))
# A hairline owns every pixel it covers by at least this much (matches how outlines are drawn
# for engraving: a 1.5 px line that straddles two pixels keeps both, so it never breaks up).
THIN_MIN_COVERAGE = 0.35
_THIN_CANDIDATE_INKS = 3
# A recovered pixel must continue a structure: >= 3 same-ink neighbours, or >= 2 when its
# coverage is unambiguous. JPEG ringing and blur shoulders beside a line pass the colour
# test too, but they come as isolated pixels or short stubs, not as connected line pixels.
_THIN_SUPPORT_NB = 3
_THIN_SUPPORT_NB_STRONG = 2
_THIN_STRONG_COVERAGE = 0.45
# JPEG 4:2:0 keeps a hairline's lightness at full resolution but averages its colour over 2x2
# blocks, so in subsampled sources the line is judged mostly on lightness: residual a*/b* are
# down-weighted in the three-ink fit (measured best between 0.3 and 0.5 on the benchmark).
THIN_SUBSAMPLED_CHROMA_WEIGHT = 0.35
_THIN_MIN_SOLID_PX = 64
# A line ink that is (nearly) a blend of its two side inks -- purple between red and blue --
# cannot be told from the plain anti-aliased edge between them; recovering it only paints a
# phantom outline along every such edge in lossy input. Such triples are never recovered.
THIN_MIN_OFF_BLEND_DE = 12.0


def _off_blend_distance(ink_rgb: NDArray[np.float32]) -> NDArray[np.float32]:
    """D[a, b, l]: dE from ink l to the nearest linear-light blend of inks a and b."""
    k_cnt = ink_rgb.shape[0]
    lin = _srgb01_to_linear(np.clip(ink_rgb / 255.0, 0.0, 1.0)).astype(np.float32)
    ink_lab = rgb_to_lab_f32(ink_rgb)
    ts = np.linspace(0.0, 1.0, 21, dtype=np.float32)
    out = np.empty((k_cnt, k_cnt, k_cnt), dtype=np.float32)
    for a in range(k_cnt):
        mix = (
            ts[None, :, None] * lin[a][None, None, :] + (1.0 - ts)[None, :, None] * lin[:, None, :]
        )
        srgb = np.where(mix <= 0.0031308, mix * 12.92, 1.055 * np.power(mix, 1.0 / 2.4) - 0.055)
        mix_lab = rgb_to_lab_f32(np.clip(srgb * 255.0, 0.0, 255.0).astype(np.float32))  # (K,T,3)
        d = np.linalg.norm(mix_lab[:, :, None, :] - ink_lab[None, None, :, :], axis=3)
        out[a] = d.min(axis=1)
    return out


def _lab_jacobian_linear(lin: NDArray[np.float32]) -> NDArray[np.float32]:
    """Per-pixel d(Lab)/d(linear RGB), shape (n, 3, 3), to turn colour residuals into dE."""
    xyz = lin @ _MN.T
    df = np.where(
        xyz > _EPS, (1.0 / 3.0) * np.power(np.maximum(xyz, 1e-6), -2.0 / 3.0), _KAPPA / 116.0
    ).astype(np.float32)
    return cast(NDArray[np.float32], np.einsum("ij,nj,jk->nik", _A_LAB, df, _MN).astype(np.float32))


def _gather_rgb(
    a: NDArray[np.float32], ys: NDArray[np.intp], xs: NDArray[np.intp], dy: int, dx: int
) -> NDArray[np.float32]:
    h, w = a.shape[:2]
    return a[np.clip(ys + dy, 0, h - 1), np.clip(xs + dx, 0, w - 1)]


def _recover_thin_structures(
    rgb_den: NDArray[np.uint8],
    labels: NDArray[np.int16],
    visible: NDArray[np.bool_],
    core: NDArray[np.bool_],
    ink_rgb: NDArray[np.float32],
    sigma: float,
    margin: NDArray[np.float32],
    ridge: NDArray[np.bool_],
    fit_tol: float,
    *,
    chroma_weight: float = 1.0,
    off_blend: NDArray[np.float32] | None = None,
) -> None:
    """
    Give back to thin features the pixels the two-ink model cannot explain.

    A 1-2 px outline that sits *between* two different inks (a cream border between a navy
    ground and a purple fill) is a mix of three inks, so a two-ink blend explains it badly and
    the outline is absorbed by its neighbours; a thin coloured line or a small dot in a JPEG
    loses most of its colour and drifts towards the ground. Each uncertain pixel is tested as
    "side ink A + line ink L + side ink B" (linear light, A and B read 2 px away across 4
    directions). L wins when it covers >= `THIN_MIN_COVERAGE` of the pixel, the fit is
    clearly better than the plain A/B edge (by more than the noise), and the pixel is a ridge
    -- it carries more L than the pixels on both sides -- and continues a structure (enough
    same-ink neighbours). A line ink within `THIN_MIN_OFF_BLEND_DE` of a blend of its side
    inks is never recovered (`off_blend`, from `_off_blend_distance`). `chroma_weight` < 1
    scales the a*/b* part of the fit residual for chroma-subsampled sources. Edits `labels`,
    `margin` and `ridge`.
    """
    k_cnt = ink_rgb.shape[0]
    if k_cnt < 3:
        return
    gain_min = max(2.5, 2.0 * sigma)
    cand = visible & ~core & (labels >= 0)
    ys, xs = np.nonzero(cand)
    n = ys.size
    if n == 0:
        return
    lin = _LIN_LUT[rgb_den]
    ink_lin = _srgb01_to_linear(np.clip(ink_rgb / 255.0, 0.0, 1.0)).astype(np.float32)
    # Fit against each ink as it actually appears in this tile (mean of its solid pixels):
    # a palette entry a few dE off the scan would otherwise make every edge look like a
    # three-ink mix.
    for k in range(k_cnt):
        solid = core & (labels == k)
        if np.count_nonzero(solid) >= _THIN_MIN_SOLID_PX:
            ink_lin[k] = lin[solid].mean(axis=0)
    ink_sq = np.einsum("kc,kc->k", ink_lin, ink_lin)
    p = lin[ys, xs]
    jac = _lab_jacobian_linear(p)
    if chroma_weight != 1.0:
        jac[:, 1:, :] *= np.float32(chroma_weight)
    t_cnt = min(_THIN_CANDIDATE_INKS, k_cnt)
    if off_blend is None:
        off_blend = _off_blend_distance(ink_rgb)

    best_de = np.full(n, np.inf, dtype=np.float32)
    best_ink = np.full(n, -1, dtype=np.int16)
    best_wl = np.zeros(n, dtype=np.float32)

    def dot(a: NDArray[np.float32], b: NDArray[np.float32]) -> NDArray[np.float32]:
        return cast(NDArray[np.float32], np.einsum("nc,nc->n", a, b))

    def nrm(a: NDArray[np.float32]) -> NDArray[np.float32]:
        return cast(NDArray[np.float32], np.sqrt(np.einsum("nc,nc->n", a, a)))

    def wsum(*terms: tuple[NDArray[np.float32] | None, NDArray[np.float32]]) -> NDArray[np.float32]:
        """sum of w[:, None] * x (w None = 1)"""
        out = np.zeros_like(terms[0][1])
        for w_, x_ in terms:
            out += x_ if w_ is None else w_[:, None] * x_
        return out

    for dy, dx, k in _THIN_SIDES:
        a_lbl = _at(labels, ys, xs, -k * dy, -k * dx, -1)
        b_lbl = _at(labels, ys, xs, k * dy, k * dx, -1)
        rows = np.nonzero((a_lbl >= 0) & (b_lbl >= 0))[0]
        if rows.size == 0:
            continue
        al = a_lbl[rows].astype(np.intp)
        bl = b_lbl[rows].astype(np.intp)
        pa = ink_lin[al]
        pb = ink_lin[bl]
        pp = p[rows]
        u = pa - pb
        r = pp - pb
        uu = dot(u, u)
        ur = dot(u, r)
        t_ab = np.clip(ur / np.maximum(uu, 1e-10), 0.0, 1.0)
        # Residuals are linear in the colours, so every fit below is measured in the same
        # per-pixel Lab-linearised space: J r, J u (and J v per candidate ink).
        jr_ = jac[rows]
        j_r = np.einsum("nij,nj->ni", jr_, r)
        j_u = np.einsum("nij,nj->ni", jr_, u)
        de_ab = nrm(j_r - t_ab[:, None] * j_u)
        # Pixels the side inks already explain (plain edges, flat areas) are not thin features.
        keep = de_ab >= gain_min
        if not keep.any():
            continue
        rows, al, bl, pa, pb, pp = rows[keep], al[keep], bl[keep], pa[keep], pb[keep], pp[keep]
        u, r, uu, ur, t_ab, de_ab = u[keep], r[keep], uu[keep], ur[keep], t_ab[keep], de_ab[keep]
        jr_, j_r, j_u = jr_[keep], j_r[keep], j_u[keep]
        m_cnt = rows.size
        # Candidate line inks: the ones the unexplained colour points towards
        # (cosine of ink - mix against pixel - mix, via matrix products).
        mix = pb + t_ab[:, None] * u
        e = pp - mix
        e_i = e @ ink_lin.T
        m_i = mix @ ink_lin.T
        d_len = np.sqrt(np.maximum(ink_sq[None, :] - 2.0 * m_i + dot(mix, mix)[:, None], 1e-12))
        cosang = (e_i - dot(mix, e)[:, None]) / (d_len * (nrm(e)[:, None] + 1e-12))
        m_rows = np.arange(m_cnt)
        cosang[m_rows, al] = -np.inf
        cosang[m_rows, bl] = -np.inf
        top = np.argpartition(-cosang, t_cnt - 1, axis=1)[:, :t_cnt]
        qa = _gather_rgb(lin, ys[rows], xs[rows], -k * dy, -k * dx)
        qb = _gather_rgb(lin, ys[rows], xs[rows], k * dy, k * dx)
        qa_pa = qa - pa
        qb_pb = qb - pb
        for t in range(t_cnt):
            li = top[:, t]
            c_l = cosang[m_rows, li]
            valid = (
                np.isfinite(c_l) & (c_l > 0.0) & (off_blend[al, bl, li] >= THIN_MIN_OFF_BLEND_DE)
            )
            if not valid.any():
                continue
            pl = ink_lin[li]
            v = pl - pb
            j_v = np.einsum("nij,nj->ni", jr_, v)
            uv = dot(u, v)
            vv = np.maximum(dot(v, v), 1e-10)
            vr = dot(v, r)
            det = uu * vv - uv * uv
            safe = det > 1e-12
            dsafe = np.where(safe, det, 1.0)
            wa = np.where(safe, (vv * ur - uv * vr) / dsafe, -1.0)
            wl3 = np.where(safe, (uu * vr - uv * ur) / dsafe, -1.0)
            feas3 = safe & (wa >= 0.0) & (wl3 >= 0.0) & (wa + wl3 <= 1.0)
            de3 = np.where(feas3, nrm(wsum((None, j_r), (-wa, j_u), (-wl3, j_v))), np.inf)
            # two-ink fallbacks (L with B, L with A); for A: r - u and v - u
            wl_b = np.clip(vr / vv, 0.0, 1.0)
            de_b = nrm(j_r - wl_b[:, None] * j_v)
            v2 = v - u
            wl_a = np.clip(dot(v2, r - u) / np.maximum(dot(v2, v2), 1e-10), 0.0, 1.0)
            de_a = nrm((j_r - j_u) - wl_a[:, None] * (j_v - j_u))
            de_c = np.minimum(de3, np.minimum(de_a, de_b)).astype(np.float32)
            wl_c = np.where(de_c == de3, wl3, np.where(de_c == de_a, wl_a, wl_b))
            # ridge test: both sides carry clearly less of L than this pixel
            cov_a = np.clip(dot(qa_pa, v2) / np.maximum(dot(v2, v2), 1e-10), 0.0, 1.0)
            cov_b = np.clip(dot(qb_pb, v) / vv, 0.0, 1.0)
            accept = (
                valid
                & (wl_c >= THIN_MIN_COVERAGE)
                & (de_c < fit_tol)
                & ((de_ab - de_c) >= gain_min)
                & (cov_a <= wl_c - 0.12)
                & (cov_b <= wl_c - 0.12)
            )
            if not accept.any():
                continue
            gr = rows[accept]
            better = de_c[accept] < best_de[gr]
            best_de[gr[better]] = de_c[accept][better]
            best_ink[gr[better]] = li[accept][better].astype(np.int16)
            best_wl[gr[better]] = wl_c[accept][better]
        del qa, qb, qa_pa, qb_pb, mix, e, e_i, m_i, d_len, cosang, top, jr_, j_r, j_u, u, r

    del lin, p, jac
    hit = (best_ink >= 0) & (best_ink != labels[ys, xs])
    if not hit.any():
        return
    hy, hx, hk, hw = ys[hit], xs[hit], best_ink[hit], best_wl[hit]
    old = labels[hy, hx].copy()
    need = np.where(hw >= _THIN_STRONG_COVERAGE, _THIN_SUPPORT_NB_STRONG, _THIN_SUPPORT_NB)
    keep = np.ones(hy.size, dtype=bool)
    # Connectivity is judged on the tentative result and pruned until stable (a stub that
    # loses its neighbours loses its support too).
    for _ in range(4):
        labels[hy[keep], hx[keep]] = hk[keep]
        labels[hy[~keep], hx[~keep]] = old[~keep]
        same_nb = np.zeros(hy.size, dtype=np.int16)
        for ddy, ddx in _N8:
            same_nb += _at(labels, hy, hx, ddy, ddx, -1) == hk
        nxt = keep & (same_nb >= need)
        if np.array_equal(nxt, keep):
            break
        keep = nxt
    labels[hy[~keep], hx[~keep]] = old[~keep]
    if not keep.any():
        return
    hy, hx = hy[keep], hx[keep]
    # Protect the recovered structures from the minimum-feature cleanup.
    ridge[hy, hx] = True
    margin[hy, hx] = np.maximum(margin[hy, hx], 6.0)


# ----------------------------------------------------------------------------------------
# Minimum-feature cleanup (islands and pinholes)
# ----------------------------------------------------------------------------------------


def _cleanup_small_regions(
    labels: NDArray[np.int16],
    margin: NDArray[np.float32],
    ridge: NDArray[np.bool_],
    visible: NDArray[np.bool_],
    k_cnt: int,
    params: SpotSeparationParams,
    sigma: float,
    *,
    clean_source: bool = False,
) -> NDArray[np.int16]:
    """
    Merge connected regions below the minimum engravable feature size into their surround.

    A region is kept when the colour evidence for it is strong (high decision margin, or it
    was recovered as a hairline/dot) -- so genuine accent dots survive while JPEG/scan
    speckle and pinholes are absorbed. Regions below `hard_min_feature_px` merge unless the
    source is clean artwork and the region is an unmistakable exact-ink accent.
    """
    min_px = int(params.min_feature_px)
    hard_px = int(params.hard_min_feature_px)
    if min_px <= 1 or labels.size == 0:
        return labels
    h, w = labels.shape
    out = labels.copy()
    keep_margin = max(5.0, 1.5 * sigma + 4.0)
    # Sub-`hard_px` accents are only trusted in clean (noise-free, full-chroma) artwork: in
    # JPEG/scan input isolated high-margin pixels are mostly ringing and dust.
    accent_margin = (
        max(float(params.accent_margin_de), 4.0 * keep_margin) if clean_source else float("inf")
    )
    k3 = np.ones((3, 3), np.uint8)
    for _pass in range(3):
        changed = False
        for k in range(k_cnt):
            mk = (out == k).astype(np.uint8)
            if not mk.any():
                continue
            n, cc, stats, _ = cv2.connectedComponentsWithStats(mk, connectivity=8)
            if n <= 1:
                continue
            small = np.nonzero(stats[1:, cv2.CC_STAT_AREA] < min_px)[0] + 1
            if small.size == 0:
                continue
            for cid in small:
                x0, y0, bw, bh, area = (int(v) for v in stats[cid])
                y1, x1 = max(0, y0 - 1), max(0, x0 - 1)
                y2, x2 = min(h, y0 + bh + 1), min(w, x0 + bw + 1)
                comp = cc[y1:y2, x1:x2] == cid
                ring = (cv2.dilate(comp.astype(np.uint8), k3) > 0) & ~comp
                sub = out[y1:y2, x1:x2]
                nb = sub[ring]
                nb = nb[(nb >= 0) & (nb != k)]
                if nb.size == 0:
                    continue  # isolated element on transparency, or fully same-label ring
                ev_margin = float(np.mean(margin[y1:y2, x1:x2][comp]))
                if area >= hard_px:
                    ev_ridge = float(np.mean(ridge[y1:y2, x1:x2][comp]))
                    if ev_margin >= keep_margin or ev_ridge >= 0.5:
                        continue
                elif ev_margin >= accent_margin:
                    continue
                vals, cnts = np.unique(nb, return_counts=True)
                sub[comp] = int(vals[np.argmax(cnts)])
                changed = True
        if not changed:
            break
    out[~visible] = -1
    return out


# ----------------------------------------------------------------------------------------
# Palette refinement from a separation (EM step)
# ----------------------------------------------------------------------------------------


def confident_core_labels(
    rgb_u8: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    inks_rgb: list[tuple[int, int, int]] | NDArray[np.uint8],
    *,
    chroma_subsampled: bool = False,
    params: SpotSeparationParams | None = None,
) -> NDArray[np.int16]:
    """
    Ink index for pixels that are unambiguously one ink (flat and clearly nearest), else -1.

    This is the first, cheap stage of `separate_spot_colours` (no blend analysis, smoothing
    or cleanup). Screen interiors are what palette refinement needs, so this is enough to
    re-estimate inks at a fraction of the cost of a full separation.
    """
    params = params or SpotSeparationParams()
    ink_rgb = np.asarray(inks_rgb, dtype=np.float32).reshape(-1, 3)
    ink_lab = rgb_to_lab_f32(ink_rgb)
    work = restore_subsampled_chroma(rgb_u8) if chroma_subsampled else rgb_u8
    sigma = estimate_noise_sigma(work, visible) if visible.any() else 0.0
    den, _ = _denoise(work, params.denoise, sigma)
    sigma_eff = estimate_noise_sigma(den, visible) if den is not work else sigma
    _lab, nearest, core = _core_pixels(den, visible, ink_lab, params, sigma_eff)
    return np.where(core, nearest, -1).astype(np.int16)


def refine_inks_from_labels(
    rgb_u8: NDArray[np.uint8],
    labels: NDArray[np.int16],
    inks_rgb: list[tuple[int, int, int]] | NDArray[np.uint8],
    *,
    locked: list[bool] | None = None,
    chroma_subsampled: bool = False,
    max_shift_de: float = 25.0,
) -> list[tuple[int, int, int]]:
    """
    Re-estimate every ink as the robust colour of its screen's interior pixels.

    Palettes from clustering are pulled off the true ink by anti-aliasing blends and JPEG
    shifts. Pixels deep inside a screen (eroded mask) are the purest samples available, so
    their trimmed mean is a better ink estimate. Locked inks are never changed.
    """
    inks = np.asarray(inks_rgb, dtype=np.float32).reshape(-1, 3)
    work = restore_subsampled_chroma(rgb_u8) if chroma_subsampled else rgb_u8
    vis = labels >= 0
    sigma = estimate_noise_sigma(work, vis) if vis.any() else 0.0
    den, _ = _denoise(work, "auto", sigma)
    out: list[tuple[int, int, int]] = []
    k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    k3 = np.ones((3, 3), np.uint8)
    ink_lab = rgb_to_lab_f32(inks)
    for k in range(inks.shape[0]):
        cur = tuple(int(v) for v in np.rint(inks[k]))
        if locked is not None and locked[k]:
            out.append(cur)  # type: ignore[arg-type]
            continue
        mk = (labels == k).astype(np.uint8)
        inner = cv2.erode(mk, k5) > 0
        if np.count_nonzero(inner) < 24:
            inner = cv2.erode(mk, k3) > 0
        if np.count_nonzero(inner) < 6:
            out.append(cur)  # type: ignore[arg-type]
            continue
        pix = den[inner]
        if pix.shape[0] > 400_000:
            pix = pix[:: pix.shape[0] // 400_000 + 1]
        pl = rgb_to_lab_f32(pix.reshape(-1, 1, 3)).reshape(-1, 3)
        med = np.median(pl, axis=0)
        dd = np.linalg.norm(pl - med, axis=1)
        est = pl[dd <= np.quantile(dd, 0.75)].mean(axis=0)
        shift = est - ink_lab[k]
        sn = float(np.linalg.norm(shift))
        if sn > max_shift_de:
            est = ink_lab[k] + shift * (max_shift_de / sn)
        rgb = _lab_to_srgb_u8_single(est)
        out.append(rgb)
    return out


def _lab_to_srgb_u8_single(lab: NDArray[np.float32]) -> tuple[int, int, int]:
    fy = (float(lab[0]) + 16.0) / 116.0
    fx = fy + float(lab[1]) / 500.0
    fz = fy - float(lab[2]) / 200.0

    def finv(f: float) -> float:
        return f**3 if f**3 > _EPS else (116.0 * f - 16.0) / _KAPPA

    xyz = np.array([finv(fx), finv(fy), finv(fz)]) * _WHITE.astype(np.float64)
    lin = np.linalg.solve(_M_RGB2XYZ.astype(np.float64), xyz)
    lin = np.clip(lin, 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    v = np.clip(np.rint(srgb * 255.0), 0, 255).astype(int)
    return int(v[0]), int(v[1]), int(v[2])


# ----------------------------------------------------------------------------------------
# Public entry point
# ----------------------------------------------------------------------------------------


def separate_spot_colours(
    rgb_u8: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    inks_rgb: list[tuple[int, int, int]] | NDArray[np.uint8],
    params: SpotSeparationParams | None = None,
    *,
    chroma_subsampled: bool = False,
    progress: Callable[[float], None] | None = None,
) -> SpotAssignment:
    """
    Assign each visible pixel to exactly one ink. `inks_rgb` order defines label indices.

    `chroma_subsampled` should be True for JPEG (4:2:0 / 4:2:2) sources so colour edges are
    rebuilt from luma before matching.
    """
    params = params or SpotSeparationParams()
    ink_rgb = np.asarray(inks_rgb, dtype=np.float32).reshape(-1, 3)
    k_cnt = ink_rgb.shape[0]
    if k_cnt == 0:
        raise ValueError("At least one ink is required.")
    if k_cnt > 63:
        raise ValueError("At most 63 inks are supported per separation.")
    ink_lab = rgb_to_lab_f32(ink_rgb)
    h, w = rgb_u8.shape[:2]

    work = restore_subsampled_chroma(rgb_u8) if chroma_subsampled else rgb_u8
    sigma = estimate_noise_sigma(work, visible)
    den, den_label = _denoise(work, params.denoise, sigma)
    sigma_eff = estimate_noise_sigma(den, visible) if den is not work else sigma

    labels = np.full((h, w), -1, dtype=np.int16)
    margin = np.zeros((h, w), dtype=np.float32)
    ridge = np.zeros((h, w), dtype=bool)
    residual = np.zeros((h, w), dtype=np.float32)
    tile_core = _tile_core()
    n_ty = max(1, math.ceil(h / tile_core))
    n_tx = max(1, math.ceil(w / tile_core))
    tiles: list[tuple[int, int, int, int, int, int, int, int]] = []
    for ty in range(n_ty):
        for tx in range(n_tx):
            y0, x0 = ty * tile_core, tx * tile_core
            y1, x1 = min(h, y0 + tile_core), min(w, x0 + tile_core)
            py0, px0 = max(0, y0 - TILE_PAD), max(0, x0 - TILE_PAD)
            py1, px1 = min(h, y1 + TILE_PAD), min(w, x1 + TILE_PAD)
            tiles.append((y0, y1, x0, x1, py0, py1, px0, px1))

    def _run(t: tuple[int, int, int, int, int, int, int, int]) -> _TileResult | None:
        _y0, _y1, _x0, _x1, py0, py1, px0, px1 = t
        vis_t = visible[py0:py1, px0:px1]
        if not vis_t.any():
            return None
        return _assign_tile(
            den[py0:py1, px0:px1],
            vis_t,
            ink_rgb,
            ink_lab,
            params,
            sigma_eff,
            chroma_subsampled=chroma_subsampled,
        )

    def _store(t: tuple[int, int, int, int, int, int, int, int], tr: _TileResult | None) -> None:
        y0, y1, x0, x1, py0, _py1, px0, _px1 = t
        if tr is None:
            return
        inner = (slice(y0 - py0, y1 - py0), slice(x0 - px0, x1 - px0))
        labels[y0:y1, x0:x1] = tr.labels[inner]
        margin[y0:y1, x0:x1] = tr.margin[inner]
        ridge[y0:y1, x0:x1] = tr.ridge[inner]
        residual[y0:y1, x0:x1] = tr.residual[inner]

    # Tiles are independent (each carries its own overlap), and the heavy work releases the
    # GIL in numpy/OpenCV, so large repeats are processed on a small thread pool. Results are
    # stitched and progress is reported on the calling thread only.
    workers = min(_tile_workers(), len(tiles))
    done = 0
    if workers <= 1:
        for t in tiles:
            _store(t, _run(t))
            done += 1
            if progress is not None:
                progress(0.85 * done / len(tiles))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_run, t): t for t in tiles}
            for fut in as_completed(futures):
                _store(futures[fut], fut.result())
                done += 1
                if progress is not None:
                    progress(0.85 * done / len(tiles))

    labels = _cleanup_small_regions(
        labels,
        margin,
        ridge,
        visible,
        k_cnt,
        params,
        sigma_eff,
        clean_source=(sigma < 0.8 and not chroma_subsampled),
    )
    if progress is not None:
        progress(1.0)
    conf = np.clip(margin * (255.0 / 12.0), 0, 255).astype(np.uint8)
    conf[~visible] = 0
    return SpotAssignment(
        labels=labels,
        confidence=conf,
        noise_sigma=round(sigma, 3),
        denoise_applied=den_label,
        residual=residual,
    )
