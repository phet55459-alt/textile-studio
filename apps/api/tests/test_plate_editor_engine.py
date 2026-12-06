"""Unit tests for Phase 9 deterministic separation editor engine."""

import numpy as np
import pytest
import pyvips  # type: ignore[import-untyped]
from engines.separation import (
    EditablePlateState,
    SeparationEngineError,
    apply_brush_stroke_on_mask,
    apply_flood_fill_on_mask,
    apply_morphology_on_mask,
    apply_operation_to_plate_states,
    bundle_separation_snapshot,
    decode_plate_mask_alpha_png,
    inspect_connected_region_on_mask,
    restore_separation_snapshot,
)


def _make_mask_png(arr: np.ndarray) -> bytes:
    h, w = arr.shape
    u8 = np.where(arr > 0, np.uint8(255), np.uint8(0))
    return bytes(
        pyvips.Image.new_from_memory(u8.tobytes(), w, h, 1, "uchar").write_to_buffer(".png")
    )


def _decode_mask(png_bytes: bytes, w: int, h: int) -> np.ndarray:
    vimg = pyvips.Image.new_from_buffer(png_bytes, "")
    assert (vimg.width, vimg.height) == (w, h)
    arr = np.asarray(vimg.cast("uchar").numpy(), dtype=np.uint8).reshape(h, w)
    # Must contain strictly binary 0 or 255 values
    assert set(np.unique(arr).tolist()).issubset({0, 255})
    return arr > 0


def test_brush_erase_and_bounds_preserve_binary_alignment() -> None:
    base = np.zeros((24, 32), dtype=bool)
    mask_png = _make_mask_png(base)

    # Paint a 3px horizontal stroke across row 5
    brushed, cnt, cov, _, changed = apply_brush_stroke_on_mask(
        mask_png,
        canvas_width=32,
        canvas_height=24,
        points=[[4, 5], [20, 5]],
        size_px=3,
        paint_value=255,
    )
    arr = _decode_mask(brushed, 32, 24)
    assert cnt > 0
    assert changed == cnt
    assert cov > 0
    assert arr[5, 12]
    assert not arr[20, 12]

    # Erase middle segment with 3px eraser
    erased, cnt2, _, _, changed2 = apply_brush_stroke_on_mask(
        brushed,
        canvas_width=32,
        canvas_height=24,
        points=[[10, 5], [14, 5]],
        size_px=3,
        paint_value=0,
    )
    arr2 = _decode_mask(erased, 32, 24)
    assert cnt2 < cnt
    assert changed2 > 0
    assert not arr2[5, 12]
    assert arr2[5, 4]

    # Out-of-bounds and oversized brush fail deterministically
    with pytest.raises(SeparationEngineError) as size_err:
        apply_brush_stroke_on_mask(
            mask_png,
            canvas_width=32,
            canvas_height=24,
            points=[[4, 5]],
            size_px=200,
            paint_value=255,
            max_brush_size_px=128,
        )
    assert size_err.value.code == "INVALID_BRUSH_SIZE"

    with pytest.raises(SeparationEngineError) as oob_err:
        apply_brush_stroke_on_mask(
            mask_png,
            canvas_width=32,
            canvas_height=24,
            points=[[500, 5]],
            size_px=4,
            paint_value=255,
        )
    assert oob_err.value.code == "COORDINATES_OUT_OF_BOUNDS"


