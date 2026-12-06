"""Quantitative reconstruction, SSIM, boundary F-score, and visual diff map metrics."""

from __future__ import annotations

import io
from dataclasses import asdict, dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from engines.palette.quantizer import srgb_to_lab


@dataclass(frozen=True)
class ReconstructionBenchmarkMetrics:
    """Comprehensive quantitative audit comparing reconstructed composite against source artwork."""

    mae_rgb: float
    mse_rgb: float
    psnr_db: float
    ssim: float
    mean_delta_e00: float
    p95_delta_e00: float
    max_delta_e00: float
    pixel_accuracy_de5_pct: float
    pixel_accuracy_de2_pct: float
    boundary_f1: float
    boundary_mean_delta_e00: float
    opaque_source_pixels: int
    covered_pixels: int
    missing_pixels: int
    extra_pixels: int
    overlapping_pixels: int
    per_plate_coverage_pct: list[float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_ssim_rgb(
    ref_rgb: NDArray[np.uint8],
    rec_rgb: NDArray[np.uint8],
    *,
    mask: NDArray[np.bool_] | None = None,
) -> float:
    """
    Compute multi-channel structural similarity (SSIM, Gaussian 11x11 window sigma=1.5).

    Uses fast OpenCV float32 convolutions cleanly without allocating large temporary copies.
    """
    if ref_rgb.shape != rec_rgb.shape:
        raise ValueError(f"SSIM shape mismatch: {ref_rgb.shape} vs {rec_rgb.shape}")
    h, w = ref_rgb.shape[:2]
    if h < 11 or w < 11:
        diff = np.mean(np.abs(ref_rgb.astype(np.float64) - rec_rgb.astype(np.float64))) / 255.0
        return float(max(0.0, min(1.0, 1.0 - diff)))

    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    img1 = ref_rgb.astype(np.float32)
    img2 = rec_rgb.astype(np.float32)

    mu1 = cv2.GaussianBlur(img1, (11, 11), 1.5)
    mu2 = cv2.GaussianBlur(img2, (11, 11), 1.5)
    mu1_sq = mu1 * mu1
    mu2_sq = mu2 * mu2
    mu1_mu2 = mu1 * mu2

    sigma1_sq = cv2.GaussianBlur(img1 * img1, (11, 11), 1.5) - mu1_sq
    sigma2_sq = cv2.GaussianBlur(img2 * img2, (11, 11), 1.5) - mu2_sq
    sigma12 = cv2.GaussianBlur(img1 * img2, (11, 11), 1.5) - mu1_mu2

    num = (2.0 * mu1_mu2 + c1) * (2.0 * sigma12 + c2)
    den = (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2)
    ssim_map = num / np.maximum(den, 1e-6)
    ssim_2d = np.mean(ssim_map, axis=2)

    if mask is not None and np.any(mask):
        val = float(np.mean(ssim_2d[mask]))
    else:
        val = float(np.mean(ssim_2d))
    return float(max(-1.0, min(1.0, val)))


def compute_ciede2000_map(
    ref_rgb: NDArray[np.uint8],
    rec_rgb: NDArray[np.uint8],
    *,
    mask: NDArray[np.bool_],
    chunk_size: int = 120_000,
) -> NDArray[np.float32]:
    """Compute per-pixel CIEDE2000 deviation in chunks to cap peak RAM on large images."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import colour

    h, w = mask.shape
    out = np.zeros((h, w), dtype=np.float32)
    ys, xs = np.nonzero(mask)
    n = len(ys)
    if n == 0:
        return out

    ref_pts = ref_rgb[ys, xs]
    rec_pts = rec_rgb[ys, xs]
    vals = np.empty(n, dtype=np.float32)
    for start in range(0, n, chunk_size):
        end = min(n, start + chunk_size)
        lab1 = srgb_to_lab(ref_pts[start:end])
        lab2 = srgb_to_lab(rec_pts[start:end])
        de = colour.delta_E(lab1, lab2, method="CIE 2000")
        vals[start:end] = np.asarray(de, dtype=np.float32)
    out[ys, xs] = vals
    return out


def compute_boundary_metrics(
    ref_rgb: NDArray[np.uint8],
    rec_rgb: NDArray[np.uint8],
    de_map: NDArray[np.float32],
    *,
    visible_mask: NDArray[np.bool_],
) -> tuple[float, float]:
    """
    Measure edge / fine-stroke structural preservation (`boundary_f1` + `boundary_mean_delta_e00`).

    Compares normalized Sobel luminance/chroma edges within 1px dilation tolerance so crispness
    of veins, outlines, and motif contours is quantified without penalized 0.5px subpixel shifts.
    """
    ref_gray = cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    rec_gray = cv2.cvtColor(rec_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)

    def _edge_mask(g: NDArray[np.float32]) -> NDArray[np.bool_]:
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
        mag = np.hypot(gx, gy)
        return (mag >= 28.0) & visible_mask

    e_ref = _edge_mask(ref_gray)
    e_rec = _edge_mask(rec_gray)
    ref_cnt = int(np.count_nonzero(e_ref))
    rec_cnt = int(np.count_nonzero(e_rec))
    if ref_cnt == 0 and rec_cnt == 0:
        return 1.0, 0.0
    if ref_cnt == 0 or rec_cnt == 0:
        b_de = float(np.mean(de_map[e_ref])) if ref_cnt > 0 else 0.0
        return 0.0, b_de

    kernel = np.ones((3, 3), dtype=np.uint8)
    e_ref_dil = cv2.dilate(e_ref.astype(np.uint8), kernel) > 0
    e_rec_dil = cv2.dilate(e_rec.astype(np.uint8), kernel) > 0

    tp_rec = int(np.count_nonzero(e_rec & e_ref_dil))
    tp_ref = int(np.count_nonzero(e_ref & e_rec_dil))
    precision = tp_rec / max(1, rec_cnt)
    recall = tp_ref / max(1, ref_cnt)
    f1 = (2.0 * precision * recall) / max(1e-9, precision + recall)
    b_de = float(np.mean(de_map[e_ref])) if np.any(e_ref) else 0.0
    return float(f1), b_de


def render_reconstruction_diff_map_png(
    ref_rgb: NDArray[np.uint8],
    rec_rgb: NDArray[np.uint8],
    de_map: NDArray[np.float32],
    *,
    visible_mask: NDArray[np.bool_],
) -> bytes:
    """
    Generate an amplified visual difference heatmap PNG showing where reconstruction diverges.

    - Green/Cyan tint = low deviation (ΔE00 <= 2.3)
    - Amber/Orange = moderate deviation (2.3 < ΔE00 <= 8.0)
    - Bright Magenta/Red = high deviation or missing thin feature (ΔE00 > 8.0)
    """
    h, w = visible_mask.shape
    base_gray = cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2GRAY)
    canvas = np.stack([base_gray, base_gray, base_gray], axis=2).astype(np.float32) * 0.28

    de = np.where(visible_mask, de_map, 0.0)
    low = np.clip(de / 4.0, 0.0, 1.0)
    high = np.clip((de - 4.0) / 10.0, 0.0, 1.0)

    # Colour ramp: dark slate -> cyan-green -> amber -> crimson-magenta
    heat = np.zeros((h, w, 3), dtype=np.float32)
    heat[:, :, 0] = np.where(de > 0.5, 40.0 + 215.0 * low, 0.0)
    heat[:, :, 1] = np.where(de > 0.5, 210.0 * (1.0 - high), 0.0)
    heat[:, :, 2] = np.where(de > 8.0, 160.0 * high, 60.0 * (1.0 - low))

    blend = np.where(
        visible_mask & (de > 0.4), np.clip(0.35 + 0.55 * low, 0.0, 0.9), 0.0
    )[:, :, None]
    out_rgb = np.clip(np.rint(canvas * (1.0 - blend) + heat * blend), 0, 255).astype(np.uint8)

    # Mark missing opaque pixels in stark bright yellow-red
    rec_missing = visible_mask & (np.max(rec_rgb, axis=2) == 0) & (np.max(ref_rgb, axis=2) > 0)
    if np.any(rec_missing):
        out_rgb[rec_missing] = [255, 40, 220]

    buf = io.BytesIO()
    Image.fromarray(out_rgb).save(buf, format="PNG")
    return buf.getvalue()


def evaluate_reconstruction(
    *,
    source_rgb: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    reconstructed_rgba: NDArray[np.uint8],
    plate_masks_u8: list[NDArray[np.uint8]],
) -> tuple[ReconstructionBenchmarkMetrics, bytes]:
    """Compute complete quantitative validation report + visual difference heatmap PNG."""
    h, w = visible_mask.shape
    rec_rgb = reconstructed_rgba[:, :, :3]
    rec_alpha = reconstructed_rgba[:, :, 3]
    rec_visible = rec_alpha > 0

    opaque_cnt = int(np.count_nonzero(visible_mask))
    covered_cnt = int(np.count_nonzero(visible_mask & rec_visible))
    missing_cnt = int(np.count_nonzero(visible_mask & ~rec_visible))
    extra_cnt = int(np.count_nonzero(~visible_mask & rec_visible))

    mask_sum = np.zeros((h, w), dtype=np.int32)
    per_plate_cov: list[float] = []
    nonzero_masks = 0
    for m_u8 in plate_masks_u8:
        active = m_u8 > 0
        mask_sum += active.astype(np.int32)
        px_cov = float(np.sum(m_u8.astype(np.float64) / 255.0))
        per_plate_cov.append(round((px_cov / max(1, opaque_cnt)) * 100.0, 2))
        if np.any(active):
            nonzero_masks += 1
    # Note: for soft alpha feathering along boundaries, >1 active mask indicates fractional overlap
    overlap_cnt = int(np.count_nonzero(mask_sum > 1))

    if opaque_cnt > 0:
        diff = (
            source_rgb[visible_mask].astype(np.float64)
            - rec_rgb[visible_mask].astype(np.float64)
        )
        mae = float(np.mean(np.abs(diff)))
        mse = float(np.mean(diff * diff))
    else:
        mae = 0.0
        mse = 0.0
    psnr = float(20.0 * np.log10(255.0 / max(1e-6, np.sqrt(mse)))) if mse > 1e-12 else 99.0

    ssim = compute_ssim_rgb(source_rgb, rec_rgb, mask=visible_mask)
    de_map = compute_ciede2000_map(source_rgb, rec_rgb, mask=visible_mask)
    vis_de = de_map[visible_mask]
    if vis_de.size > 0:
        mean_de = float(np.mean(vis_de))
        p95_de = float(np.percentile(vis_de, 95))
        max_de = float(np.max(vis_de))
        acc_de5 = float(np.count_nonzero(vis_de <= 5.0) / vis_de.size * 100.0)
        acc_de2 = float(np.count_nonzero(vis_de <= 2.3) / vis_de.size * 100.0)
    else:
        mean_de = p95_de = max_de = 0.0
        acc_de5 = acc_de2 = 100.0

    boundary_f1, boundary_de = compute_boundary_metrics(
        source_rgb, rec_rgb, de_map, visible_mask=visible_mask
    )
    diff_png = render_reconstruction_diff_map_png(
        source_rgb, rec_rgb, de_map, visible_mask=visible_mask
    )

    return (
        ReconstructionBenchmarkMetrics(
            mae_rgb=round(mae, 3),
            mse_rgb=round(mse, 2),
            psnr_db=round(psnr, 2),
            ssim=round(ssim, 4),
            mean_delta_e00=round(mean_de, 2),
            p95_delta_e00=round(p95_de, 2),
            max_delta_e00=round(max_de, 2),
            pixel_accuracy_de5_pct=round(acc_de5, 2),
            pixel_accuracy_de2_pct=round(acc_de2, 2),
            boundary_f1=round(boundary_f1, 4),
            boundary_mean_delta_e00=round(boundary_de, 2),
            opaque_source_pixels=opaque_cnt,
            covered_pixels=covered_cnt,
            missing_pixels=missing_cnt,
            extra_pixels=extra_cnt,
            overlapping_pixels=overlap_cnt,
            per_plate_coverage_pct=per_plate_cov,
        ),
        diff_png,
    )
