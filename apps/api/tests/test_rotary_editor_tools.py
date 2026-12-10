"""Rotary (exclusive) editor tools: every pixel belongs to at most one screen after any edit."""

import numpy as np
import pytest
import pyvips  # type: ignore[import-untyped]
from engines.separation import (
    EditablePlateState,
    SeparationEngineError,
    apply_operation_to_plate_states,
    decode_plate_mask_alpha_png,
)

W, H = 40, 30


def _png(mask: np.ndarray) -> bytes:
    u8 = np.where(mask, np.uint8(255), np.uint8(0))
    return bytes(
        pyvips.Image.new_from_memory(u8.tobytes(), W, H, 1, "uchar").write_to_buffer(".png")
    )


def _plate(
    pid: str, mask: np.ndarray, *, locked: bool = False, order: int = 0
) -> EditablePlateState:
    return EditablePlateState(
        plate_id=pid,
        palette_entry_id=None,
        name=pid.title(),
        colour_hex="#112233",
        rgb_r=17,
        rgb_g=34,
        rgb_b=51,
        is_visible=True,
        sort_order=order,
        swatch_metadata_json={"locked": True} if locked else {},
        mask_png_bytes=_png(mask),
    )


def _masks(states: list[EditablePlateState]) -> dict[str, np.ndarray]:
    return {
        s.plate_id: decode_plate_mask_alpha_png(
            s.mask_png_bytes, expected_width=W, expected_height=H
        )
        > 0
        for s in states
    }


def _two_screens() -> list[EditablePlateState]:
    ground = np.ones((H, W), bool)
    ground[5:15, 5:15] = False
    motif = ~ground
    return [_plate("ground", ground, order=0), _plate("motif", motif, order=1)]


def _apply(states: list[EditablePlateState], op: str, plate: str | None, **params: object):
    return apply_operation_to_plate_states(
        states,
        canvas_width=W,
        canvas_height=H,
        operation_type=op,
        target_plate_id=plate,
        parameters=dict(params),
    )


def _no_overlap(m: dict[str, np.ndarray]) -> None:
    stack = np.stack(list(m.values())).astype(np.int32).sum(axis=0)
    assert int(stack.max()) <= 1, "a pixel prints on two screens"


def test_exclusive_brush_moves_pixels_between_screens() -> None:
    states = _two_screens()
    out, meta = _apply(
        states, "brush", "motif", points=[[25, 20], [32, 20]], size=4, exclusive=True
    )
    m = _masks(out)
    _no_overlap(m)
    assert m["motif"][20, 28] and not m["ground"][20, 28]
    assert meta["changed_pixels"] > 0
    assert set(meta["affected_plate_ids"]) == {"ground", "motif"}


def test_non_exclusive_brush_keeps_legacy_overlap_behaviour() -> None:
    states = _two_screens()
    out, _ = _apply(states, "brush", "motif", points=[[25, 20]], size=3)
    m = _masks(out)
    assert m["motif"][20, 25] and m["ground"][20, 25]


def test_lasso_add_and_erase() -> None:
    states = _two_screens()
    poly = [[20, 2], [35, 2], [35, 12], [20, 12]]
    out, meta = _apply(states, "lasso", "motif", points=poly, mode="add")
    m = _masks(out)
    _no_overlap(m)
    assert m["motif"][7, 27] and not m["ground"][7, 27]
    assert meta["changed_pixels"] == int(np.count_nonzero(m["motif"][2:13, 20:36]))
    out2, _ = _apply(out, "lasso", "motif", points=poly, mode="erase")
    m2 = _masks(out2)
    assert not m2["motif"][7, 27] and not m2["ground"][7, 27]  # bare ground now
    with pytest.raises(SeparationEngineError) as exc:
        _apply(states, "lasso", "motif", points=[[1, 1], [5, 5]])
    assert exc.value.code == "POLYGON_TOO_SMALL"


def test_locked_screen_is_protected_from_paint_and_cannot_be_edited() -> None:
    ground = np.ones((H, W), bool)
    ground[5:15, 5:15] = False
    states = [_plate("ground", ground, locked=True), _plate("motif", ~ground, order=1)]
    out, meta = _apply(
        states, "brush", "motif", points=[[10, 16], [10, 22]], size=5, exclusive=True
    )
    m = _masks(out)
    assert m["ground"].sum() == ground.sum()  # locked screen untouched
    assert meta["changed_pixels"] == 0
    with pytest.raises(SeparationEngineError) as exc:
        _apply(states, "brush", "ground", points=[[10, 10]], size=3, exclusive=True)
    assert exc.value.code == "PLATE_LOCKED"


