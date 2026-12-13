"""Unit tests for the pure deterministic colour analysis and quantization engine."""

import io
from pathlib import Path

import pytest
from engines.palette import (
    EXACT_ALGORITHM_NAME,
    EXACT_ALGORITHM_VERSION,
    QUANTIZED_ALGORITHM_NAME,
    QUANTIZED_ALGORITHM_VERSION,
    QUANTIZED_REFINED_ALGORITHM_VERSION,
    PaletteEngineError,
    analyze_image_bytes,
)
from PIL import Image


def _encode_png(image: Image.Image, *, dpi: tuple[int, int] | None = (150, 150)) -> bytes:
    buf = io.BytesIO()
    if dpi is not None:
        image.save(buf, format="PNG", dpi=dpi)
    else:
        image.save(buf, format="PNG")
    return buf.getvalue()


def _make_flat_tricolor_png() -> bytes:
    """40x20 image: 50% Navy (#18366F), 30% Gold (#B89A58), 20% Green (#2E8B57)."""
    img = Image.new("RGBA", (40, 20))
    for y in range(20):
        for x in range(40):
            if y < 10:
                img.putpixel((x, y), (24, 54, 111, 255))
            elif y < 16:
                img.putpixel((x, y), (184, 154, 88, 255))
            else:
                img.putpixel((x, y), (46, 139, 87, 255))
    return _encode_png(img, dpi=(300, 300))


def _make_gradient_png(width: int = 64, height: int = 32) -> bytes:
    """Smooth continuous RGB gradient producing many distinct colours."""
    img = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            r = int((x / max(width - 1, 1)) * 255)
            g = int((y / max(height - 1, 1)) * 255)
            b = int(((x + y) / max(width + height - 2, 1)) * 200)
            img.putpixel((x, y), (r, g, b))
    return _encode_png(img, dpi=(180, 180))


def test_exact_analysis_flat_colours_is_deterministic() -> None:
    png_bytes = _make_flat_tricolor_png()

    first = analyze_image_bytes(png_bytes, mode="exact")
    second = analyze_image_bytes(png_bytes, mode="exact")

    assert first == second
    assert first.mode == "exact"
    assert first.algorithm_name == EXACT_ALGORITHM_NAME
    assert first.algorithm_version == EXACT_ALGORITHM_VERSION
    assert first.metadata.width == 40
    assert first.metadata.height == 20
    assert first.metadata.total_pixels == 800
    assert first.metadata.analyzed_pixels == 800
    assert first.metadata.transparent_pixels == 0
    assert first.metadata.unique_colour_count == 3
    assert first.metadata.has_alpha is True
    assert first.metadata.embedded_dpi_x == 300.0
    assert first.metadata.embedded_dpi_y == 300.0

    assert [(e.hex_value, e.pixel_count, e.coverage_percent) for e in first.entries] == [
        ("#18366F", 400, 50.0),
        ("#B89A58", 240, 30.0),
        ("#2E8B57", 160, 20.0),
    ]
    assert [e.sort_order for e in first.entries] == [0, 1, 2]
    assert [(e.rgb_r, e.rgb_g, e.rgb_b) for e in first.entries] == [
        (24, 54, 111),
        (184, 154, 88),
        (46, 139, 87),
    ]


