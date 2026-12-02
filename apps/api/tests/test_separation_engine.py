"""Unit tests for the pure deterministic Phase 8 separation and plate engine."""

import io
import uuid
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from engines.separation import (
    SEPARATION_ALGORITHM_NAME,
    SEPARATION_ALGORITHM_VERSION,
    CompositeMaskLayer,
    SeparationCancelledError,
    SeparationEngineError,
    SeparationPaletteEntry,
    generate_separation_plates_from_file,
    reconstruct_composite_from_mask_pngs,
    render_tinted_plate_preview_from_mask_png,
)


def _decode_png_gray(png_bytes: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(png_bytes)) as im:
        return np.asarray(im.convert("L"), dtype=np.uint8)


def _decode_png_rgba(png_bytes: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(png_bytes)) as im:
        return np.asarray(im.convert("RGBA"), dtype=np.uint8)


def test_separation_exact_colours_selection_and_pixel_alignment(tmp_path: Path) -> None:
    """
    Exact colours generate 1 binary aligned mask per selected palette entry with uniform
    canvas dimensions, `(0, 0)` origin, zero cross-plate bleed, and exact composite fidelity.
    """
    # 20x12 asymmetric grid:
    # top-left (x<8, y<6) = Navy #18366F (48 px)
    # top-right (x>=8, y<6) = Gold #B89A58 (72 px)
    # bottom-left (x<10, y>=6) = Green #2E8B57 (60 px)
    # bottom-right (x>=10, y>=6) = Off-colour Scarlet #D13040 (60 px, deselected/unmatched)
    arr = np.zeros((12, 20, 3), dtype=np.uint8)
    arr[:6, :8] = [24, 54, 111]
    arr[:6, 8:] = [184, 154, 88]
    arr[6:, :10] = [46, 139, 87]
    arr[6:, 10:] = [209, 48, 64]

    src_path = tmp_path / "exact_grid.png"
    Image.fromarray(arr).save(src_path, format="PNG")

    entries = [
        SeparationPaletteEntry("e1", "c-001", "Deep Indigo", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c-002", "Antique Gold", "#B89A58", 184, 154, 88, 1, True),
        SeparationPaletteEntry("e3", "c-003", "Emerald Green", "#2E8B57", 46, 139, 87, 2, True),
        SeparationPaletteEntry("e4", "c-004", "Deselected Red", "#D13040", 209, 48, 64, 3, False),
    ]

    rev_id = str(uuid.uuid4())
    res = generate_separation_plates_from_file(
        src_path,
        entries=entries,
        matching_rule="exact_rgb",
        ignore_transparent=True,
        source_revision_id=rev_id,
    )

    assert res.canvas_width == 20
    assert res.canvas_height == 12
    assert res.origin_x == 0
    assert res.origin_y == 0
    assert res.algorithm_name == SEPARATION_ALGORITHM_NAME
    assert res.algorithm_version == SEPARATION_ALGORITHM_VERSION
    assert res.unassigned_pixels == 60
    assert len(res.plates) == 3

    decoded_masks = [_decode_png_gray(pl.mask_png_bytes) for pl in res.plates]
    for pl, mask in zip(res.plates, decoded_masks, strict=True):
        assert mask.shape == (12, 20)
        assert pl.canvas_width == 20
        assert pl.canvas_height == 12
        assert pl.origin_x == 0 and pl.origin_y == 0
        assert pl.source_revision_id == rev_id
        assert set(np.unique(mask).tolist()).issubset({0, 255})

    assert [pl.pixel_count for pl in res.plates] == [48, 72, 60]

    # Pixel-level registration alignment check across all 3 plates + mutually exclusive binary masks
    assert np.all(decoded_masks[0][:6, :8] == 255)
    assert np.all(decoded_masks[0][6:, :] == 0)
    assert np.all(decoded_masks[1][:6, 8:] == 255)
    assert np.all(decoded_masks[2][6:, :10] == 255)
    overlap_sum = sum((m > 0).astype(np.int32) for m in decoded_masks)
    assert int(np.max(overlap_sum)) == 1
    assert np.all(overlap_sum[6:, 10:] == 0)

    # Composite reconstruction matches selected plates and leaves unmatched pixels transparent
    comp = _decode_png_rgba(res.composite_png_bytes)
    assert comp.shape == (12, 20, 4)
    assert tuple(comp[2, 3].tolist()) == (24, 54, 111, 255)
    assert tuple(comp[2, 14].tolist()) == (184, 154, 88, 255)
    assert tuple(comp[8, 4].tolist()) == (46, 139, 87, 255)
    assert comp[8, 14, 3] == 0

    # Hiding plate 2 in composite reconstruction omits its pixels without modifying plate masks
    hidden_comp, _ = reconstruct_composite_from_mask_pngs(
        canvas_width=res.canvas_width,
        canvas_height=res.canvas_height,
        layers=[
            CompositeMaskLayer(
                is_visible=(i != 1),
                rgb_r=pl.rgb_r,
                rgb_g=pl.rgb_g,
                rgb_b=pl.rgb_b,
                mask_png_bytes=pl.mask_png_bytes,
            )
            for i, pl in enumerate(res.plates)
        ],
    )
    hidden_rgba = _decode_png_rgba(hidden_comp)
    assert hidden_rgba[2, 14, 3] == 0
    assert hidden_rgba[2, 3, 3] == 255


def test_separation_near_colours_and_delta_e_tolerance_rule(tmp_path: Path) -> None:
    """
    Under `nearest_cielab`, near-colour JPEG drift assigns cleanly to the closest swatch while
    optional `tolerance_delta_e` isolates true out-of-gamut pixels as unassigned.
    """
    arr = np.zeros((10, 30, 3), dtype=np.uint8)
    # Near Navy (+1/+1/+2 drift)
    arr[:, :10] = [25, 55, 113]
    # Near Gold (-2/+1/-1 drift)
    arr[:, 10:20] = [182, 155, 87]
    # Bright Neon Magenta outlier (far outside 10.0 ΔE from Navy/Gold)
    arr[:, 20:] = [235, 25, 160]

    src = tmp_path / "near_colours.png"
    Image.fromarray(arr).save(src, format="PNG")

    entries = [
        SeparationPaletteEntry("e1", "c-001", "Deep Indigo", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c-002", "Antique Gold", "#B89A58", 184, 154, 88, 1, True),
    ]

    # Without tolerance cutoff: all 300 visible pixels partitioned deterministically across 2 plates
    res_unbounded = generate_separation_plates_from_file(
        src,
        entries=entries,
        matching_rule="nearest_cielab",
        tolerance_delta_e=None,
    )
    assert res_unbounded.unassigned_pixels == 0
    assert sum(pl.pixel_count for pl in res_unbounded.plates) == 300

    # With tolerance_delta_e=10.0: near Navy & near Gold match (100 px each); Magenta excluded
    res_tol = generate_separation_plates_from_file(
        src,
        entries=entries,
        matching_rule="nearest_cielab",
        tolerance_delta_e=10.0,
    )
    assert [pl.pixel_count for pl in res_tol.plates] == [100, 100]
    assert res_tol.unassigned_pixels == 100


def test_separation_transparency_handling_and_fringe_exclusion(tmp_path: Path) -> None:
    """
    Pixels below `alpha_threshold` are excluded cleanly from every plate mask when
    `ignore_transparent=True`, preserving transparency in composite reconstruction.
    """
    rgba = np.zeros((10, 20, 4), dtype=np.uint8)
    rgba[:, :10] = [24, 54, 111, 0]  # Transparent background
    rgba[:, 10:15] = [24, 54, 111, 90]  # Semi-transparent fringe (< 128)
    rgba[:, 15:] = [24, 54, 111, 255]  # Solid Navy (50 px)

    src = tmp_path / "transparent_fringe.png"
    Image.fromarray(rgba).save(src, format="PNG")

    entries = [
        SeparationPaletteEntry("e1", "c-001", "Deep Indigo", "#18366F", 24, 54, 111, 0, True),
    ]

    res_ign = generate_separation_plates_from_file(
        src,
        entries=entries,
        matching_rule="exact_rgb",
        ignore_transparent=True,
        alpha_threshold=128,
    )
    assert res_ign.total_pixels == 200
    assert res_ign.analyzed_pixels == 50
    assert res_ign.transparent_pixels == 150
    assert res_ign.plates[0].pixel_count == 50

    mask = _decode_png_gray(res_ign.plates[0].mask_png_bytes)
    assert np.all(mask[:, :15] == 0)
    assert np.all(mask[:, 15:] == 255)

    comp = _decode_png_rgba(res_ign.composite_png_bytes)
    assert np.all(comp[:, :15, 3] == 0)
    assert np.all(comp[:, 15:, 3] == 255)

    # Disabling ignore_transparent retains all 200 pixels
    res_all = generate_separation_plates_from_file(
        src,
        entries=entries,
        matching_rule="exact_rgb",
        ignore_transparent=False,
    )
    assert res_all.analyzed_pixels == 200
    assert res_all.plates[0].pixel_count == 200


def test_separation_antialiasing_transition_and_tinted_preview(tmp_path: Path) -> None:
    """
    Anti-aliased blended border pixels between two inks stay excluded under `exact_rgb`
    and cleanly partition with zero overlaps under `nearest_cielab`.
    """
    arr = np.zeros((10, 12, 3), dtype=np.uint8)
    arr[:, :4] = [24, 54, 111]  # Pure Navy
    arr[:, 4:6] = [90, 96, 130]  # Cool anti-aliased edge closer to Navy
    arr[:, 6:8] = [175, 165, 145]  # Warm anti-aliased edge closer to Cream
    arr[:, 8:] = [244, 241, 232]  # Pure Cream

    src = tmp_path / "aa_border.png"
    Image.fromarray(arr).save(src, format="PNG")

    entries = [
        SeparationPaletteEntry("e1", "c-001", "Deep Indigo", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c-002", "Warm Ivory", "#F4F1E8", 244, 241, 232, 1, True),
    ]

    res_exact = generate_separation_plates_from_file(
        src, entries=entries, matching_rule="exact_rgb"
    )
    assert [pl.pixel_count for pl in res_exact.plates] == [40, 40]
    assert res_exact.unassigned_pixels == 40

    res_nearest = generate_separation_plates_from_file(
        src, entries=entries, matching_rule="nearest_cielab"
    )
    assert [pl.pixel_count for pl in res_nearest.plates] == [60, 60]
    assert res_nearest.unassigned_pixels == 0

    m0 = _decode_png_gray(res_nearest.plates[0].mask_png_bytes)
    m1 = _decode_png_gray(res_nearest.plates[1].mask_png_bytes)
    assert np.all((m0 > 0) ^ (m1 > 0))

    tinted = render_tinted_plate_preview_from_mask_png(
        res_nearest.plates[0].mask_png_bytes,
        canvas_width=12,
        canvas_height=10,
        rgb_r=24,
        rgb_g=54,
        rgb_b=111,
    )
    tinted_rgba = _decode_png_rgba(tinted)
    assert tuple(tinted_rgba[0, 5].tolist()) == (24, 54, 111, 255)
    assert tinted_rgba[0, 10, 3] == 0


def test_separation_determinism_exif_orientation_icc_and_cancellation(tmp_path: Path) -> None:
    """
    Verify EXIF autorotation + ICC sRGB normalization preserve exact registration dimensions,
    repeated runs produce identical SHA-256 outputs without modifying source, and cancel works.
    """
    # Create 12x8 image tagged with EXIF Orientation=6 (90° CW -> oriented 8x12!) & sRGB profile
    raw_im = Image.new("RGB", (12, 8), (24, 54, 111))
    for y in range(8):
        for x in range(6, 12):
            raw_im.putpixel((x, y), (184, 154, 88))
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 CW => width=8, height=12
    icc_bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    src = tmp_path / "oriented.jpg"
    # Save PNG cleanly with EXIF orientation tag so values remain lossless & exact
    png_path = tmp_path / "oriented.png"
    raw_im.save(png_path, format="PNG", exif=exif.tobytes(), icc_profile=icc_bytes)
    before_bytes = png_path.read_bytes()

    entries = [
        SeparationPaletteEntry("e1", "c-001", "Deep Indigo", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c-002", "Antique Gold", "#B89A58", 184, 154, 88, 1, True),
    ]

    r1 = generate_separation_plates_from_file(
        png_path, entries=entries, matching_rule="nearest_cielab"
    )
    r2 = generate_separation_plates_from_file(
        png_path, entries=entries, matching_rule="nearest_cielab"
    )

    assert r1.canvas_width == 8
    assert r1.canvas_height == 12
    assert r1.composite_checksum_sha256 == r2.composite_checksum_sha256
    assert [p.mask_checksum_sha256 for p in r1.plates] == [
        p.mask_checksum_sha256 for p in r2.plates
    ]
    assert png_path.read_bytes() == before_bytes
    assert src.exists() is False

    # Cooperative cancellation aborts deterministically without emitting outputs
    with pytest.raises(SeparationCancelledError):
        generate_separation_plates_from_file(
            png_path,
            entries=entries,
            cancel_check=lambda: True,
        )

    # Corrupt file raises SeparationEngineError cleanly
    bad_path = tmp_path / "corrupt.png"
    bad_path.write_bytes(b"not-a-valid-image")
    with pytest.raises(SeparationEngineError):
        generate_separation_plates_from_file(bad_path, entries=entries)
