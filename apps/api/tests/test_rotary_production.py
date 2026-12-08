"""Rotary production deliverables: trapping, 1-bit TIFF screens, repeat and screen checks."""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
from engines.separation import (
    SEPARATION_ALGORITHM_NAME,
    SEPARATION_ALGORITHM_VERSION,
    ExportPlateInput,
    PreflightEvaluationInput,
    PreflightPlateInput,
    RevisionExportRequestData,
    build_validated_revision_export,
    evaluate_revision_preflight,
)
from engines.separation.rotary import (
    analyze_repeat_seams,
    apply_trapping,
    encode_1bit_tiff,
    screen_circumference_fit,
    trap_order,
)
from PIL import Image

NAVY = (24, 54, 111)
GOLD = (230, 190, 90)
CREAM = (238, 232, 214)


def _png(mask: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(mask.astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def _split(w: int = 40, h: int = 20) -> tuple[np.ndarray, np.ndarray]:
    a = np.zeros((h, w), np.uint8)
    b = np.zeros((h, w), np.uint8)
    a[:, : w // 2] = 255
    b[:, w // 2 :] = 255
    return a, b


def test_trapping_spreads_lighter_ink_under_darker_only() -> None:
    navy, gold = _split()
    out = apply_trapping([navy, gold], [NAVY, GOLD], 2)
    assert out is not None
    assert np.array_equal(out[0], navy), "darker screen keeps its exact shape"
    # gold grows 2 px into navy, never into its own side or beyond the trap width
    cols = np.nonzero(out[1][10] > 0)[0]
    assert cols.min() == 18 and cols.max() == 39
    assert trap_order([NAVY, GOLD]) == [0, 1]


def test_trapping_never_grows_into_unprinted_background_or_similar_inks() -> None:
    gold = np.zeros((20, 40), np.uint8)
    gold[5:15, 5:15] = 255
    out = apply_trapping([gold], [GOLD], 3)
    assert out is not None and np.array_equal(out[0], gold)
    # two inks of (almost) equal lightness do not trap into each other
    a, b = _split()
    out2 = apply_trapping([a, b], [(120, 60, 60), (60, 90, 95)], 2, min_lightness_gap=50.0)
    assert out2 is not None
    assert np.array_equal(out2[0], a) and np.array_equal(out2[1], b)


def test_trapping_streaming_matches_in_memory() -> None:
    a, b = _split()
    c = np.zeros_like(a)
    c[5:10, 15:25] = 255
    a[c > 0] = 0
    b[c > 0] = 0
    rgbs = [NAVY, GOLD, CREAM]
    mem = apply_trapping([a, b, c], rgbs, 2)
    store: dict[int, np.ndarray] = {}
    apply_trapping(
        None, rgbs, 2, load_mask=lambda i: [a, b, c][i], store_mask=store.__setitem__
    )
    assert mem is not None
    for i in range(3):
        assert np.array_equal(mem[i], store[i])


def test_1bit_tiff_screen_encoding_polarity_dpi_and_compression() -> None:
    navy, _ = _split()
    for comp in ("group4", "lzw", "none"):
        data = encode_1bit_tiff(navy, dpi_x=600, dpi_y=600, compression=comp)  # type: ignore[arg-type]
        with Image.open(io.BytesIO(data)) as im:
            assert im.mode == "1"
            assert im.size == (40, 20)
            assert tuple(round(v) for v in im.info["dpi"]) == (600, 600)
            arr = np.asarray(im)
        assert not arr[:, :20].any(), "ink is black"
        assert arr[:, 20:].all(), "paper is white"
    inv = encode_1bit_tiff(navy, dpi_x=None, dpi_y=None, polarity="ink_white")
    with Image.open(io.BytesIO(inv)) as im:
        assert np.asarray(im)[:, :20].all()


def _export_request(**kw: object) -> RevisionExportRequestData:
    navy, gold = _split()
    base: dict[str, object] = dict(
        job_id="job-r",
        project_name="Rotary",
        job_name="Paisley Repeat",
        revision_id="rev-r",
        revision_number=3,
        source_checksum_sha256="e" * 64,
        preflight_report_id="pf-r",
        canvas_width=40,
        canvas_height=20,
        origin_x=0,
        origin_y=0,
        dpi_x=300.0,
        dpi_y=300.0,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput("p1", "Navy", "#18366F", *NAVY, 40, 20, 0, 0, True, 0, _png(navy)),
            ExportPlateInput("p2", "Gold", "#E6BE5A", *GOLD, 40, 20, 0, 0, True, 1, _png(gold)),
        ],
        export_format="tiff_plates",
        include_png_plates=True,
        include_composite=False,
        include_tiff_screens=True,
        trap_px=2,
    )
    base.update(kw)
    return RevisionExportRequestData(**base)  # type: ignore[arg-type]


def test_export_bundle_contains_trapped_1bit_tiff_screens_and_manifest() -> None:
    bundle = build_validated_revision_export(_export_request())
    assert bundle.primary_mime_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes)) as zf:
        names = set(zf.namelist())
        assert {"screens/01_navy.tif", "screens/02_gold.tif"} <= names
        with Image.open(io.BytesIO(zf.read("screens/02_gold.tif"))) as im:
            assert im.mode == "1" and im.info.get("compression") == "group4"
            gold_ink = ~np.asarray(im)
        with Image.open(io.BytesIO(zf.read("screens/01_navy.tif"))) as im:
            navy_ink = ~np.asarray(im)
        manifest = json.loads(zf.read("manifest.json"))
    # gold (lighter) overlaps navy by the 2 px trap; navy is unchanged
    assert gold_ink[:, 18:20].all() and not gold_ink[:, :18].any()
    assert navy_ink[:, :20].all() and not navy_ink[:, 20:].any()
    rot = manifest["rotary_screens"]
    assert rot["trapping"]["trap_px"] == 2
    assert rot["trapping"]["spread_order_dark_to_light"] == ["Navy", "Gold"]
    assert rot["tiff"] == {
        "bit_depth": 1,
        "compression": "group4",
        "polarity": "ink_black",
        "dpi": 300.0,
    }


def test_export_without_trap_is_pure_knockout() -> None:
    bundle = build_validated_revision_export(_export_request(trap_px=0))
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes)) as zf:
        with Image.open(io.BytesIO(zf.read("screens/02_gold.tif"))) as im:
            gold_ink = ~np.asarray(im)
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["rotary_screens"]["trapping"]["rule"] == "knock_out"
    assert not gold_ink[:, :20].any()


