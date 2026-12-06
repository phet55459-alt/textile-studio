"""Regression tests for Reduced Composite quality, alpha & EXIF across 10 artwork classes."""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import numpy as np
import pyvips  # type: ignore[import-untyped]
from engines.palette import (
    ExtractedColourSwatch,
    PaletteAnalysisResult,
    PalettePlateInventory,
    SwatchMatchRef,
    analyze_image_file,
    build_separation_export_zip_from_file,
    inspect_palette_plates_from_file,
    load_normalized_srgb_from_file,
    reconstruct_reduced_composite_rgba,
    render_palette_preview_png,
    render_plate_svg_from_file,
    validate_composite_and_plates,
)
from engines.separation import SeparationPaletteEntry, generate_separation_plates_from_file
from PIL import Image, ImageDraw
from sqlalchemy.engine.url import make_url

from app.core.config import Settings
from app.services.workspace.artwork_inspector import (
    generate_thumbnail_png_bytes,
    inspect_artwork_file,
)


def _to_swatch_refs(result_entries: list[ExtractedColourSwatch]) -> list[SwatchMatchRef]:
    return [
        SwatchMatchRef(
            id=entry.entry_key,
            entry_key=entry.entry_key,
            display_name=entry.display_name,
            hex_value=entry.hex_value,
            rgb_r=entry.rgb_r,
            rgb_g=entry.rgb_g,
            rgb_b=entry.rgb_b,
            is_selected=True,
        )
        for entry in result_entries
    ]


def _verify_composite_and_plates(
    file_path: Path,
    *,
    target_count: int | None,
    ignore_transparent: bool = True,
    ignore_border_background: bool = False,
    cleanup_min_pixels: int = 0,
    choke_px: int = 0,
    expected_quality_pass: bool = True,
) -> tuple[PaletteAnalysisResult, PalettePlateInventory]:
    mode = "exact" if target_count is None else "quantized"
    res = analyze_image_file(
        file_path,
        mode=mode,  # type: ignore[arg-type]
        target_colour_count=target_count,
        ignore_transparent=ignore_transparent,
        ignore_border_background=ignore_border_background,
        strategy="auto",
    )
    swatches = _to_swatch_refs(res.entries)
    inv = inspect_palette_plates_from_file(
        file_path,
        swatches=swatches,
        ignore_transparent=ignore_transparent,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        choke_px=choke_px,
        max_dim=1280,
        expected_plate_count=target_count,
        recommended_target_colours=res.recommended_target_colours,
    )
    assert inv.validation is not None
    assert inv.validation.is_valid is True
    assert inv.validation.missing_opaque_pixels == 0
    assert inv.validation.unexpected_transparent_holes == 0
    assert inv.validation.unexpected_composite_colors == 0
    assert inv.validation.invalid_alpha_pixels == 0
    assert inv.validation.plate_composite_desync_pixels == 0
    if expected_quality_pass:
        assert inv.validation.quality_status == "passed"
    comp_png, _ = render_palette_preview_png(
        file_path,
        swatches=swatches,
        mode="composite",
        ignore_transparent=ignore_transparent,
        ignore_border_background=ignore_border_background,
        cleanup_min_pixels=cleanup_min_pixels,
        choke_px=choke_px,
        max_dim=1280,
    )
    with Image.open(io.BytesIO(comp_png)) as cim:
        assert cim.size == (inv.preview_width, inv.preview_height)
    return res, inv


def test_class1_flat_vector_artwork_exact_match(tmp_path: Path) -> None:
    """1. Simple 2-4 flat colour graphic preserves exact swatches and 0 validation errors."""
    arr = np.zeros((80, 120, 4), dtype=np.uint8)
    arr[:, :40] = [24, 54, 111, 255]
    arr[:, 40:80] = [184, 154, 88, 255]
    arr[:, 80:] = [250, 249, 245, 255]
    p = tmp_path / "flat3.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(p, target_count=3)
    assert len(res.entries) == 3
    assert inv.mean_delta_e == 0.0