def test_cleanup_removes_specks_and_fills_pinholes_without_overlap() -> None:
    ground = np.ones((H, W), bool)
    motif = np.zeros((H, W), bool)
    motif[5:15, 5:15] = True
    motif[8, 8] = False  # pinhole in the motif (shows ground)
    motif[25, 30] = True  # 1 px speck of motif in the ground
    motif[24:26, 2:4] = True  # 4 px speck
    ground &= ~motif
    states = [_plate("ground", ground), _plate("motif", motif, order=1)]
    out, meta = _apply(states, "cleanup", None, scope="all", min_area_px=6)
    m = _masks(out)
    _no_overlap(m)
    assert not m["motif"][25, 30] and m["ground"][25, 30]
    assert not m["motif"][24:26, 2:4].any()
    assert m["motif"][8, 8] and not m["ground"][8, 8]
    assert m["motif"][5:15, 5:15].all()
    assert "specks" in meta["summary"]
    # an untouched screen keeps its exact bytes when nothing changes for it
    out_p, meta_p = _apply(out, "cleanup", "motif", scope="plate", min_area_px=6)
    assert meta_p["changed_pixels"] == 0
    assert [s.mask_png_bytes for s in out_p] == [s.mask_png_bytes for s in out]
    with pytest.raises(SeparationEngineError):
        _apply(states, "cleanup", None, scope="all", min_area_px=1)


def test_bucket_fill_detects_source_screen_and_bare_ground() -> None:
    ground = np.ones((H, W), bool)
    ground[5:15, 5:15] = False
    ground[20:25, 20:25] = False  # unassigned (bare) area
    motif = np.zeros((H, W), bool)
    motif[5:15, 5:15] = True
    states = [_plate("ground", ground), _plate("motif", motif, order=1)]
    out, meta = _apply(
        states, "recolour_region", None, target_plate_id="ground", seed_x=8, seed_y=8
    )
    m = _masks(out)
    _no_overlap(m)
    assert m["ground"][5:15, 5:15].all() and not m["motif"].any()
    assert "Motif" in meta["summary"]
    out2, meta2 = _apply(
        states, "recolour_region", None, target_plate_id="motif", seed_x=22, seed_y=22
    )
    m2 = _masks(out2)
    assert m2["motif"][20:25, 20:25].all()
    assert "bare ground" in meta2["summary"]
    with pytest.raises(SeparationEngineError) as exc:
        _apply(states, "recolour_region", None, target_plate_id="motif", seed_x=8, seed_y=8)
    assert exc.value.code == "FILL_PIXEL_ALREADY_FILLED"


def test_lock_flag_round_trips_through_update_swatch() -> None:
    states = _two_screens()
    out, _ = _apply(states, "update_swatch", "motif", locked=True)
    assert out[1].swatch_metadata_json.get("locked") is True
    out2, _ = _apply(out, "update_swatch", "motif", locked=False)
    assert "locked" not in out2[1].swatch_metadata_json


def _three_screens() -> list[EditablePlateState]:
    """Ground with a 'leaf' block, a 'vein' bar touching it, and a bare-fabric strip."""
    ground = np.ones((H, W), bool)
    leaf = np.zeros((H, W), bool)
    leaf[5:20, 5:20] = True
    vein = np.zeros((H, W), bool)
    vein[5:20, 20:24] = True
    ground &= ~(leaf | vein)
    ground[25:28, :] = False  # bare fabric strip
    return [_plate("base", ground), _plate("leaf", leaf, order=1), _plate("vein", vein, order=2)]


def test_paint_only_over_one_screen_leaves_every_other_ink_alone() -> None:
    states = _three_screens()
    before = _masks(states)
    # A wide stroke across ground, leaf and vein, limited to the leaf's pixels.
    out, meta = _apply(
        states,
        "brush",
        "vein",
        points=[[2, 12], [30, 12]],
        size=6,
        exclusive=True,
        only_over_plate_id="leaf",
    )
    m = _masks(out)
    _no_overlap(m)
    assert np.array_equal(m["base"], before["base"])  # ground untouched
    gained = m["vein"] & ~before["vein"]
    assert gained.any() and np.all(before["leaf"][gained])  # only leaf pixels moved
    assert "over Leaf only" in meta["summary"]