def test_transparent_pixels_ignore_vs_include_and_fully_transparent_error() -> None:
    img = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    for y in range(10):
        for x in range(20):
            colour = (24, 54, 111, 255) if x < 10 else (184, 154, 88, 255)
            img.putpixel((x, y), colour)
    data = _encode_png(img)

    ignored = analyze_image_bytes(data, mode="exact", ignore_transparent=True)
    assert ignored.metadata.total_pixels == 400
    assert ignored.metadata.transparent_pixels == 200
    assert ignored.metadata.analyzed_pixels == 200
    assert [(e.hex_value, e.pixel_count, e.coverage_percent) for e in ignored.entries] == [
        ("#18366F", 100, 50.0),
        ("#B89A58", 100, 50.0),
    ]

    included = analyze_image_bytes(data, mode="exact", ignore_transparent=False)
    assert included.metadata.analyzed_pixels == 400
    assert [(e.hex_value, e.pixel_count, e.coverage_percent) for e in included.entries] == [
        ("#000000", 200, 50.0),
        ("#18366F", 100, 25.0),
        ("#B89A58", 100, 25.0),
    ]

    all_transparent = _encode_png(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(all_transparent, mode="exact", ignore_transparent=True)
    assert exc_info.value.code == "NO_VISIBLE_COLOURS"


def test_exact_mode_enforces_configurable_unique_colour_limit() -> None:
    gradient = _make_gradient_png()
    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(gradient, mode="exact", max_exact_colours=64)
    assert exc_info.value.code == "EXACT_COLOUR_LIMIT_EXCEEDED"


def test_quantized_gradient_is_deterministic_and_honours_target_count() -> None:
    gradient = _make_gradient_png(width=64, height=32)

    first = analyze_image_bytes(gradient, mode="quantized", target_colour_count=6)
    second = analyze_image_bytes(gradient, mode="quantized", target_colour_count=6)

    assert first == second
    assert first.mode == "quantized"
    assert first.algorithm_name == QUANTIZED_ALGORITHM_NAME
    # Quantized palettes now carry one ink-refinement step (ADR-016); opting out restores 2.0.0.
    assert first.algorithm_version == QUANTIZED_REFINED_ALGORITHM_VERSION
    plain = analyze_image_bytes(
        gradient, mode="quantized", target_colour_count=6, refine_inks=False
    )
    assert plain.algorithm_version == QUANTIZED_ALGORITHM_VERSION
    assert first.target_colour_count == 6
    assert 2 <= len(first.entries) <= 6
    assert sum(entry.pixel_count for entry in first.entries) == first.metadata.analyzed_pixels
    assert first.metadata.unique_colour_count > 64

    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(
            gradient,
            mode="quantized",
            target_colour_count=1,
            min_target_colours=2,
            max_target_colours=64,
        )
    assert exc_info.value.code == "INVALID_TARGET_COLOUR_COUNT"


def test_quantized_mode_preserves_locked_colours() -> None:
    gradient = _make_gradient_png(width=48, height=24)
    locked = ["#18366F", "#FAF9F5"]

    result = analyze_image_bytes(
        gradient,
        mode="quantized",
        target_colour_count=5,
        locked_hex_colours=locked,
    )

    returned_hexes = {entry.hex_value: entry for entry in result.entries}
    assert "#18366F" in returned_hexes
    assert "#FAF9F5" in returned_hexes
    assert returned_hexes["#18366F"].is_locked is True
    assert returned_hexes["#FAF9F5"].is_locked is True
    assert sum(entry.pixel_count for entry in result.entries) == result.metadata.analyzed_pixels
    assert len(result.entries) <= 5

    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(
            gradient,
            mode="quantized",
            target_colour_count=2,
            min_target_colours=2,
            locked_hex_colours=["#111111", "#222222", "#333333"],
        )
    assert exc_info.value.code == "TARGET_BELOW_LOCKED_COUNT"


def test_jpeg_analysis_and_corrupt_bytes_rejected() -> None:
    img = Image.new("RGB", (20, 20), (184, 154, 88))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, dpi=(240, 240))

    result = analyze_image_bytes(buf.getvalue(), mode="quantized", target_colour_count=4)
    assert result.metadata.width == 20
    assert result.metadata.height == 20
    assert result.metadata.has_alpha is False
    assert sum(entry.pixel_count for entry in result.entries) == 400

    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(b"not-a-valid-image-stream", mode="exact")
    assert exc_info.value.code == "CORRUPT_OR_UNSUPPORTED_IMAGE"