def test_flood_fill_and_connected_region_and_recolour() -> None:
    # Hollow box on plate A (from x=2..10, y=2..10, hole inside x=4..8, y=4..8) + island on x=18..22
    plate_a = np.zeros((20, 28), dtype=bool)
    plate_a[2:11, 2:11] = True
    plate_a[4:9, 4:9] = False
    plate_a[5:8, 18:22] = True

    plate_b = np.zeros((20, 28), dtype=bool)
    mask_a = _make_mask_png(plate_a)
    mask_b = _make_mask_png(plate_b)

    # Connected region inspect on island (20, 6)
    region = inspect_connected_region_on_mask(
        mask_a, canvas_width=28, canvas_height=20, seed_x=19, seed_y=6, connectivity=8
    )
    assert region.matched is True
    assert region.pixel_count == 12
    assert (region.bbox_x, region.bbox_y, region.bbox_width, region.bbox_height) == (18, 5, 4, 3)
    assert region.overlay_png_bytes is not None

    # Miss when clicking empty hole (6, 6)
    miss = inspect_connected_region_on_mask(
        mask_a, canvas_width=28, canvas_height=20, seed_x=6, seed_y=6, connectivity=8
    )
    assert miss.matched is False

    # Flood fill enclosed hole at (6, 6)
    filled_a, cnt_after_fill, _, _, changed = apply_flood_fill_on_mask(
        mask_a, canvas_width=28, canvas_height=20, seed_x=6, seed_y=6, fill_mode="add"
    )
    assert changed == 25
    assert _decode_mask(filled_a, 28, 20)[6, 6]
    assert cnt_after_fill == (9 * 9) + 12

    # Reassign island (19, 6) from Plate A to Plate B atomically
    states = [
        EditablePlateState(
            plate_id="plate-a",
            palette_entry_id=None,
            name="Navy",
            colour_hex="#18366F",
            rgb_r=24,
            rgb_g=54,
            rgb_b=111,
            is_visible=True,
            sort_order=0,
            swatch_metadata_json={},
            mask_png_bytes=filled_a,
        ),
        EditablePlateState(
            plate_id="plate-b",
            palette_entry_id=None,
            name="Gold",
            colour_hex="#B89A58",
            rgb_r=184,
            rgb_g=154,
            rgb_b=88,
            is_visible=True,
            sort_order=1,
            swatch_metadata_json={},
            mask_png_bytes=mask_b,
        ),
    ]
    next_states, meta = apply_operation_to_plate_states(
        states,
        canvas_width=28,
        canvas_height=20,
        operation_type="recolour_region",
        target_plate_id="plate-a",
        parameters={
            "source_plate_id": "plate-a",
            "target_plate_id": "plate-b",
            "seed_x": 19,
            "seed_y": 6,
        },
    )
    assert meta["changed_pixels"] == 12
    a_arr = _decode_mask(next_states[0].mask_png_bytes, 28, 20)
    b_arr = _decode_mask(next_states[1].mask_png_bytes, 28, 20)
    assert not a_arr[6, 19]
    assert b_arr[6, 19]


def test_split_merge_rename_and_snapshot_replay_determinism() -> None:
    mask_arr = np.zeros((16, 20), dtype=bool)
    mask_arr[2:8, 2:8] = True
    mask_arr[10:13, 14:18] = True
    initial = [
        EditablePlateState(
            plate_id="p1",
            palette_entry_id=None,
            name="Primary Blue",
            colour_hex="#18366F",
            rgb_r=24,
            rgb_g=54,
            rgb_b=111,
            is_visible=True,
            sort_order=0,
            swatch_metadata_json={},
            mask_png_bytes=_make_mask_png(mask_arr),
        )
    ]

    snap = bundle_separation_snapshot(initial, canvas_width=20, canvas_height=16)
    rw, rh, restored = restore_separation_snapshot(snap)
    assert (rw, rh) == (20, 16)
    assert restored[0].mask_png_bytes == initial[0].mask_png_bytes

    def run_sequence(seed_states: list[EditablePlateState]) -> list[EditablePlateState]:
        s1, _ = apply_operation_to_plate_states(
            seed_states,
            canvas_width=20,
            canvas_height=16,
            operation_type="split_plate",
            target_plate_id="p1",
            parameters={
                "split_mode": "stray_islands",
                "new_plate_id": "p2",
                "new_plate_name": "Split Accent",
                "new_colour_hex": "#B89A58",
            },
        )
        assert len(s1) == 2
        s2, _ = apply_operation_to_plate_states(
            s1,
            canvas_width=20,
            canvas_height=16,
            operation_type="update_swatch",
            target_plate_id="p2",
            parameters={"name": "Antique Gold", "colour_hex": "#B89A58", "swatch_code": "PMS-451"},
        )
        assert s2[1].name == "Antique Gold"
        s3, _ = apply_operation_to_plate_states(
            s2,
            canvas_width=20,
            canvas_height=16,
            operation_type="brush",
            target_plate_id="p2",
            parameters={"size": 1, "points": [[0, 0], [1, 0]]},
        )
        return s3

    seq_run_a = run_sequence(initial)
    seq_run_b = run_sequence(restored)
    assert len(seq_run_a) == len(seq_run_b) == 2
    assert seq_run_a[0].mask_png_bytes == seq_run_b[0].mask_png_bytes
    assert seq_run_a[1].mask_png_bytes == seq_run_b[1].mask_png_bytes

    # Merge back cleanly
    merged, _ = apply_operation_to_plate_states(
        seq_run_a,
        canvas_width=20,
        canvas_height=16,
        operation_type="merge_plates",
        target_plate_id="p1",
        parameters={"source_plate_id": "p2", "target_plate_id": "p1"},
    )
    assert len(merged) == 1
    assert _decode_mask(merged[0].mask_png_bytes, 20, 16)[0, 0]