def test_class2_rich_multicolour_graphic_quantized_6(tmp_path: Path) -> None:
    """2. Rich 6-colour textile graphic stays accurate at target_colour_count=6."""
    colours = [
        (195, 32, 42, 255),
        (24, 54, 111, 255),
        (235, 190, 50, 255),
        (28, 128, 86, 255),
        (242, 240, 234, 255),
        (20, 20, 26, 255),
    ]
    arr = np.zeros((120, 180, 4), dtype=np.uint8)
    for idx, rgba in enumerate(colours):
        r0 = (idx // 3) * 60
        c0 = (idx % 3) * 60
        arr[r0 : r0 + 60, c0 : c0 + 60] = rgba
    p = tmp_path / "rich6.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(p, target_count=6)
    assert len(res.entries) == 6
    assert inv.p95_delta_e <= 2.5


def test_class3_dirty_transparent_and_soft_partial_alpha(tmp_path: Path) -> None:
    """3. Dirty RGB behind alpha=0 never leaks and partial alpha edges stay clean."""
    arr = np.zeros((100, 100, 4), dtype=np.uint8)
    arr[:, :, :3] = [255, 0, 220]
    arr[:, :, 3] = 0
    arr[20:80, 20:80] = [24, 54, 111, 255]
    arr[35:65, 35:65] = [184, 154, 88, 255]
    arr[19:81, 19] = [110, 130, 165, 160]
    arr[19:81, 80] = [110, 130, 165, 160]
    p = tmp_path / "dirty_alpha.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, _ = _verify_composite_and_plates(p, target_count=2)
    hexes = {e.hex_value for e in res.entries}
    assert all(
        not (int(h[1:3], 16) > 200 and int(h[5:7], 16) > 180 and int(h[3:5], 16) < 40)
        for h in hexes
    )
    comp_png, _ = render_palette_preview_png(
        p,
        swatches=_to_swatch_refs(res.entries),
        mode="composite",
        max_dim=1280,
    )
    with Image.open(io.BytesIO(comp_png)) as cim:
        rgba = np.array(cim.convert("RGBA"))
    assert rgba[0, 0, 3] == 0
    assert 130 <= int(rgba[50, 19, 3]) <= 190


def test_class4_dark_subject_on_black_background(tmp_path: Path) -> None:
    """4. Black background + dark graphite/navy subject keeps dark inks without holes."""
    arr = np.full((120, 120, 3), 6, dtype=np.uint8)
    arr[20:100, 20:100] = [48, 52, 60]
    arr[35:85, 35:85] = [18, 42, 92]
    arr[50:70, 50:70] = [210, 168, 72]
    p = tmp_path / "dark_on_black.png"
    Image.fromarray(arr).save(p, format="PNG")

    res_keep, _ = _verify_composite_and_plates(
        p, target_count=4, ignore_border_background=False
    )
    assert len(res_keep.entries) == 4
    res_bg, inv_bg = _verify_composite_and_plates(
        p, target_count=3, ignore_border_background=True
    )
    assert inv_bg.validation is not None and inv_bg.validation.missing_opaque_pixels == 0
    assert any(e.rgb_r < 40 and e.rgb_b > e.rgb_r + 30 for e in res_bg.entries)


def test_class5_white_background_with_subtle_accents(tmp_path: Path) -> None:
    """5. White studio border isolates cleanly while retaining subtle inner fills."""
    arr = np.full((140, 140, 3), 252, dtype=np.uint8)
    arr[20:120, 20:120] = [32, 34, 38]
    arr[35:65, 35:105] = [212, 196, 174]
    arr[75:105, 35:105] = [164, 32, 48]
    arr[55:85, 60:80] = [248, 247, 242]
    p = tmp_path / "white_studio.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(
        p, target_count=4, ignore_border_background=True
    )
    assert inv.validation is not None
    assert inv.validation.missing_opaque_pixels == 0
    assert len(res.entries) >= 4


def test_class6_gradient_and_metallic_shield_shading(tmp_path: Path) -> None:
    """6. Smooth metallic bevel + crisp dark outline never muddies into blue-grey."""
    h, w = 140, 140
    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    arr[10:130, 10:130] = [2, 2, 6]
    for x in range(25, 115):
        t = (x - 25) / 89.0
        val = int(round(115 + t * 125))
        arr[25:80, x] = [val, val, min(255, val + 6)]
    arr[85:115, 25:115] = [22, 68, 148]
    p = tmp_path / "metallic_shield.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(p, target_count=6)
    darkest = min(res.entries, key=lambda e: e.rgb_r + e.rgb_g + e.rgb_b)
    assert (
        max(darkest.rgb_r, darkest.rgb_g, darkest.rgb_b)
        - min(darkest.rgb_r, darkest.rgb_g, darkest.rgb_b)
        <= 10
    )
    assert inv.validation is not None and inv.validation.is_valid


def test_class7_dark_chromatic_distinction_brown_crimson_navy(tmp_path: Path) -> None:
    """7. Dark chromatic inks (brown, burgundy, midnight navy, black) stay distinct."""
    arr = np.zeros((120, 160, 3), dtype=np.uint8)
    arr[:, :40] = [12, 12, 14]
    arr[:, 40:80] = [56, 26, 18]
    arr[:, 80:120] = [68, 14, 28]
    arr[:, 120:] = [14, 24, 64]
    p = tmp_path / "dark_chromas.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(p, target_count=4)
    assert len(res.entries) == 4
    assert inv.coverage_within_tolerance_percent >= 99.0