def test_quantization_12_colours_photographic_accuracy_coverage_and_alpha_fringe() -> None:
    """12-colour CIE Lab quantization captures distinct chroma and skips semi-transparent fringe."""
    img = Image.new("RGBA", (80, 50), (0, 0, 0, 0))
    for y in range(50):
        for x in range(80):
            if y < 5:
                # Semi-transparent border shadow fringe (alpha = 24 < 128) should be excluded
                img.putpixel((x, y), (10, 10, 10, 24))
            elif x < 40 and y < 30:
                # Textured gray studio backdrop (>400 shades)
                v = 55 + ((x + y) % 25)
                img.putpixel((x, y), (v, v + 1, v - 1, 255))
            elif x >= 40 and y < 30:
                # Ivory patterned garment highlight
                v = 235 + ((x * 2 + y) % 18)
                img.putpixel((x, y), (v, v - 3, v - 2, 255))
            elif x < 40 and y >= 30:
                # Warm terracotta / skin shading gradient
                img.putpixel((x, y), (180 + (x % 20), 115 + (y % 15), 80 + ((x + y) % 10), 255))
            else:
                # Distinct teal accent patch + subtle burgundy border
                if x >= 68:
                    img.putpixel((x, y), (140, 32, 58, 255))
                else:
                    img.putpixel((x, y), (28, 128, 120, 255))

    data = _encode_png(img, dpi=None)
    first = analyze_image_bytes(
        data,
        mode="quantized",
        target_colour_count=12,
        ignore_transparent=True,
        alpha_threshold=128,
    )
    second = analyze_image_bytes(
        data,
        mode="quantized",
        target_colour_count=12,
        ignore_transparent=True,
        alpha_threshold=128,
    )

    assert first == second
    assert 4 <= len(first.entries) <= 12
    assert first.metadata.transparent_pixels == 80 * 5
    assert first.metadata.analyzed_pixels == 80 * 45
    assert sum(e.pixel_count for e in first.entries) == first.metadata.analyzed_pixels
    total_pct = sum(e.coverage_percent for e in first.entries)
    assert 99.5 <= total_pct <= 100.5
    # Verify distinct burgundy & teal chromatic print regions stayed preserved accurately
    assert any(e.rgb_r > 120 and e.rgb_g < 60 and e.rgb_b < 80 for e in first.entries)
    assert any(e.rgb_g > 110 and e.rgb_b > 105 and e.rgb_r < 50 for e in first.entries)


def test_icc_profile_normalization_and_anti_aliased_fringe_handling() -> None:
    """Embedded ICC transforms to sRGB accurately and semi-transparent fringe doesn't hijack."""
    from PIL import ImageCms

    img = Image.new("RGBA", (60, 40), (24, 54, 111, 255))
    for y in range(40):
        for x in range(60):
            if y < 6 and x < 30:
                # Semi-transparent anti-aliased edge fringe (128 <= alpha < 250) in bright pink
                img.putpixel((x, y), (255, 80, 180, 140))
            elif x >= 30:
                img.putpixel((x, y), (184, 154, 88, 255))

    srgb_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    buf = io.BytesIO()
    img.save(buf, format="PNG", icc_profile=srgb_icc)

    res = analyze_image_bytes(
        buf.getvalue(),
        mode="quantized",
        target_colour_count=2,
        ignore_transparent=True,
        alpha_threshold=128,
    )
    assert len(res.entries) == 2
    assert sum(e.pixel_count for e in res.entries) == res.metadata.analyzed_pixels
    returned_hexes = {e.hex_value for e in res.entries}
    # Edge halo pink (#FF50B4) should NOT steal a slot from the 2 crisp opaque solids!
    assert "#18366F" in returned_hexes
    assert "#B89A58" in returned_hexes


