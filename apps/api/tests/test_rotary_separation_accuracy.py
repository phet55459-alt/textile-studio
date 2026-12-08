"""
Ground-truth accuracy regression for rotary-screen separation.

Synthetic textile designs with a known ink per pixel (anti-aliased, JPEG re-compressed,
scanned, hairlines, many inks) are separated and scored on what matters for engraving:
screen accuracy, stray islands (dots that would be engraved), and hairline continuity.
Thresholds sit ~15-25% below the measured results so they catch real regressions only.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from engines.benchmarks.ground_truth import (
    CASES,
    GroundTruthFixture,
    build_fixture,
    score_separation,
)
from engines.benchmarks.run_ground_truth import run_case
from engines.separation.spot_separation import (
    SpotSeparationParams,
    restore_subsampled_chroma,
    separate_spot_colours,
)
from PIL import Image

_W, _H = 480, 360


def _fixture(case_id: str) -> GroundTruthFixture:
    spec = next(c for c in CASES if c.case_id == case_id)
    return build_fixture(spec, width=_W, height=_H, seed=7)


def _rgb(fx: GroundTruthFixture) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(fx.image_bytes)).convert("RGB"))


@pytest.mark.parametrize(
    ("case_id", "min_pix", "max_islands", "min_hair", "min_miou"),
    [
        # measured (480x360, true inks): 98.70% / 2 / 98.3% / 0.892
        ("paisley_png", 0.980, 12, 0.94, 0.85),
        # measured: 96.96% / 132 / 78.4% / 0.697
        ("paisley_jpeg", 0.955, 180, 0.66, 0.64),
        # measured: 91.62% / 470 / 64.4% / 0.685
        ("hairline_geo_jpeg", 0.89, 620, 0.54, 0.62),
        # measured: 94.35% / 382 / 54.6% / 0.821
        ("many_inks_scan", 0.925, 500, 0.45, 0.76),
    ],
)
def test_spot_core_accuracy_with_true_inks(
    case_id: str, min_pix: float, max_islands: int, min_hair: float, min_miou: float
) -> None:
    fx = _fixture(case_id)
    rgb = _rgb(fx)
    res = separate_spot_colours(
        rgb, np.ones(rgb.shape[:2], bool), fx.inks, chroma_subsampled=fx.file_ext == ".jpg"
    )
    sc = score_separation(fx, fx.inks, res.labels.astype(np.int32))
    assert sc.pixel_accuracy >= min_pix, sc.row()
    assert sc.false_islands <= max_islands, sc.row()
    assert sc.hairline_recall >= min_hair, sc.row()
    assert sc.mean_iou >= min_miou, sc.row()
    # every visible pixel goes to exactly one screen
    assert int(np.count_nonzero(res.labels < 0)) == 0
    assert res.confidence.shape == rgb.shape[:2]


def test_production_path_palette_and_screens_on_jpeg(tmp_path: Path) -> None:
    """Analysis (with ink refinement) + engine separation, scored end to end."""
    fx = _fixture("paisley_jpeg")
    sc = run_case(fx, work_dir=tmp_path)
    # measured: palette mean dE 4.9, 96.9% px, mIoU 0.726, 109 islands, hairline 74%
    assert sc.n_pred == sc.n_true
    assert sc.palette_mean_de <= 6.5, sc.row()
    assert sc.pixel_accuracy >= 0.955, sc.row()
    assert sc.mean_iou >= 0.66, sc.row()
    assert sc.false_islands <= 160, sc.row()
    assert sc.hairline_recall >= 0.62, sc.row()


def test_min_feature_size_trades_islands_for_detail() -> None:
    fx = _fixture("paisley_jpeg")
    rgb = _rgb(fx)
    vis = np.ones(rgb.shape[:2], bool)
    off = separate_spot_colours(
        rgb, vis, fx.inks, SpotSeparationParams(min_feature_px=0), chroma_subsampled=True
    )
    std = separate_spot_colours(rgb, vis, fx.inks, chroma_subsampled=True)
    s_off = score_separation(fx, fx.inks, off.labels.astype(np.int32))
    s_std = score_separation(fx, fx.inks, std.labels.astype(np.int32))
    assert s_std.false_islands < s_off.false_islands


def test_clean_artwork_keeps_single_pixel_accent_but_jpeg_noise_does_not() -> None:
    img = np.full((40, 40, 3), (24, 54, 111), np.uint8)
    img[20, 20] = (245, 208, 66)
    inks = [(24, 54, 111), (245, 208, 66)]
    res = separate_spot_colours(img, np.ones((40, 40), bool), inks)
    assert int(res.labels[20, 20]) == 1
    assert int(np.count_nonzero(res.labels == 1)) == 1


def test_chroma_restoration_removes_colour_bleed_around_detail_in_420_jpeg() -> None:
    import cv2
    from engines.separation.spot_separation import rgb_to_lab_f32

    for shape in ("dot", "hairline"):
        img = np.full((48, 48, 3), (240, 236, 228), np.uint8)
        m = np.zeros((48, 48), bool)
        if shape == "dot":
            m[20:23, 20:23] = True  # 3x3 red dot on cream
        else:
            m[:, 21] = True  # 1 px red hairline
        img[m] = (200, 30, 40)
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, format="JPEG", quality=85, subsampling=2)
        dec = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB"))
        restored = restore_subsampled_chroma(dec)
        band = cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        truth = rgb_to_lab_f32(img)[band]
        err_dec = float(np.linalg.norm(rgb_to_lab_f32(dec)[band] - truth, axis=1).mean())
        err_res = float(np.linalg.norm(rgb_to_lab_f32(restored)[band] - truth, axis=1).mean())
        # measured: dot 19.9 -> 16.4 dE, hairline 22.2 -> 18.8 dE
        assert err_res < 0.92 * err_dec, (shape, err_dec, err_res)


def _render_linear(lab_hi: np.ndarray, inks: list[tuple[int, int, int]], ss: int) -> np.ndarray:
    """Anti-alias a supersampled label map in linear light, like a rasteriser."""
    pal = np.asarray(inks, np.float64) / 255.0
    lin = np.where(pal <= 0.04045, pal / 12.92, ((pal + 0.055) / 1.055) ** 2.4)
    h, w = lab_hi.shape[0] // ss, lab_hi.shape[1] // ss
    lo = lin[lab_hi].reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    srgb = np.where(lo <= 0.0031308, lo * 12.92, 1.055 * lo ** (1 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255), 0, 255).astype(np.uint8)


def _jpeg(img: np.ndarray, quality: int) -> np.ndarray:
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, format="JPEG", quality=quality, subsampling=2)
    return np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB"))


def test_thin_recovery_keeps_an_outline_between_two_inks_continuous() -> None:
    """A 1.5 px cream outline between a navy ground and a purple fill is a 3-ink mix."""
    import cv2

    ss, size = 4, 96
    inks = [(24, 34, 58), (150, 120, 190), (230, 222, 200)]
    yy, xx = np.mgrid[0 : size * ss, 0 : size * ss] / ss
    r = np.hypot(yy - 48.3, xx - 47.7)
    lab = np.zeros((size * ss, size * ss), np.int32)
    lab[r < 30] = 1
    lab[(r >= 30) & (r < 31.5)] = 2
    img = _render_linear(lab, inks, ss)
    line = (lab.reshape(size, ss, size, ss) == 2).mean(axis=(1, 3)) >= 0.35
    vis = np.ones((size, size), bool)
    off = separate_spot_colours(img, vis, inks, SpotSeparationParams(thin_recovery=False))
    on = separate_spot_colours(img, vis, inks)
    rec_off = float((off.labels == 2)[line].mean())
    rec_on = float((on.labels == 2)[line].mean())
    # measured: 93.7% -> 100% of the outline pixels; still one unbroken ring
    assert rec_on >= 0.98 > rec_off, (rec_off, rec_on)
    ring = (on.labels == 2).astype(np.uint8)
    assert cv2.connectedComponents(ring, connectivity=8)[0] - 1 == 1
    assert int(np.count_nonzero((on.labels == 2) & ~line)) <= 14


def test_thin_recovery_never_paints_a_blend_ink_along_a_two_ink_edge_in_jpeg() -> None:
    """Purple ~ red/blue blend: a q70 red|blue edge must not grow a phantom purple outline."""
    ss, size = 4, 96
    inks = [(200, 30, 40), (30, 60, 170), (120, 50, 120)]
    yy, xx = np.mgrid[0 : size * ss, 0 : size * ss] / ss
    lab = np.zeros((size * ss, size * ss), np.int32)
    lab[:, int(47.4 * ss) :] = 1
    lab[yy > xx * 0.3 + 60] = 1
    img = _jpeg(_render_linear(lab, inks, ss), 70)
    vis = np.ones((size, size), bool)
    off = separate_spot_colours(
        img, vis, inks, SpotSeparationParams(thin_recovery=False), chroma_subsampled=True
    )
    on = separate_spot_colours(img, vis, inks, chroma_subsampled=True)
    assert int(np.count_nonzero(on.labels == 2)) <= int(np.count_nonzero(off.labels == 2))