def test_lasso_only_over_bare_fabric_fills_only_unprinted_pixels() -> None:
    states = _three_screens()
    before = _masks(states)
    out, _ = _apply(
        states,
        "lasso",
        "leaf",
        points=[[0, 22], [39, 22], [39, 29], [0, 29]],
        mode="add",
        only_over_plate_id="ground",
    )
    m = _masks(out)
    _no_overlap(m)
    gained = m["leaf"] & ~before["leaf"]
    assert gained.any()
    bare = ~(before["base"] | before["leaf"] | before["vein"])
    assert np.all(bare[gained])
    assert np.array_equal(m["base"], before["base"])


def test_paint_only_over_the_same_screen_is_rejected() -> None:
    with pytest.raises(SeparationEngineError) as exc:
        _apply(
            _three_screens(),
            "brush",
            "leaf",
            points=[[8, 8]],
            size=3,
            exclusive=True,
            only_over_plate_id="leaf",
        )
    assert exc.value.code == "ONLY_OVER_IS_TARGET"


def test_thicken_and_thin_keep_an_exact_partition() -> None:
    states = _three_screens()
    before = _masks(states)
    printed = before["base"] | before["leaf"] | before["vein"]

    thick, meta = _apply(states, "morphology", "vein", exclusive=True, amount_px=2)
    m = _masks(thick)
    _no_overlap(m)
    assert m["vein"].sum() > before["vein"].sum()
    assert np.array_equal(m["base"] | m["leaf"] | m["vein"], printed | m["vein"])
    assert "Thickened Vein by 2 px" in meta["summary"]

    thin, _ = _apply(states, "morphology", "vein", exclusive=True, amount_px=-1)
    m = _masks(thin)
    _no_overlap(m)
    assert m["vein"].sum() < before["vein"].sum()
    # No gap opens: every pixel that printed before still prints.
    assert np.array_equal(m["base"] | m["leaf"] | m["vein"], printed)
    # The vein's left edge went to the leaf it borders, its right edge to the ground.
    assert m["leaf"][10, 20] and m["base"][10, 23]


def test_thicken_only_against_one_screen_and_locked_screens_never_change() -> None:
    states = _three_screens()
    states[1] = _plate("leaf", _masks(states)["leaf"], locked=True, order=1)
    before = _masks(states)
    out, _ = _apply(
        states, "morphology", "vein", exclusive=True, amount_px=2, only_over_plate_id="base"
    )
    m = _masks(out)
    _no_overlap(m)
    assert np.array_equal(m["leaf"], before["leaf"])  # locked
    gained = m["vein"] & ~before["vein"]
    assert gained.any() and np.all(before["base"][gained])


def test_thinning_keeps_the_centre_line_of_fine_strokes() -> None:
    """Thinning never breaks or erases a line: a stroke keeps at least its spine."""
    ground = np.ones((H, W), bool)
    fine = np.zeros((H, W), bool)
    fine[4:24, 10:13] = True  # 3 px wide line
    hair = np.zeros((H, W), bool)
    hair[4:24, 30] = True  # 1 px hairline, same screen
    ground &= ~(fine | hair)
    states = [_plate("base", ground), _plate("line", fine | hair, order=1)]
    out, _ = _apply(states, "morphology", "line", exclusive=True, amount_px=-2)
    m = _masks(out)
    _no_overlap(m)
    assert np.array_equal(m["base"] | m["line"], ground | fine | hair)
    # The 3 px line is down to its centre column, unbroken (its tips retract by a pixel, as
    # any thinning does), and the hairline is untouched.
    assert m["line"][5:23, 11].all() and not m["line"][4:24, 10].any()
    assert not m["line"][4:24, 12].any()
    assert m["line"][4:24, 30].all()


def test_line_weight_bounds_are_enforced() -> None:
    with pytest.raises(SeparationEngineError) as exc:
        _apply(_three_screens(), "morphology", "vein", exclusive=True, amount_px=0)
    assert exc.value.code == "INVALID_LINE_WEIGHT"
    with pytest.raises(SeparationEngineError):
        _apply(_three_screens(), "morphology", "vein", exclusive=True, amount_px=99)
