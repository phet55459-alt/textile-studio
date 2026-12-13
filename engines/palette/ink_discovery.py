"""
Evidence-driven ink discovery: find the screens a design really needs.

Colour clustering alone gets the ink list of complex rotary designs wrong in two
directions -- it merges small or thin inks (outlines, veins, accent dots) into their
neighbours, and it spends clusters on anti-aliasing blends and compression artefacts.
Either error means manual palette work before a separation can be engraved.

This module checks a candidate palette against the artwork itself, using the rotary spot
separation core:

1. **Add what is missing.** Separate the artwork with the current inks and look at the
   per-pixel explanation residual. Pixels in *flat* areas (all 8 neighbours within the
   noise level) that no ink explains are real, solid colour the palette lacks; their
   dominant colours (mean-shift modes) become new inks. Edge pixels never create inks --
   they are blends, ringing or JPEG block shifts.
2. **Remove what is redundant.** An ink is worth a screen only if removing it would leave
   pixels unexplained: flat pixels with no other ink close by, or edge pixels that are not
   a physical blend (linear-light or gamma-space mix) of two inks that meet there. Blend
   artefacts and near-duplicates leave almost nothing unexplained and are pruned; thin
   outline inks and small accent dots are kept even though they have no flat area.

With a fixed ink count the weakest inks are swapped out for stronger candidates; in auto
mode the palette grows and shrinks until every remaining ink earns its screen.
Ground-truth results (8 complex designs, PNG/JPEG/scan/fabric): see docs/QA_REPORT.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

logger = logging.getLogger(__name__)

# Flatness: max dE to any 8-neighbour, max(base, k * sigma + c) on the denoised image.
_FLAT_BASE_DE = 4.0
_FLAT_SIGMA_K = 3.5
_FLAT_SIGMA_C = 1.5
# A flat pixel is unexplained when no ink is within this distance.
_UNEXPLAINED_BASE_DE = 5.0
_UNEXPLAINED_SIGMA_K = 2.5
_UNEXPLAINED_SIGMA_C = 3.5
# Edge pixels must be further than this from every single ink and every local blend.
_EDGE_BASE_DE = 14.0
# New inks must be at least this far from existing ones (lossy = JPEG or noisy scan,
# where whole compression blocks shift by ~5-8 dE and must not become screens).
_MIN_NEW_DE_CLEAN = 6.0
_MIN_NEW_DE_LOSSY = 10.0
_MODE_RADIUS_DE = 5.0
# Minimum evidence (pixels) for an ink to earn a screen.
_MIN_MASS_FRACTION = 0.0003
_MIN_MASS_PIXELS = 40
_MAX_ADD_PER_PASS = 8
_DISCOVERY_PASSES = 2
# Above this share of unexplained flat pixels the artwork is continuous-tone.
_MAX_UNEXPLAINED_FRACTION = 0.25
MAX_DISCOVERED_INKS = 24


@dataclass
class InkDiscoveryResult:
    inks: list[tuple[int, int, int]]
    labels: NDArray[np.int16]  # proxy label map for `inks` (-1 = not visible)
    added: list[tuple[int, int, int]] = field(default_factory=list)
    removed: list[tuple[int, int, int]] = field(default_factory=list)
    noise_sigma: float = 0.0


def _flat_map(lab: NDArray[np.float32]) -> NDArray[np.float32]:
    h, w = lab.shape[:2]
    pad = np.pad(lab, ((1, 1), (1, 1), (0, 0)), mode="edge")
    out = np.zeros((h, w), np.float32)
    for dy in range(3):
        for dx in range(3):
            if dy == 1 and dx == 1:
                continue
            out = np.maximum(out, np.linalg.norm(pad[dy : dy + h, dx : dx + w] - lab, axis=2))
    return out


def _colour_modes(
    pts: NDArray[np.float32], radius: float, min_mass: float, max_modes: int
) -> list[tuple[NDArray[np.float32], float]]:
    """Greedy mean-shift: dominant Lab colours with at least `min_mass` pixels."""
    out: list[tuple[NDArray[np.float32], float]] = []
    if pts.shape[0] < min_mass:
        return out
    scale = 1.0
    if pts.shape[0] > 200_000:
        step = pts.shape[0] // 200_000 + 1
        pts = pts[::step]
        scale = float(step)
    pts = pts.astype(np.float32)
    alive = np.ones(pts.shape[0], dtype=bool)
    for _ in range(max_modes * 3):
        p = pts[alive]
        if p.shape[0] * scale < min_mass:
            break
        q = np.floor(p / radius).astype(np.int64)
        q -= q.min(axis=0)
        dims = q.max(axis=0) + 1
        cell = (q[:, 0] * dims[1] + q[:, 1]) * dims[2] + q[:, 2]
        best = int(np.argmax(np.bincount(cell)))
        c = p[cell == best].mean(axis=0)
        for _ in range(10):
            sel = np.linalg.norm(p - c, axis=1) <= radius
            c2 = p[sel].mean(axis=0)
            moved = float(np.linalg.norm(c2 - c))
            c = c2
            if moved < 0.05:
                break
        d_all = np.linalg.norm(pts - c, axis=1)
        mass = float(np.count_nonzero(alive & (d_all <= radius))) * scale
        alive &= d_all > radius * 1.6
        if mass >= min_mass:
            out.append((c.astype(np.float32), mass))
            if len(out) >= max_modes:
                break
    return out


def _to_linear(rgb01: NDArray[np.floating[Any]]) -> NDArray[np.floating[Any]]:
    return np.where(rgb01 <= 0.04045, rgb01 / 12.92, ((rgb01 + 0.055) / 1.055) ** 2.4)


def _blend_distance(
    p_rgb: NDArray[np.float32],
    p_lab: NDArray[np.float32],
    a_rgb: NDArray[np.float32],
    b_rgb: NDArray[np.float32],
) -> NDArray[np.float32]:
    """dE from each pixel to the closest physical mix of inks a and b (two mixing models)."""
    from engines.separation.spot_separation import rgb_to_lab_f32

    best = np.full(p_rgb.shape[0], np.inf, dtype=np.float32)
    for linear in (True, False):
        p = p_rgb / 255.0
        a = a_rgb / 255.0
        b = b_rgb / 255.0
        if linear:
            p, a, b = _to_linear(p), _to_linear(a), _to_linear(b)
        ab = b - a
        t = np.clip(((p - a) @ ab) / max(float(ab @ ab), 1e-9), 0.0, 1.0)
        mix = a + t[:, None] * ab
        if linear:
            mix = np.where(
                mix <= 0.0031308,
                mix * 12.92,
                1.055 * np.power(np.clip(mix, 0.0, None), 1 / 2.4) - 0.055,
            )
        m_lab = rgb_to_lab_f32(
            np.clip(mix * 255.0, 0, 255).astype(np.float32).reshape(-1, 1, 3)
        ).reshape(-1, 3)
        best = np.minimum(best, np.linalg.norm(p_lab - m_lab, axis=1).astype(np.float32))
    return best


def _prune(
    *,
    lab: NDArray[np.float32],
    rgb_f: NDArray[np.float32],
    labels: NDArray[np.int16],
    flat: NDArray[np.bool_],
    inks: list[tuple[int, int, int]],
    protected: set[tuple[int, int, int]],
    flat_explain_de: float,
    edge_de: float,
    min_mass: float,
    target: int | None,
) -> tuple[list[tuple[int, int, int]], NDArray[np.int16]]:
    """Greedily remove the ink whose loss leaves the fewest unexplained pixels."""
    from engines.separation.spot_separation import rgb_to_lab_f32

    k_cnt = len(inks)
    ink_lab = rgb_to_lab_f32(np.asarray(inks, np.float32).reshape(-1, 3))
    ink_rgb = np.asarray(inks, dtype=np.float32)
    alive = np.ones(k_cnt, dtype=bool)
    lbl = labels.copy()
    fy, fx = np.nonzero(flat & (lbl >= 0))
    step = fy.size // 300_000 + 1 if fy.size > 300_000 else 1
    fy, fx = fy[::step], fx[::step]
    d_flat = np.linalg.norm(lab[fy, fx][:, None, :] - ink_lab[None], axis=2)
    ey, ex = np.nonzero(~flat & (lbl >= 0))
    edge_step = ey.size // 200_000 + 1 if ey.size > 200_000 else 1
    if edge_step > 1:
        ey, ex = ey[::edge_step], ex[::edge_step]
    k7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))

    def edge_value(i: int, idx: NDArray[np.int64]) -> float:
        sel = lbl[ey, ex] == i
        if not np.any(sel):
            return 0.0
        reg = (lbl == i).astype(np.uint8)
        ring = (cv2.dilate(reg, k7) > 0) & (reg == 0) & (lbl >= 0)
        nb = np.bincount(lbl[ring], minlength=k_cnt).astype(np.float64)
        nb[i] = 0.0
        neigh = [int(j) for j in idx if j != i and nb[j] >= max(3.0, 0.02 * nb.sum())]
        others = [int(j) for j in idx if j != i]
        pe = lab[ey[sel], ex[sel]]
        alt = np.min(np.linalg.norm(pe[:, None, :] - ink_lab[others][None], axis=2), axis=1)
        prgb = rgb_f[ey[sel], ex[sel]]
        for a_i in range(len(neigh)):
            for b_i in range(a_i + 1, len(neigh)):
                alt = np.minimum(
                    alt, _blend_distance(prgb, pe, ink_rgb[neigh[a_i]], ink_rgb[neigh[b_i]])
                )
        return float(np.count_nonzero(alt > edge_de)) * edge_step

    while True:
        idx = np.nonzero(alive)[0]
        removable = [int(i) for i in idx if inks[int(i)] not in protected]
        if len(idx) <= 2 or not removable:
            break
        if target is not None and len(idx) <= target:
            break
        dd = d_flat[:, idx]
        nearest = idx[np.argmin(dd, axis=1)]
        second = np.partition(dd, 1, axis=1)[:, 1]
        flat_val = (
            np.bincount(nearest[second > flat_explain_de], minlength=k_cnt).astype(np.float64)
            * step
        )
        # Lazy exact minimum: the edge term only adds, so stop once the next ink's flat
        # value alone exceeds the best total found so far.
        best_i, best_v = -1, np.inf
        for i in sorted(removable, key=lambda j: flat_val[j]):
            if flat_val[i] >= best_v:
                break
            v = flat_val[i] + edge_value(i, idx)
            if v < best_v:
                best_i, best_v = i, v
        if best_i < 0 or (target is None and best_v >= min_mass):
            break
        alive[best_i] = False
        rem = np.nonzero(alive)[0]
        moved = lbl == best_i
        if np.any(moved):
            dd2 = np.linalg.norm(lab[moved][:, None, :] - ink_lab[rem][None], axis=2)
            lbl[moved] = rem[np.argmin(dd2, axis=1)].astype(np.int16)
    keep = np.nonzero(alive)[0]
    remap = np.full(k_cnt, -1, dtype=np.int16)
    remap[keep] = np.arange(keep.size, dtype=np.int16)
    out_lbl = np.where(lbl >= 0, remap[np.clip(lbl, 0, None)], -1).astype(np.int16)
    return [inks[int(i)] for i in keep], out_lbl


def discover_inks(
    rgb: NDArray[np.uint8],
    visible: NDArray[np.bool_],
    inks: list[tuple[int, int, int]],
    *,
    chroma_subsampled: bool = False,
    target: int | None = None,
    locked: set[tuple[int, int, int]] | None = None,
    max_inks: int = MAX_DISCOVERED_INKS,
) -> InkDiscoveryResult:
    """
    Add missing inks and prune redundant ones (see module docstring).

    `target` keeps exactly that many inks (the weakest are swapped out); None lets the
    count follow the evidence. `locked` inks are never removed. Intended for a <= 1 MP
    proxy of the artwork.
    """
    from engines.separation.spot_separation import (
        SpotSeparationParams,
        _denoise,
        _lab_to_srgb_u8_single,
        estimate_noise_sigma,
        restore_subsampled_chroma,
        rgb_to_lab_f32,
        separate_spot_colours,
    )

    params = SpotSeparationParams(min_feature_px=0)
    locked = set(locked or ())
    current: list[tuple[int, int, int]] = list(
        dict.fromkeys((int(c[0]), int(c[1]), int(c[2])) for c in inks)
    )
    if not np.any(visible) or not current:
        return InkDiscoveryResult(inks=current, labels=np.full(visible.shape, -1, dtype=np.int16))
    work = restore_subsampled_chroma(rgb) if chroma_subsampled else rgb
    s_raw = estimate_noise_sigma(work, visible)
    den, _ = _denoise(work, "auto", s_raw)
    sigma = estimate_noise_sigma(den, visible) if den is not work else s_raw
    lab = rgb_to_lab_f32(den)
    flat_thr = max(_FLAT_BASE_DE, _FLAT_SIGMA_K * sigma + _FLAT_SIGMA_C)
    unexpl_thr = max(_UNEXPLAINED_BASE_DE, _UNEXPLAINED_SIGMA_K * sigma + _UNEXPLAINED_SIGMA_C)
    edge_thr = max(_EDGE_BASE_DE, 3.0 * sigma + 8.0)
    flat = (_flat_map(lab) < flat_thr) & visible
    lossy = chroma_subsampled or sigma > 0.5
    min_new = _MIN_NEW_DE_LOSSY if lossy else _MIN_NEW_DE_CLEAN
    min_mass = max(float(_MIN_MASS_PIXELS), _MIN_MASS_FRACTION * float(np.count_nonzero(visible)))
    original = list(current)
    labels: NDArray[np.int16] | None = None

    for _ in range(_DISCOVERY_PASSES):
        if len(current) > 63:
            break
        sep = separate_spot_colours(
            rgb, visible, current, params, chroma_subsampled=chroma_subsampled
        )
        labels = sep.labels
        if sep.residual is None or len(current) >= max_inks:
            break
        ink_lab = rgb_to_lab_f32(np.asarray(current, np.float32).reshape(-1, 3))
        unexplained = flat & (sep.residual > unexpl_thr)
        n_flat = max(1, int(np.count_nonzero(flat)))
        if int(np.count_nonzero(unexplained)) > _MAX_UNEXPLAINED_FRACTION * n_flat:
            # Continuous tone (gradients, photos): no finite ink set explains it, so
            # adding inks would only chase the gradient. Keep the clustering palette.
            break
        added: list[tuple[int, int, int]] = []
        added_lab: list[NDArray[np.float32]] = []
        for c, _mass in _colour_modes(
            lab[unexplained], _MODE_RADIUS_DE, min_mass, _MAX_ADD_PER_PASS
        ):
            ref = np.vstack([ink_lab, *added_lab]) if added_lab else ink_lab
            if float(np.min(np.linalg.norm(ref - c, axis=1))) < min_new:
                continue
            rgb_c = _lab_to_srgb_u8_single(c)
            if rgb_c in current or rgb_c in added:
                continue
            added.append(rgb_c)
            added_lab.append(c[None, :])
        if not added:
            break
        current = current + added[: max(0, max_inks - len(current))]
        labels = None
    if labels is None:
        labels = separate_spot_colours(
            rgb, visible, current, params, chroma_subsampled=chroma_subsampled
        ).labels

    protected = set(locked)
    pruned, labels = _prune(
        lab=lab,
        rgb_f=den.astype(np.float32),
        labels=labels,
        flat=flat,
        inks=current,
        protected=protected,
        flat_explain_de=max(unexpl_thr, min_new),
        edge_de=edge_thr,
        min_mass=min_mass,
        target=target,
    )
    added_final = [c for c in pruned if c not in original]
    removed = [c for c in original if c not in pruned]
    logger.debug(
        "Ink discovery: %d -> %d inks (added %d, removed %d, sigma %.2f).",
        len(original),
        len(pruned),
        len(added_final),
        len(removed),
        sigma,
    )
    return InkDiscoveryResult(
        inks=pruned,
        labels=labels,
        added=added_final,
        removed=removed,
        noise_sigma=float(sigma),
    )
