"""Smooth edges retouch: jagged outlines become curves, screens stay an exact partition."""

import math

import numpy as np
import pytest
import pyvips  # type: ignore[import-untyped]
from engines.separation import (
    EditablePlateState,
    SeparationEngineError,
    apply_operation_to_plate_states,
    decode_plate_mask_alpha_png,
)
from engines.separation import editor as editor_mod
from engines.separation.editor import build_label_map, smooth_label_edges

W, H = 160, 120


def _png(mask: np.ndarray) -> bytes:
    u8 = np.where(mask, np.uint8(255), np.uint8(0))
    h, w = mask.shape
    return bytes(
        pyvips.Image.new_from_memory(u8.tobytes(), w, h, 1, "uchar").write_to_buffer(".png")
    )


def _states(labels: np.ndarray, *, locked: tuple[int, ...] = ()) -> list[EditablePlateState]:
    n = int(labels.max()) + 1
    return [
        EditablePlateState(
            plate_id=f"p{i}",
            palette_entry_id=None,
            name=f"Screen {i}",
            colour_hex="#112233",
            rgb_r=17,
            rgb_g=34,
            rgb_b=51,
            is_visible=True,
            sort_order=i,
            swatch_metadata_json={"locked": True} if i in locked else {},
            mask_png_bytes=_png(labels == i),
        )
        for i in range(n)
    ]


def _labels_of(states: list[EditablePlateState], w: int = W, h: int = H) -> np.ndarray:
    masks = [
        decode_plate_mask_alpha_png(s.mask_png_bytes, expected_width=w, expected_height=h) > 0
        for s in states
    ]
    stack = np.stack(masks).astype(np.int32)
    assert int(stack.sum(axis=0).max()) <= 1, "a pixel prints on two screens"
    return build_label_map(states, canvas_width=w, canvas_height=h)


def _jagged_disc(rng: np.random.Generator, label: int = 1) -> np.ndarray:
    """A big disc on ground 0 whose outline has one-pixel stair jitter, like an enlarged scan."""
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.hypot(xx - 80, yy - 60)
    jitter = rng.integers(-1, 2, size=(H, W)) * (np.abs(r - 40) < 1.5)
    lab = np.zeros((H, W), np.int16)
    lab[(r + jitter) < 40] = label
    return lab


def _roughness(mask: np.ndarray) -> int:
    """Boundary length in pixel edges: jitter adds edges, a smooth curve has the fewest."""
    m = mask.astype(np.int8)
    return int(np.abs(np.diff(m, axis=0)).sum() + np.abs(np.diff(m, axis=1)).sum())


def test_smoothing_removes_stair_jitter_and_keeps_the_area() -> None:
    lab = _jagged_disc(np.random.default_rng(3))
    out = smooth_label_edges(lab, strength=1.2)
    before, after = _roughness(lab == 1), _roughness(out == 1)
    assert after < before * 0.85, (before, after)
    # a smooth circle of radius 40 has about 8 * 40 = 320 axis-aligned edge units
    assert after < 360
    area0, area1 = int((lab == 1).sum()), int((out == 1).sum())
    assert abs(area1 - area0) / area0 < 0.02
    # nothing far from the outline moves
    yy, xx = np.mgrid[0:H, 0:W]
    far = np.abs(np.hypot(xx - 80, yy - 60) - 40) > 5
    assert np.array_equal(out[far], lab[far])


def test_straight_edges_stay_where_they_are() -> None:
    lab = np.zeros((H, W), np.int16)
    lab[30:90, 40:120] = 1
    out = smooth_label_edges(lab, strength=2.0)
    # straight edges away from the corners do not move at all
    assert np.array_equal(out[30:90, 50:110], lab[30:90, 50:110])
    assert np.array_equal(out[40:80, 30:130], lab[40:80, 30:130])


def test_fine_lines_rules_and_dots_survive_when_kept() -> None:
    lab = np.zeros((H, W), np.int16)
    lab[60, 10:150] = 1  # a hairline across the ground
    lab[20:23, 10:150] = 2  # a 3 px rule
    lab[100, 50] = 3  # a single-pixel dot
    out = smooth_label_edges(lab, strength=1.5)
    assert np.array_equal(out == 1, lab == 1)
    # the rule keeps its full width; only its square end corners round off
    assert np.array_equal(out[:, 15:145] == 2, lab[:, 15:145] == 2)
    assert int((lab == 2).sum()) - int((out == 2).sum()) <= 12
    assert out[100, 50] == 3
    # without protection the same blur erases the hairline and the dot
    raw = smooth_label_edges(lab, strength=1.5, keep_fine_detail=False)
    assert int((raw == 1).sum()) < int((lab == 1).sum()) // 2
    assert int((raw == 3).sum()) == 0