def test_class8_thin_lettering_retained_under_speckle_cleanup(tmp_path: Path) -> None:
    """8. Thin text strokes remain intact (>=90% pixels kept) at cleanup=48."""
    img = Image.new("RGB", (180, 80), (245, 245, 242))
    draw = ImageDraw.Draw(img)
    draw.rectangle([16, 18, 20, 58], fill=(18, 22, 28))
    draw.rectangle([20, 18, 36, 22], fill=(18, 22, 28))
    draw.rectangle([20, 36, 32, 40], fill=(18, 22, 28))
    draw.rectangle([50, 18, 54, 58], fill=(18, 22, 28))
    draw.rectangle([70, 38, 150, 41], fill=(180, 42, 42))
    p = tmp_path / "thin_text.png"
    img.save(p, format="PNG")

    _, _, raw_rgb, _ = load_normalized_srgb_from_file(p, max_dim=1280)
    dark_before = int(np.count_nonzero(np.max(raw_rgb, axis=2) < 60))

    res, inv = _verify_composite_and_plates(
        p, target_count=3, cleanup_min_pixels=48
    )
    comp_png, _ = render_palette_preview_png(
        p,
        swatches=_to_swatch_refs(res.entries),
        mode="composite",
        cleanup_min_pixels=48,
        max_dim=1280,
    )
    with Image.open(io.BytesIO(comp_png)) as cim:
        comp_rgb = np.array(cim.convert("RGB"))
    dark_after = int(np.count_nonzero(np.max(comp_rgb, axis=2) < 60))
    assert dark_after >= int(dark_before * 0.90)
    assert inv.validation is not None and inv.validation.missing_opaque_pixels == 0


def test_class9_narrow_vivid_accent_collar_saliency(tmp_path: Path) -> None:
    """9. Narrow ~1.5% blue accent on neutral ground captured at k=6 + quality telemetry."""
    arr = np.zeros((160, 160, 3), dtype=np.uint8)
    arr[:110, :] = [188, 188, 184]
    arr[110:, :] = [64, 68, 72]
    arr[100:120, 20:50] = [140, 144, 148]
    arr[20:45, 20:60] = [212, 210, 204]
    arr[92:101, 60:100] = [48, 118, 210]
    p = tmp_path / "denim_accent.png"
    Image.fromarray(arr).save(p, format="PNG")

    res, inv = _verify_composite_and_plates(
        p, target_count=6, expected_quality_pass=False
    )
    assert any(e.rgb_b >= e.rgb_r + 80 and e.rgb_b >= 150 for e in res.entries)
    assert inv.validation is not None and inv.validation.is_valid


def test_class10_exif_orientation_and_thumbnail_consistency(tmp_path: Path) -> None:
    """10. EXIF Orientation=6 JPEG gives identical dimensions across all stages."""
    arr = np.zeros((20, 40, 3), dtype=np.uint8)
    arr[:, :20] = [24, 54, 111]
    arr[:, 20:] = [184, 154, 88]
    img = Image.fromarray(arr)
    exif = Image.Exif()
    exif[274] = 6
    p = tmp_path / "rotated_exif6.jpg"
    img.save(p, format="JPEG", exif=exif, quality=98)

    db_url = make_url(f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}")
    settings = Settings(database_url=str(db_url), private_storage_root=tmp_path)
    meta = inspect_artwork_file(
        p, raw_filename="rotated_exif6.jpg", settings=settings
    )
    assert (meta.width, meta.height) == (20, 40)

    thumb_bytes = generate_thumbnail_png_bytes(p, settings=settings)
    with Image.open(io.BytesIO(thumb_bytes)) as tim:
        assert tim.size[0] * 2 == tim.size[1]  # Portrait 1:2 aspect after EXIF=6 rotation

    res = analyze_image_file(p, mode="quantized", target_colour_count=2)
    assert (res.metadata.width, res.metadata.height) == (20, 40)

    swatches = _to_swatch_refs(res.entries)
    inv = inspect_palette_plates_from_file(p, swatches=swatches, max_dim=1280)
    assert (inv.image_width, inv.image_height) == (20, 40)

    sep = generate_separation_plates_from_file(
        p,
        entries=[
            SeparationPaletteEntry(
                palette_entry_id=e.entry_key,
                entry_key=e.entry_key,
                name=e.display_name,
                hex_value=e.hex_value,
                rgb_r=e.rgb_r,
                rgb_g=e.rgb_g,
                rgb_b=e.rgb_b,
                is_selected=True,
                sort_order=idx,
            )
            for idx, e in enumerate(res.entries)
        ],
        matching_rule="nearest_cielab",
        source_revision_id="rev-exif",
    )
    assert (sep.canvas_width, sep.canvas_height) == (20, 40)
    assert sep.validation.is_valid