def test_repeat_seam_analysis_detects_straight_half_drop_and_broken() -> None:
    h, w = 64, 96
    yy, xx = np.mgrid[0:h, 0:w]
    straight = ((np.sin(2 * np.pi * xx / w) + np.sin(2 * np.pi * yy / h)) > 0).astype(np.int16)
    assert analyze_repeat_seams(straight).detected_mode == "straight"

    # half-drop: the tile to the right is shifted down by h/2
    drop = (yy - (h // 2) * (xx / w)) % h
    tile = (np.sin(2 * np.pi * drop / h) > 0).astype(np.int16)
    rep = analyze_repeat_seams(tile)
    assert rep.detected_mode == "half_drop", rep

    broken = np.zeros((h, w), np.int16)
    broken[:, w // 2 :] = 1
    assert analyze_repeat_seams(broken).detected_mode == "none"


def test_screen_circumference_fit() -> None:
    ok = screen_circumference_fit(3780, 600.0, 640.0)  # 160.02 mm x 4 = 640.08 mm
    assert ok.fits and ok.repeats_per_screen == 4
    bad = screen_circumference_fit(3900, 600.0, 640.0)  # 165.1 mm: 4 repeats = 660 mm
    assert not bad.fits


def _preflight(masks: list[np.ndarray], **kw: object) -> list[tuple[str, str]]:
    h, w = masks[0].shape
    plates = [
        PreflightPlateInput(
            plate_id=f"p{i}",
            name=f"Ink {i}",
            colour_hex="#18366F",
            rgb_r=24,
            rgb_g=54,
            rgb_b=111,
            canvas_width=w,
            canvas_height=h,
            origin_x=0,
            origin_y=0,
            is_visible=True,
            sort_order=i,
            mask_png_bytes=_png(m),
            palette_entry_id=f"pe{i}",
        )
        for i, m in enumerate(masks)
    ]
    data = PreflightEvaluationInput(
        job_id="j",
        revision_id="r",
        revision_number=1,
        revision_status="draft",
        is_working_draft=False,
        has_unsaved_edits=False,
        source_present=True,
        source_format="image/png",
        source_width=w,
        source_height=h,
        source_checksum_sha256="a" * 64,
        embedded_dpi_x=600.0,
        embedded_dpi_y=600.0,
        separation_set_id="s",
        canvas_width=w,
        canvas_height=h,
        origin_x=0,
        origin_y=0,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        plates=plates,
        palette_entries=[],
        **kw,  # type: ignore[arg-type]
    )
    res = evaluate_revision_preflight(data)
    return [(c.check_id, c.severity) for c in res.checks]


def test_preflight_flags_screen_overlap_and_repeat_and_circumference() -> None:
    h, w = 64, 96
    yy, xx = np.mgrid[0:h, 0:w]
    lbl = ((np.sin(2 * np.pi * xx / w) + np.sin(2 * np.pi * yy / h)) > 0)
    a = (lbl * 255).astype(np.uint8)
    b = ((~lbl) * 255).astype(np.uint8)

    checks = _preflight([a, b], check_repeat_seams=True)
    assert ("PF-OVERLAP-001", "pass") in checks
    assert ("PF-REPEAT-001", "pass") in checks

    overlapped = b.copy()
    overlapped[:5, :] = 255
    checks = _preflight([a, overlapped], check_repeat_seams=True)
    assert ("PF-OVERLAP-001", "warning") in checks

    half, other = _split(96, 64)
    checks = _preflight([half, other], check_repeat_seams=True)
    assert ("PF-REPEAT-001", "warning") in checks
    # repeat check is opt-in (placement prints): off by default
    assert not any(cid == "PF-REPEAT-001" for cid, _ in _preflight([half, other]))

    # 64 px @ 600 dpi = 2.709 mm; 640 mm / 2.709 = 236.2 repeats -> does not fit
    checks = _preflight([a, b], screen_circumference_mm=640.0)
    assert ("PF-SCREEN-001", "warning") in checks