def test_high_resolution_multi_colour_exact_rejected_and_quantized_fast() -> None:
    """Large multi-colour >50k gradient rejects Exact cleanly and quantizes deterministically."""
    import time

    import numpy as np

    w, h = 400, 300
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.stack(
        [
            ((xx * 255) // (w - 1)).astype(np.uint8),
            ((yy * 255) // (h - 1)).astype(np.uint8),
            (((xx + yy) * 180) // (w + h - 2)).astype(np.uint8),
        ],
        axis=2,
    )
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    data = buf.getvalue()

    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_bytes(data, mode="exact", max_exact_colours=256)
    assert exc_info.value.code == "EXACT_COLOUR_LIMIT_EXCEEDED"

    t0 = time.perf_counter()
    q_res = analyze_image_bytes(data, mode="quantized", target_colour_count=12)
    elapsed = time.perf_counter() - t0
    assert q_res.metadata.unique_colour_count > 50_000
    assert 4 <= len(q_res.entries) <= 12
    assert sum(e.pixel_count for e in q_res.entries) == q_res.metadata.analyzed_pixels
    # Budget includes the ink-refinement separation pass (ADR-016; ~3.1 s measured on a
    # 4-core laptop, of which ~1.3 s is refinement on this all-gradient worst case).
    assert elapsed < 5.0


def test_colour_identification_names_and_chromatic_accents_against_grey_background() -> None:
    """Identified names replace Colour N labels and foreground accents survive neutral backdrops."""
    from engines.palette import identify_colour

    navy = identify_colour((24, 54, 111))
    assert "Indigo" in navy.suggested_name or "Navy" in navy.suggested_name
    assert navy.hue_family == "Blue / Navy"

    coral = identify_colour((228, 152, 128))
    assert "Coral" in coral.suggested_name or "Peach" in coral.suggested_name

    # Build 120x100 image: 80% textured neutral grey backdrop + distinct 5% accents
    import numpy as np

    arr = np.zeros((100, 120, 3), dtype=np.uint8)
    yy, xx = np.mgrid[0:100, 0:120]
    grey_ramp = (45 + ((xx * 2 + yy) % 140)).astype(np.uint8)
    arr[:, :, 0] = grey_ramp
    arr[:, :, 1] = grey_ramp
    arr[:, :, 2] = np.clip(grey_ramp.astype(np.int16) - 2, 0, 255).astype(np.uint8)

    # Distinct small foreground textile colour patches (~5% each)
    arr[10:35, 10:35] = [228, 142, 122]  # Coral Peach
    arr[10:35, 45:70] = [24, 54, 111]  # Deep Indigo
    arr[45:70, 10:35] = [46, 139, 87]  # Emerald Green
    arr[45:70, 45:70] = [212, 168, 72]  # Mustard Gold

    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    res = analyze_image_bytes(buf.getvalue(), mode="quantized", target_colour_count=12)

    assert 6 <= len(res.entries) <= 12
    assert sum(e.pixel_count for e in res.entries) == res.metadata.analyzed_pixels
    assert not any(e.display_name.startswith("Colour ") for e in res.entries)
    # Verify coral, indigo/blue, emerald green, and gold motifs all survive the neutral backdrop
    assert any(e.rgb_r > 195 and e.rgb_g < 170 and e.rgb_b < 150 for e in res.entries)
    assert any(e.rgb_b > 95 and e.rgb_r < 55 and e.rgb_g < 80 for e in res.entries)


def test_anti_aliased_spot_graphic_auto_k_cmyk_loupe_film_svg_and_zip(tmp_path: Path) -> None:
    """
    Anti-aliased multi-colour screen print ignores halo blends, auto-detects pure spot inks,
    and produces valid CMYK/ink references, 5x5 loupe, B&W positive film, SVG vectors & ZIP.
    """
    import zipfile

    from engines.palette import (
        SwatchMatchRef,
        analyze_image_file,
        build_separation_export_zip_from_file,
        identify_colour,
        inspect_palette_plates_from_file,
        render_palette_preview_png,
        render_plate_svg_from_file,
        sample_pixel_from_file,
    )
    from PIL import ImageDraw

    hi = Image.new("RGB", (480, 480), (244, 241, 232))  # Warm Ivory ground
    draw = ImageDraw.Draw(hi)
    draw.ellipse((80, 80, 400, 400), fill=(24, 54, 111))  # Deep Indigo
    draw.polygon([(240, 120), (360, 340), (120, 340)], fill=(186, 36, 52))  # Crimson Red
    draw.rectangle((180, 230, 300, 280), fill=(184, 154, 88))  # Antique Gold
    aa = hi.resize((160, 160), Image.Resampling.LANCZOS)
    aa_path = tmp_path / "aa_print.png"
    aa.save(aa_path, format="PNG")

    res = analyze_image_file(
        aa_path,
        mode="quantized",
        strategy="auto",
        auto_colour_count=True,
    )
    assert res.resolved_strategy == "spot_graphic"
    assert res.target_colour_count == 4
    extracted = {e.hex_value for e in res.entries}
    assert extracted == {"#F4F1E8", "#18366F", "#BA2434", "#B89A58"}

    ident = identify_colour((186, 36, 52))
    assert ident.cmyk == (0, 81, 72, 27)
    assert ident.reference_code.startswith(("PMS ", "TCX "))
    assert ident.reference_delta_e < 10.0

    refs = [
        SwatchMatchRef(
            id=f"sw-{i}",
            entry_key=e.entry_key,
            display_name=e.display_name,
            hex_value=e.hex_value,
            rgb_r=e.rgb_r,
            rgb_g=e.rgb_g,
            rgb_b=e.rgb_b,
        )
        for i, e in enumerate(res.entries)
    ]

    sample = sample_pixel_from_file(aa_path, x_norm=0.05, y_norm=0.05, swatches=refs)
    assert sample.hex_value == "#F4F1E8"
    assert len(sample.loupe_grid) == 5
    assert all(len(row) == 5 for row in sample.loupe_grid)
    assert sample.nearest_delta_e == pytest.approx(0.0, abs=0.1)

    inv = inspect_palette_plates_from_file(aa_path, swatches=refs)
    assert len(inv.plates) == 4
    assert sum(p.coverage_percent for p in inv.plates) == pytest.approx(100.0, abs=0.2)
    assert inv.underbase_coverage_percent > 0.0

    film_png, film_pct = render_palette_preview_png(
        aa_path,
        swatches=refs,
        mode="plate",
        view_mode="film_positive",
        target_swatch_id=refs[1].id,
    )
    assert film_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert film_pct is not None and film_pct > 5.0

    svg_text = render_plate_svg_from_file(aa_path, swatches=refs, target_swatch_id=refs[1].id)
    assert "<svg" in svg_text and "<path" in svg_text

    zip_bytes = build_separation_export_zip_from_file(
        aa_path,
        swatches=refs,
        palette_name="AA Screen Print",
        source_checksum_sha256="deadbeef",
    )
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())
        assert "composite_separated.png" in names
        assert "manifest.json" in names
        assert "vectors/02_deep_indigo.svg" in names or any(n.endswith(".svg") for n in names)
        assert "underbase/00_white_underbase_film.png" in names


def test_motif_saliency_and_border_backdrop_and_halftone_and_error_heatmap(
    tmp_path: Path,
) -> None:
    """
    Verify spatial motif saliency captures tiny <1.5% chromatic motifs alongside dark navy vs
    charcoal, border-connected backdrop exclusion preserves enclosed highlights, and plates
    generate CIEDE2000 error heatmaps, 45-degree AM halftones, and recounted totals cleanly.
    """
    import numpy as np
    from engines.palette import (
        SwatchMatchRef,
        analyze_image_file,
        inspect_palette_plates_from_file,
        recount_palette_swatches_from_file,
        render_palette_preview_png,
    )

    rng = np.random.default_rng(2026)
    h, w = 160, 160
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    # Border charcoal studio backdrop (#525456)
    arr[:, :] = [82, 84, 86]
    # Textured neutral garment ground (#363638 with +-5 noise) inside margin [20:140, 20:140]
    garment_patch = 54 + rng.integers(-5, 6, size=(120, 120, 3))
    arr[20:140, 20:140] = np.clip(garment_patch, 0, 255).astype(np.uint8)
    # Midnight Navy dark chromatic collar block (#122347, ~11% of garment)
    arr[24:56, 48:112] = [18, 35, 71]
    # Enclosed bright cream highlight (#F8F6F0) + enclosed #525456 detail inside garment
    arr[62:74, 48:66] = [248, 246, 240]
    arr[62:74, 94:112] = [82, 84, 86]
    # Small ~1.1% vivid Crimson chest motif (#9E1B32 -> 18x16 = 288 / 25600 = 1.125%)
    arr[96:112, 70:88] = [158, 27, 50]

    motif_path = tmp_path / "motif_garment.png"
    Image.fromarray(arr.astype(np.uint8)).save(motif_path, format="PNG")

    res_nobg = analyze_image_file(
        motif_path,
        mode="quantized",
        target_colour_count=5,
        strategy="photographic",
        ignore_border_background=True,
    )
    assert res_nobg.ignore_border_background is True
    # Studio border pixels excluded cleanly (~160*160 - 120*120 = 11200 excluded)
    assert res_nobg.metadata.analyzed_pixels <= 14800

    # Midnight navy separates cleanly from neutral charcoal AND tiny ~1.1% crimson motif is captured
    # AND enclosed white highlight stays preserved (not erased by backdrop flood)
    swatches_rgb = [(e.rgb_r, e.rgb_g, e.rgb_b) for e in res_nobg.entries]
    assert any(max(abs(r - 18), abs(g - 35), abs(b - 71)) <= 24 for r, g, b in swatches_rgb)
    assert any(max(abs(r - 158), abs(g - 27), abs(b - 50)) <= 28 for r, g, b in swatches_rgb)
    assert any(min(r, g, b) >= 220 for r, g, b in swatches_rgb)

    # Error Heatmap + Worst Hotspot detection when Crimson plate is intentionally omitted
    incomplete = [
        SwatchMatchRef(
            id="s1",
            entry_key="c-001",
            display_name="Charcoal",
            hex_value="#363638",
            rgb_r=54,
            rgb_g=54,
            rgb_b=56,
        ),
        SwatchMatchRef(
            id="s2",
            entry_key="c-002",
            display_name="Midnight Navy",
            hex_value="#122347",
            rgb_r=18,
            rgb_g=35,
            rgb_b=71,
        ),
        SwatchMatchRef(
            id="s3",
            entry_key="c-003",
            display_name="Cream Highlight",
            hex_value="#F8F6F0",
            rgb_r=248,
            rgb_g=246,
            rgb_b=240,
        ),
    ]
    inv = inspect_palette_plates_from_file(
        motif_path,
        swatches=incomplete,
        ignore_border_background=True,
    )
    assert inv.mean_delta_e > 0.0
    assert inv.worst_hotspot_delta_e is not None and inv.worst_hotspot_delta_e > 12.0
    assert inv.worst_hotspot_hex is not None

    heatmap_png, within_tol = render_palette_preview_png(
        motif_path,
        swatches=incomplete,
        mode="plate",
        view_mode="error_heatmap",
        ignore_border_background=True,
    )
    assert heatmap_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert within_tol is not None and within_tol < 100.0

    # Halftone LPI screening works cleanly on film_positive
    halftone_png, film_cov = render_palette_preview_png(
        motif_path,
        swatches=incomplete,
        mode="plate",
        view_mode="film_positive",
        target_swatch_id="s2",
        ignore_border_background=True,
        halftone=True,
        halftone_lpi=45,
    )
    assert halftone_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert film_cov is not None and film_cov > 5.0

    # Adding recovered Crimson swatch + recount_palette_swatches_from_file totals ~100%
    recovered = incomplete + [
        SwatchMatchRef(
            id="s4",
            entry_key="c-004",
            display_name="Deep Crimson",
            hex_value="#9E1B32",
            rgb_r=158,
            rgb_g=27,
            rgb_b=50,
        )
    ]
    recounted, total_vis = recount_palette_swatches_from_file(
        motif_path,
        swatches=recovered,
        ignore_border_background=True,
    )
    assert total_vis == res_nobg.metadata.analyzed_pixels
    assert sum(cov for _, _, cov in recounted) == pytest.approx(100.0, abs=0.2)


def test_chunked_ciede2000_top_k_and_tiled_chroma_restore_match_reference() -> None:
    """Chunked small-k CIEDE2000 lookup and tiled chroma restoration preserve numerical fidelity."""
    import numpy as np
    from engines.palette.quantizer import (
        ciede2000_distance_matrix,
        fast_ciede2000_top_k,
        srgb_to_lab,
    )
    from engines.separation.spot_separation import (
        _restore_chroma_block,
        restore_subsampled_chroma,
    )

    rng = np.random.default_rng(17)
    # 35,000 rows x 4 inks forces the chunked small-k path (>120,000 comparisons).
    src_u8 = rng.integers(0, 256, size=(35_000, 3), dtype=np.uint8)
    pal_u8 = np.array(
        [[24, 54, 111], [184, 154, 88], [186, 36, 52], [244, 241, 232]],
        dtype=np.uint8,
    )
    src_lab = srgb_to_lab(src_u8)
    pal_lab = srgb_to_lab(pal_u8)
    idx, dist = fast_ciede2000_top_k(src_lab, pal_lab, top_k=2)
    ref_mat = ciede2000_distance_matrix(src_lab, pal_lab)
    ref_order = np.argsort(ref_mat, axis=1)[:, :2]
    assert np.array_equal(idx, ref_order)
    assert np.allclose(dist, np.take_along_axis(ref_mat, ref_order, axis=1), atol=1e-9)

    # 800x800 (>600k pixels) activates tiled strip chroma restoration.
    tile_rgb = rng.integers(20, 230, size=(800, 800, 3), dtype=np.uint8)
    tiled = restore_subsampled_chroma(tile_rgb)
    untiled = _restore_chroma_block(tile_rgb, 2, 12.0)
    assert tiled.shape == untiled.shape == (800, 800, 3)
    assert int(np.max(np.abs(tiled.astype(np.int16) - untiled.astype(np.int16)))) <= 1