def test_morphology_dilate_erode_and_radius_guard() -> None:
    arr = np.zeros((16, 16), dtype=bool)
    arr[7:9, 7:9] = True
    png = _make_mask_png(arr)

    dilated, cnt_d, _, _, _ = apply_morphology_on_mask(
        png, canvas_width=16, canvas_height=16, operation="dilate", radius_px=1
    )
    assert cnt_d > 4

    eroded, cnt_e, _, _, _ = apply_morphology_on_mask(
        dilated, canvas_width=16, canvas_height=16, operation="erode", radius_px=1
    )
    assert cnt_e < cnt_d

    with pytest.raises(SeparationEngineError) as err:
        apply_morphology_on_mask(
            png,
            canvas_width=16,
            canvas_height=16,
            operation="dilate",
            radius_px=10,
            max_morph_radius_px=5,
        )
    assert err.value.code == "INVALID_MORPHOLOGY_RADIUS"


def test_editor_operations_preserve_soft_alpha_edges() -> None:
    """Flood-fill, recolour, merge, and split preserve soft anti-aliased alpha edges."""
    a1 = np.zeros((32, 32), dtype=np.uint8)
    a1[2:10, 2:10] = 255
    a1[1, 2:10] = 96
    a1[18:26, 18:26] = 255
    a1[26, 18:26] = 64

    a2 = np.zeros((32, 32), dtype=np.uint8)
    a2[12:16, 12:16] = 128

    def _alpha_png(arr: np.ndarray) -> bytes:
        return bytes(
            pyvips.Image.new_from_memory(arr.tobytes(), 32, 32, 1, "uchar").write_to_buffer(".png")
        )

    p1_png = _alpha_png(a1)
    p2_png = _alpha_png(a2)

    filled_png, *_ = apply_flood_fill_on_mask(
        p1_png, canvas_width=32, canvas_height=32, seed_x=0, seed_y=0, fill_mode="add"
    )
    filled_u8 = decode_plate_mask_alpha_png(filled_png, expected_width=32, expected_height=32)
    assert set([64, 96, 255]).issubset(set(np.unique(filled_u8).tolist()))

    states = [
        EditablePlateState(
            plate_id="p1",
            palette_entry_id="pe-1",
            name="Rose",
            colour_hex="#A02030",
            rgb_r=160,
            rgb_g=32,
            rgb_b=48,
            is_visible=True,
            sort_order=0,
            swatch_metadata_json=None,
            mask_png_bytes=p1_png,
        ),
        EditablePlateState(
            plate_id="p2",
            palette_entry_id="pe-2",
            name="Gold",
            colour_hex="#B89A58",
            rgb_r=184,
            rgb_g=154,
            rgb_b=88,
            is_visible=True,
            sort_order=1,
            swatch_metadata_json=None,
            mask_png_bytes=p2_png,
        ),
    ]
    merged, _ = apply_operation_to_plate_states(
        states,
        canvas_width=32,
        canvas_height=32,
        operation_type="merge_plates",
        target_plate_id="p1",
        parameters={"source_plate_id": "p2", "target_plate_id": "p1"},
    )
    merged_u8 = decode_plate_mask_alpha_png(
        merged[0].mask_png_bytes, expected_width=32, expected_height=32
    )
    assert set([0, 64, 96, 128, 255]).issubset(set(np.unique(merged_u8).tolist()))

    recol, _ = apply_operation_to_plate_states(
        states,
        canvas_width=32,
        canvas_height=32,
        operation_type="recolour_region",
        target_plate_id="p1",
        parameters={"source_plate_id": "p1", "target_plate_id": "p2", "seed_x": 5, "seed_y": 5},
    )
    recol_dst_u8 = decode_plate_mask_alpha_png(
        recol[1].mask_png_bytes, expected_width=32, expected_height=32
    )
    assert 96 in np.unique(recol_dst_u8).tolist()
    assert 128 in np.unique(recol_dst_u8).tolist()

    split_st, _ = apply_operation_to_plate_states(
        [states[0]],
        canvas_width=32,
        canvas_height=32,
        operation_type="split_plate",
        target_plate_id="p1",
        parameters={"seed_x": 5, "seed_y": 5, "new_plate_id": "p-split"},
    )
    assert 64 in np.unique(
        decode_plate_mask_alpha_png(
            split_st[0].mask_png_bytes, expected_width=32, expected_height=32
        )
    ).tolist()
    assert 96 in np.unique(
        decode_plate_mask_alpha_png(
            split_st[1].mask_png_bytes, expected_width=32, expected_height=32
        )
    ).tolist()