def test_validation_gate_detects_holes_unexpected_colours_and_desync() -> None:
    """Validation gate catches holes, off-palette composite pixels, and desync."""
    src_alpha = np.full((20, 20), 255, dtype=np.uint8)
    visible_mask = np.ones((20, 20), dtype=bool)
    swatches = [SwatchMatchRef("p1", "c-001", "Navy", "#18366F", 24, 54, 111, is_selected=True)]
    plate_rgbs = [(24, 54, 111)]
    plate_selected = [True]

    hole_labels = np.zeros((20, 20), dtype=np.int32)
    hole_labels[:5, :5] = -1
    good_comp = reconstruct_reduced_composite_rgba(
        swatches=swatches,
        label_map=hole_labels,
        alpha=src_alpha,
        ignore_transparent=True,
        alpha_threshold=128,
    )
    hole_report = validate_composite_and_plates(
        comp_rgba=good_comp,
        visible_mask=visible_mask,
        label_map=hole_labels,
        plate_rgbs=plate_rgbs,
        plate_selected=plate_selected,
        mean_delta_e=0.0,
        p95_delta_e=0.0,
        max_delta_e=0.0,
        coverage_within_tolerance_percent=100.0,
    )
    assert hole_report.is_valid is False
    assert hole_report.quality_status == "failed"
    assert hole_report.unexpected_transparent_holes == 25
    assert any(i.code == "MISSING_OPAQUE_PIXELS" for i in hole_report.issues)

    # Inject off-palette pixel -> UNEXPECTED_COMPOSITE_COLORS + PLATE_COMPOSITE_DESYNC
    full_labels = np.zeros((20, 20), dtype=np.int32)
    bad_comp = reconstruct_reduced_composite_rgba(
        swatches=swatches,
        label_map=full_labels,
        alpha=src_alpha,
        ignore_transparent=True,
        alpha_threshold=128,
    )
    bad_comp[0, 0] = [255, 0, 0, 255]
    bad_report = validate_composite_and_plates(
        comp_rgba=bad_comp,
        visible_mask=visible_mask,
        label_map=full_labels,
        plate_rgbs=plate_rgbs,
        plate_selected=plate_selected,
        mean_delta_e=0.0,
        p95_delta_e=0.0,
        max_delta_e=0.0,
        coverage_within_tolerance_percent=100.0,
    )
    assert bad_report.is_valid is False
    assert bad_report.unexpected_composite_colors == 1
    assert bad_report.plate_composite_desync_pixels == 1
    codes = {i.code for i in bad_report.issues}
    assert "UNEXPECTED_COMPOSITE_COLORS" in codes
    assert "PLATE_COMPOSITE_DESYNC" in codes


def test_dense_intricate_svg_and_zip_completes_fast_without_rust_panic(tmp_path: Path) -> None:
    """Dense multi-island textile motif with holes/1px strokes vectorizes & zips fast."""
    h, w = 480, 360
    arr = np.full((h, w, 3), [232, 204, 165], dtype=np.uint8)
    # Dense pattern of small floral rings (with inner holes), thin 1px stems, and multi-colour dots
    for y in range(20, h - 20, 24):
        for x in range(20, w - 20, 24):
            arr[y : y + 12, x : x + 12] = [148, 36, 20]
            arr[y + 3 : y + 9, x + 3 : x + 9] = [232, 204, 165]  # interior hole
            arr[y + 12 : y + 18, x + 5 : x + 6] = [44, 58, 12]   # 1px stem
    p = tmp_path / "dense_floral.jpg"
    Image.fromarray(arr).save(p, format="JPEG", quality=92)

    res = analyze_image_file(p, mode="quantized", target_colour_count=3, strategy="auto")
    swatches = _to_swatch_refs(res.entries)

    t0 = time.perf_counter()
    svg_text = render_plate_svg_from_file(
        p,
        swatches=swatches,
        target_swatch_id=swatches[1].id,
        cleanup_min_pixels=0,
        max_dim=2400,
    )
    assert "<svg" in svg_text and "<path" in svg_text
    assert 'fill-rule="evenodd"' in svg_text
    svg_rast = pyvips.Image.svgload_buffer(svg_text.encode("utf-8"))
    assert svg_rast.width == w and svg_rast.height == h

    zip_bytes = build_separation_export_zip_from_file(
        p,
        swatches=swatches,
        palette_name="Dense Floral",
        source_checksum_sha256="dense-sha",
        max_export_dim=2400,
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        svgs = [n for n in zf.namelist() if n.endswith(".svg")]
        assert len(svgs) == len(swatches)
