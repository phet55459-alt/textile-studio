"""Evidence-driven ink discovery: add missing inks, prune blend artefacts, auto ink count."""

from __future__ import annotations

import numpy as np
import pytest
from engines.benchmarks.ground_truth import CASES, build_fixture
from engines.palette.analyzer import analyze_image_bytes
from engines.palette.ink_discovery import discover_inks
from engines.separation.spot_separation import rgb_to_lab_f32

CREAM = (238, 230, 208)
NAVY = (28, 52, 110)
RED = (190, 40, 50)
GREEN = (40, 120, 70)
BROWN = (60, 36, 24)  # outline ink: only ever 1.5 px wide


def _design(
    s: int = 4, w: int = 240, h: int = 180
) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    """Solid motifs with thin outlines, anti-aliased by supersampling in linear light."""
    inks = [CREAM, NAVY, RED, GREEN, BROWN]
    yy, xx = np.mgrid[0 : h * s, 0 : w * s].astype(np.float64) / s
    lbl = np.zeros((h * s, w * s), dtype=np.int32)
    d1 = np.hypot(xx - 70, yy - 90)
    lbl[d1 < 45] = 1
    lbl[np.abs(d1 - 45) < 0.75] = 4
    d2 = np.hypot(xx - 170, yy - 70)
    lbl[d2 < 35] = 2
    lbl[np.abs(d2 - 35) < 0.75] = 4
    box = (np.abs(xx - 170) < 30) & (np.abs(yy - 145) < 18)
    lbl[box] = 3
    pal = np.asarray(inks, dtype=np.float64) / 255.0
    lin = np.where(pal <= 0.04045, pal / 12.92, ((pal + 0.055) / 1.055) ** 2.4)
    lo = lin[lbl].reshape(h, s, w, s, 3).mean(axis=(1, 3))
    srgb = np.where(lo <= 0.0031308, lo * 12.92, 1.055 * lo ** (1 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255), 0, 255).astype(np.uint8), inks


def _nearest_de(found: list[tuple[int, int, int]], ink: tuple[int, int, int]) -> float:
    fl = rgb_to_lab_f32(np.asarray(found, np.float32).reshape(-1, 3))
    tl = rgb_to_lab_f32(np.asarray([ink], np.float32).reshape(-1, 3))
    return float(np.min(np.linalg.norm(fl - tl, axis=1)))


def test_discovery_adds_a_missing_solid_ink() -> None:
    rgb, inks = _design()
    vis = np.ones(rgb.shape[:2], dtype=bool)
    start = [CREAM, NAVY, RED, BROWN]  # green box missing
    res = discover_inks(rgb, vis, start)
    assert len(res.inks) == 5
    assert _nearest_de(res.inks, GREEN) < 3.0
    assert res.added and not res.removed
    assert res.labels.shape == rgb.shape[:2]


def test_prune_removes_blend_artefact_but_keeps_thin_outline_ink() -> None:
    rgb, inks = _design()
    vis = np.ones(rgb.shape[:2], dtype=bool)
    blend = tuple(int(round((a + b) / 2)) for a, b in zip(NAVY, CREAM, strict=True))
    start = [*inks, blend]  # the cream/navy anti-aliasing colour as a fake ink
    res = discover_inks(rgb, vis, start)  # type: ignore[arg-type]
    assert blend in res.removed
    assert len(res.inks) == 5
    assert _nearest_de(res.inks, BROWN) < 1.0  # outline ink has no flat area but is kept


def test_fixed_target_swaps_the_weakest_ink_for_a_missing_one() -> None:
    rgb, _inks = _design()
    vis = np.ones(rgb.shape[:2], dtype=bool)
    blend = tuple(int(round((a + b) / 2)) for a, b in zip(RED, CREAM, strict=True))
    start = [CREAM, NAVY, RED, BROWN, blend]  # green missing, blend artefact present
    res = discover_inks(rgb, vis, start, target=5)  # type: ignore[arg-type]
    assert len(res.inks) == 5
    assert _nearest_de(res.inks, GREEN) < 3.0
    assert blend not in res.inks


def test_locked_inks_are_never_pruned() -> None:
    rgb, inks = _design()
    vis = np.ones(rgb.shape[:2], dtype=bool)
    blend = tuple(int(round((a + b) / 2)) for a, b in zip(NAVY, CREAM, strict=True))
    res = discover_inks(rgb, vis, [*inks, blend], locked={blend})  # type: ignore[arg-type,arg-type]
    assert blend in res.inks


@pytest.mark.parametrize("case_id", ["paisley_png"])
def test_auto_ink_count_finds_every_screen_of_a_complex_design(case_id: str) -> None:
    spec = next(c for c in CASES if c.case_id == case_id)
    fx = build_fixture(spec)
    pal = analyze_image_bytes(
        fx.image_bytes, mode="quantized", auto_colour_count=True, strategy="auto"
    )
    found = [(e.rgb_r, e.rgb_g, e.rgb_b) for e in pal.entries]
    assert len(found) == len(fx.inks)  # 8 screens incl. a thin outline and accent dots
    assert max(_nearest_de(found, ink) for ink in fx.inks) < 3.0
    assert pal.target_colour_count == len(found)
    assert sum(e.pixel_count for e in pal.entries) == pal.metadata.analyzed_pixels