def test_target_scope_moves_only_that_screens_outline() -> None:
    rng = np.random.default_rng(5)
    lab = _jagged_disc(rng)
    # a second jagged screen that touches ground but not the disc
    yy, xx = np.mgrid[0:H, 0:W]
    lab[(np.abs(yy - 10 + rng.integers(-1, 2, size=(H, W))) < 4) & (xx > 20)] = 2
    out = smooth_label_edges(lab, strength=1.2, target=1)
    changed = out != lab
    assert changed.any()
    assert np.all((lab[changed] == 1) | (out[changed] == 1))
    assert np.array_equal(out == 2, lab == 2)


def test_locked_screens_never_lose_or_gain_pixels() -> None:
    lab = _jagged_disc(np.random.default_rng(7))
    lab[55:65, 30:45] = 2  # a locked block crossing the outline
    out = smooth_label_edges(lab, strength=2.0, locked={2})
    assert np.array_equal(out == 2, lab == 2)
    out_ground_locked = smooth_label_edges(lab, strength=2.0, locked={0})
    assert np.array_equal(out_ground_locked == 0, lab == 0)


def test_brush_region_limits_the_change() -> None:
    lab = _jagged_disc(np.random.default_rng(9))
    region = np.zeros((H, W), bool)
    region[:, :80] = True
    out = smooth_label_edges(lab, strength=1.2, region=region)
    assert np.array_equal(out[:, 80:], lab[:, 80:])
    assert (out[:, :80] != lab[:, :80]).any()


def test_tiles_join_without_seams(monkeypatch: pytest.MonkeyPatch) -> None:
    lab = _jagged_disc(np.random.default_rng(11))
    lab[(np.arange(H)[:, None] + np.arange(W)[None, :]) % 37 < 3] = 2
    whole = smooth_label_edges(lab, strength=1.6)
    monkeypatch.setattr(editor_mod, "_SMOOTH_TILE", 23)
    tiled = smooth_label_edges(lab, strength=1.6)
    assert np.array_equal(whole, tiled)


def test_smooth_operation_keeps_an_exact_partition_with_ground() -> None:
    lab = _jagged_disc(np.random.default_rng(13)) - 1  # -1 = bare fabric, 0 = the motif screen
    lab[10:14, 10:150] = 1
    states = _states(np.where(lab < 0, 99, lab).astype(np.int16))[:2]
    old = build_label_map(states, canvas_width=W, canvas_height=H)
    assert np.array_equal(old, lab)
    out, meta = apply_operation_to_plate_states(
        states,
        canvas_width=W,
        canvas_height=H,
        operation_type="smooth",
        target_plate_id=None,
        parameters={"scope": "all", "strength": 1.2},
    )
    new = _labels_of(out)
    assert meta["changed_pixels"] == int((new != old).sum()) > 0
    assert "all screens" in meta["summary"]
    assert _roughness(new == 0) < _roughness(old == 0)


def test_smooth_operation_under_a_brush_stroke() -> None:
    lab = _jagged_disc(np.random.default_rng(17))
    states = _states(lab)
    out, meta = apply_operation_to_plate_states(
        states,
        canvas_width=W,
        canvas_height=H,
        operation_type="smooth",
        target_plate_id="p1",
        parameters={"strength": 1.5, "points": [[40, 60], [45, 40]], "size": 20},
    )
    new = _labels_of(out)
    changed = new != lab
    assert changed.any()
    ys, xs = np.nonzero(changed)
    assert xs.max() <= 56 and xs.min() >= 29 and ys.min() >= 29 and ys.max() <= 71
    assert "under the brush" in meta["summary"]


@pytest.mark.parametrize("strength", [0, 0.1, 12.5, 100, "1", None, True, math.nan, math.inf])
def test_invalid_strength_is_rejected(strength: object) -> None:
    states = _states(_jagged_disc(np.random.default_rng(1)))
    with pytest.raises(SeparationEngineError) as exc:
        apply_operation_to_plate_states(
            states,
            canvas_width=W,
            canvas_height=H,
            operation_type="smooth",
            target_plate_id="p1",
            parameters={"strength": strength},
        )
    assert exc.value.code == "INVALID_SMOOTH_STRENGTH"


def test_smoothing_a_locked_screen_is_refused() -> None:
    states = _states(_jagged_disc(np.random.default_rng(1)), locked=(1,))
    with pytest.raises(SeparationEngineError) as exc:
        apply_operation_to_plate_states(
            states,
            canvas_width=W,
            canvas_height=H,
            operation_type="smooth",
            target_plate_id="p1",
            parameters={"strength": 1.0},
        )
    assert exc.value.code == "PLATE_LOCKED"
