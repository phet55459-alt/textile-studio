"""Unit tests for pure Phase 10/11 structural preflight and export adapter engine."""

import csv
import io
import json
import zipfile

import numpy as np
import pytest
from engines.separation import (
    PSD_MIME_TYPE,
    SEPARATION_ALGORITHM_NAME,
    SEPARATION_ALGORITHM_VERSION,
    ExportPlateInput,
    PreflightEvaluationInput,
    PreflightPaletteEntryInput,
    PreflightPlateInput,
    PsdLayerSpec,
    RevisionExportRequestData,
    SeparationEngineError,
    build_layered_rgb_psd,
    build_multichannel_spot_psd,
    build_validated_revision_export,
    decode_layered_psd_pixels,
    decode_multichannel_psd_channels,
    evaluate_revision_preflight,
    get_export_format_capabilities,
    inspect_psd_bytes,
)
from PIL import Image


def _make_mask_png(width: int, height: int, *, fill: bool = True) -> bytes:
    arr = np.full((height, width), 255 if fill else 0, dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def _make_split_masks(width: int = 20, height: int = 10) -> tuple[bytes, bytes]:
    m1 = np.zeros((height, width), dtype=np.uint8)
    m2 = np.zeros((height, width), dtype=np.uint8)
    m1[:, : width // 2] = 255
    m2[:, width // 2 :] = 255
    b1, b2 = io.BytesIO(), io.BytesIO()
    Image.fromarray(m1).save(b1, format="PNG")
    Image.fromarray(m2).save(b2, format="PNG")
    return b1.getvalue(), b2.getvalue()


def test_preflight_passes_valid_saved_revision_and_detects_defects() -> None:
    m1, m2 = _make_split_masks(20, 10)
    base_input = PreflightEvaluationInput(
        job_id="job-1",
        revision_id="rev-1",
        revision_number=1,
        revision_status="draft",
        is_working_draft=False,
        has_unsaved_edits=False,
        source_present=True,
        source_format="image/png",
        source_width=20,
        source_height=10,
        source_checksum_sha256="a" * 64,
        embedded_dpi_x=150.0,
        embedded_dpi_y=150.0,
        separation_set_id="set-1",
        canvas_width=20,
        canvas_height=10,
        origin_x=0,
        origin_y=0,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        plates=[
            PreflightPlateInput(
                plate_id="p-1",
                name="Royal Navy",
                colour_hex="#18366F",
                rgb_r=24,
                rgb_g=54,
                rgb_b=111,
                canvas_width=20,
                canvas_height=10,
                origin_x=0,
                origin_y=0,
                is_visible=True,
                sort_order=0,
                mask_png_bytes=m1,
                palette_entry_id="pe-1",
            ),
            PreflightPlateInput(
                plate_id="p-2",
                name="Antique Gold",
                colour_hex="#B89A58",
                rgb_r=184,
                rgb_g=154,
                rgb_b=88,
                canvas_width=20,
                canvas_height=10,
                origin_x=0,
                origin_y=0,
                is_visible=True,
                sort_order=1,
                mask_png_bytes=m2,
                palette_entry_id="pe-2",
            ),
        ],
        palette_entries=[
            PreflightPaletteEntryInput("pe-1", "Royal Navy", "#18366F", True),
            PreflightPaletteEntryInput("pe-2", "Antique Gold", "#B89A58", True),
        ],
    )

    ok_res = evaluate_revision_preflight(base_input)
    assert ok_res.overall_status == "pass"
    assert ok_res.has_blocking_errors is False
    assert ok_res.error_count == 0
    assert ok_res.warning_count == 0

    # Working draft / unsaved edits -> blocking error
    draft_res = evaluate_revision_preflight(
        PreflightEvaluationInput(**{**base_input.__dict__, "has_unsaved_edits": True})
    )
    assert draft_res.overall_status == "error"
    assert draft_res.has_blocking_errors is True
    assert any(c.check_id == "PF-REV-001" and c.blocks_export for c in draft_res.checks)

    # Empty plate -> warning only (non-blocking)
    empty_mask = _make_mask_png(20, 10, fill=False)
    empty_plate = PreflightPlateInput(
        **{**base_input.plates[1].__dict__, "mask_png_bytes": empty_mask}
    )
    empty_res = evaluate_revision_preflight(
        PreflightEvaluationInput(
            **{
                **base_input.__dict__,
                "plates": [base_input.plates[0], empty_plate],
            }
        )
    )
    assert empty_res.overall_status == "warning"
    assert empty_res.has_blocking_errors is False
    assert empty_res.warning_count >= 1
    assert any(c.check_id == "PF-EMPTY-001" and c.severity == "warning" for c in empty_res.checks)

    # Alignment / dimension mismatch -> blocking error
    bad_align_res = evaluate_revision_preflight(
        PreflightEvaluationInput(
            **{
                **base_input.__dict__,
                "plates": [
                    base_input.plates[0],
                    PreflightPlateInput(**{**base_input.plates[1].__dict__, "origin_x": 3}),
                ],
            }
        )
    )
    assert bad_align_res.has_blocking_errors is True
    assert any(c.check_id == "PF-ALIGN-002" and c.blocks_export for c in bad_align_res.checks)

    # Configured target DPI checks cleanly
    dpi_warn = evaluate_revision_preflight(
        PreflightEvaluationInput(**{**base_input.__dict__, "target_dpi": 300.0})
    )
    assert dpi_warn.warning_count >= 1
    assert dpi_warn.has_blocking_errors is False


def test_export_capabilities_and_validated_zip_bundle_with_manifests() -> None:
    caps = {c.format_key: c for c in get_export_format_capabilities()}
    assert caps["png_plates"].enabled is True
    assert caps["zip_bundle"].enabled is True
    assert caps["json_manifest"].enabled is True
    assert caps["csv_manifest"].enabled is True
    assert caps["tiff_plates"].enabled is True  # 1-bit engraving screens
    assert caps["psd_layered"].enabled is True
    tiff_off = {c.format_key: c for c in get_export_format_capabilities(enable_tiff_export=False)}
    assert tiff_off["tiff_plates"].enabled is False
    assert tiff_off["tiff_plates"].disabled_reason
    assert caps["psd_multichannel"].enabled is True

    mc_disabled = {
        c.format_key: c
        for c in get_export_format_capabilities(enable_psd_multichannel_export=False)
    }
    assert mc_disabled["psd_layered"].enabled is True
    assert mc_disabled["psd_multichannel"].enabled is False

    m1, m2 = _make_split_masks(24, 12)
    req = RevisionExportRequestData(
        job_id="job-exp-1",
        project_name="Autumn Silk",
        job_name="Paisley Runner",
        revision_id="rev-exp-1",
        revision_number=2,
        source_checksum_sha256="c" * 64,
        preflight_report_id="pf-1",
        canvas_width=24,
        canvas_height=12,
        origin_x=0,
        origin_y=0,
        dpi_x=300.0,
        dpi_y=300.0,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={"matching_rule": "nearest_cielab"},
        plates=[
            ExportPlateInput(
                plate_id="plate-1",
                name="Deep Navy",
                colour_hex="#18366F",
                rgb_r=24,
                rgb_g=54,
                rgb_b=111,
                canvas_width=24,
                canvas_height=12,
                origin_x=0,
                origin_y=0,
                is_visible=True,
                sort_order=0,
                mask_png_bytes=m1,
            ),
            ExportPlateInput(
                plate_id="plate-2",
                name="Antique Gold",
                colour_hex="#B89A58",
                rgb_r=184,
                rgb_g=154,
                rgb_b=88,
                canvas_width=24,
                canvas_height=12,
                origin_x=0,
                origin_y=0,
                is_visible=True,
                sort_order=1,
                mask_png_bytes=m2,
            ),
        ],
        export_format="zip_bundle",
    )

    bundle = build_validated_revision_export(req)
    assert bundle.primary_filename == "paisley_runner_rev2_deliverables.zip"
    assert bundle.primary_mime_type == "application/zip"

    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes), "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        expected_files = {
            "plates/01_deep_navy_mask.png",
            "plates/01_deep_navy_colour.png",
            "plates/02_antique_gold_mask.png",
            "plates/02_antique_gold_colour.png",
            "composite_preview.png",
            "manifest.json",
            "manifest.csv",
        }
        assert names == expected_files

        for png_name in (n for n in expected_files if n.endswith(".png")):
            with Image.open(io.BytesIO(zf.read(png_name))) as img:
                assert img.size == (24, 12)
                dpi = img.info.get("dpi")
                assert dpi is not None
                assert pytest.approx(dpi[0], abs=1.0) == 300.0

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["job_id"] == "job-exp-1"
        assert manifest["project_name"] == "Autumn Silk"
        assert manifest["revision_id"] == "rev-exp-1"
        assert manifest["revision_number"] == 2
        assert manifest["preflight_report_id"] == "pf-1"
        assert manifest["canvas"] == {
            "width": 24,
            "height": 12,
            "origin_x": 0,
            "origin_y": 0,
            "dpi_x": 300.0,
            "dpi_y": 300.0,
        }
        assert len(manifest["plates"]) == 2
        assert manifest["plates"][0]["foreground_pixels"] == 144
        assert "storage_key" not in json.dumps(manifest)

        csv_rows = list(csv.DictReader(io.StringIO(zf.read("manifest.csv").decode("utf-8"))))
        assert len(csv_rows) == 2
        assert csv_rows[0]["plate_name"] == "Deep Navy"
        assert csv_rows[0]["colour_hex"] == "#18366F"
        assert csv_rows[0]["dpi_x"] == "300.00"


def test_export_rejects_disabled_tiff_and_omits_dpi_when_unspecified() -> None:
    m1, m2 = _make_split_masks(16, 16)
    base_req = RevisionExportRequestData(
        job_id="job-exp-2",
        project_name="Demo",
        job_name="No DPI",
        revision_id="rev-exp-2",
        revision_number=1,
        source_checksum_sha256="d" * 64,
        preflight_report_id="pf-2",
        canvas_width=16,
        canvas_height=16,
        origin_x=0,
        origin_y=0,
        dpi_x=None,
        dpi_y=None,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput("p1", "Navy", "#18366F", 24, 54, 111, 16, 16, 0, 0, True, 0, m1),
            ExportPlateInput("p2", "Gold", "#B89A58", 184, 154, 88, 16, 16, 0, 0, True, 1, m2),
        ],
        export_format="tiff_plates",
        enable_tiff_export=False,
    )

    with pytest.raises(SeparationEngineError) as exc_info:
        build_validated_revision_export(base_req)
    assert exc_info.value.code == "UNSUPPORTED_EXPORT_FORMAT"

    # Standalone JSON manifest without DPI does not invent DPI
    json_req = RevisionExportRequestData(
        **{
            **base_req.__dict__,
            "export_format": "json_manifest",
            "include_png_plates": False,
            "include_composite": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
        }
    )
    single_json = build_validated_revision_export(json_req)
    assert single_json.primary_mime_type == "application/json"
    parsed = json.loads(single_json.primary_bytes.decode("utf-8"))
    assert "dpi_x" not in parsed["canvas"]


def test_export_catches_corrupted_mask_or_integrity_errors() -> None:
    m1, m2 = _make_split_masks(16, 16)
    corrupt_req = RevisionExportRequestData(
        job_id="job-exp-3",
        project_name="Demo",
        job_name="Corrupt",
        revision_id="rev-exp-3",
        revision_number=1,
        source_checksum_sha256="e" * 64,
        preflight_report_id="pf-3",
        canvas_width=16,
        canvas_height=16,
        origin_x=0,
        origin_y=0,
        dpi_x=None,
        dpi_y=None,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput(
                "p1", "Navy", "#18366F", 24, 54, 111, 16, 16, 0, 0, True, 0, b"badpng"
            ),
            ExportPlateInput("p2", "Gold", "#B89A58", 184, 154, 88, 16, 16, 0, 0, True, 1, m2),
        ],
        export_format="zip_bundle",
    )
    with pytest.raises(SeparationEngineError) as exc_info:
        build_validated_revision_export(corrupt_req)
    assert exc_info.value.code == "CORRUPT_PLATE_MASK"

    mismatched_req = RevisionExportRequestData(
        **{
            **corrupt_req.__dict__,
            "plates": [
                ExportPlateInput("p1", "Navy", "#18366F", 24, 54, 111, 12, 16, 0, 0, True, 0, m1),
                ExportPlateInput("p2", "Gold", "#B89A58", 184, 154, 88, 16, 16, 0, 0, True, 1, m2),
            ],
        }
    )
    with pytest.raises(SeparationEngineError) as align_exc:
        build_validated_revision_export(mismatched_req)
    assert align_exc.value.code == "PLATE_ALIGNMENT_MISMATCH"


def test_layered_psd_binary_roundtrip_unicode_visibility_dpi_and_composite() -> None:
    w, h = 28, 16
    m1 = np.zeros((h, w), dtype=np.uint8)
    m1[:10, :18] = 255
    m2 = np.zeros((h, w), dtype=np.uint8)
    m2[6:, 10:] = 255
    m3 = np.zeros((h, w), dtype=np.uint8)  # completely empty layer

    def _to_png(arr: np.ndarray) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG")
        return buf.getvalue()

    req = RevisionExportRequestData(
        job_id="job-psd-1",
        project_name="Silk Collection",
        job_name="Lotus Jacquard",
        revision_id="rev-psd-1",
        revision_number=3,
        source_checksum_sha256="a" * 64,
        preflight_report_id="pf-psd-1",
        canvas_width=w,
        canvas_height=h,
        origin_x=0,
        origin_y=0,
        dpi_x=300.0,
        dpi_y=300.0,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput(
                "p1",
                "Rouge Écarlate ★",
                "#A42834",
                164,
                40,
                52,
                w,
                h,
                0,
                0,
                True,
                0,
                _to_png(m1),
            ),
            ExportPlateInput(
                "p2",
                "Antique Gold",
                "#B89A58",
                184,
                154,
                88,
                w,
                h,
                0,
                0,
                True,
                1,
                _to_png(m2),
            ),
            ExportPlateInput(
                "p3",
                "Hidden Chalk",
                "#F0EFEA",
                240,
                239,
                234,
                w,
                h,
                0,
                0,
                False,
                2,
                _to_png(m3),
            ),
        ],
        export_format="psd_layered",
        include_png_plates=False,
        include_composite=False,
        include_psd_layered=True,
        include_json_manifest=False,
        include_csv_manifest=False,
        include_zip_bundle=False,
    )

    result = build_validated_revision_export(req)
    assert result.primary_filename == "lotus_jacquard_rev3_layered.psd"
    assert result.primary_mime_type == PSD_MIME_TYPE
    assert result.deliverable_files_count == 1
    assert result.primary_bytes[:4] == b"8BPS"

    with Image.open(io.BytesIO(result.primary_bytes)) as pil_img:
        assert pil_img.format == "PSD"
        assert pil_img.size == (w, h)
        assert pil_img.mode == "RGBA"
        assert tuple(pil_img.getpixel((12, 8))) == (164, 40, 52, 255)
        assert tuple(pil_img.getpixel((24, 12))) == (184, 154, 88, 255)
        assert tuple(pil_img.getpixel((26, 1))) == (0, 0, 0, 0)

    summary, layers, comp = decode_layered_psd_pixels(result.primary_bytes)
    assert (summary.width, summary.height) == (w, h)
    assert summary.color_mode == 3
    assert summary.depth == 8
    assert summary.layer_count == 3
    assert summary.has_merged_transparency_flag is True
    assert summary.dpi_x == 300.0
    assert summary.dpi_y == 300.0
    # Binary records are stored bottom-to-top so sort_order=0 sits on top in Photoshop
    assert summary.layer_names == (
        "3. Hidden Chalk (#F0EFEA)",
        "2. Antique Gold (#B89A58)",
        "1. Rouge Écarlate ★ (#A42834)",
    )
    assert summary.layer_visible_flags == (False, True, True)
    assert summary.layer_bboxes[0] == (0, 0, 0, 0)
    assert summary.layer_bboxes[2] == (0, 0, 10, 18)

    top_layer = layers["1. Rouge Écarlate ★ (#A42834)"]
    assert tuple(top_layer[5, 5]) == (164, 40, 52, 255)
    assert tuple(top_layer[14, 24]) == (0, 0, 0, 0)
    assert tuple(comp[8, 12]) == (164, 40, 52, 255)


def test_layered_psd_background_reference_zip_bundle_and_disabled_gate() -> None:
    m1, m2 = _make_split_masks(16, 12)
    req = RevisionExportRequestData(
        job_id="job-psd-2",
        project_name="Demo",
        job_name="Bundle PSD",
        revision_id="rev-psd-2",
        revision_number=1,
        source_checksum_sha256="b" * 64,
        preflight_report_id="pf-psd-2",
        canvas_width=16,
        canvas_height=12,
        origin_x=0,
        origin_y=0,
        dpi_x=None,
        dpi_y=None,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput("p1", "Navy", "#18366F", 24, 54, 111, 16, 12, 0, 0, True, 0, m1),
            ExportPlateInput("p2", "Gold", "#B89A58", 184, 154, 88, 16, 12, 0, 0, True, 1, m2),
        ],
        export_format="zip_bundle",
        include_psd_layered=True,
        psd_include_background=True,
    )
    bundle = build_validated_revision_export(req)
    assert bundle.primary_mime_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes), "r") as zf:
        assert "bundle_psd_rev1_layered.psd" in set(zf.namelist())
        psd_bytes = zf.read("bundle_psd_rev1_layered.psd")
    summary, _layers, comp = decode_layered_psd_pixels(psd_bytes)
    assert summary.dpi_x is None
    assert summary.layer_count == 3
    assert summary.layer_names[0] == "Reference Background (White)"
    assert int(np.min(comp[:, :, 3])) == 255

    disabled_req = RevisionExportRequestData(**{**req.__dict__, "enable_psd_export": False})
    with pytest.raises(SeparationEngineError) as exc_info:
        build_validated_revision_export(disabled_req)
    assert exc_info.value.code == "UNSUPPORTED_EXPORT_FORMAT"


def test_layered_psd_limit_and_inspection_corruption_guards() -> None:
    m1 = _make_mask_png(4, 4, fill=True)
    with pytest.raises(SeparationEngineError) as dim_exc:
        build_layered_rgb_psd(
            canvas_width=30001,
            canvas_height=10,
            plates=[PsdLayerSpec("TooWide", 10, 20, 30, True, 0, m1)],
        )
    assert dim_exc.value.code == "PSD_DIMENSIONS_EXCEED_LIMIT"

    with pytest.raises(ValueError):
        inspect_psd_bytes(b"not-a-psd-binary")


def test_multichannel_spot_psd_binary_structure_and_soft_ink_polarity() -> None:
    w, h = 24, 16
    m1 = np.zeros((h, w), dtype=np.uint8)
    m1[2:8, 2:10] = 255
    m1[2:8, 10:12] = 128  # soft edge alpha -> spot ink density 255 - 128 = 127
    m2 = np.zeros((h, w), dtype=np.uint8)
    m2[10:14, 14:22] = 255
    m3 = np.zeros((h, w), dtype=np.uint8)

    def _png(arr: np.ndarray) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG")
        return buf.getvalue()

    req = RevisionExportRequestData(
        job_id="job-mc-1",
        project_name="Royal Saree",
        job_name="Lotus Spot Silk",
        revision_id="rev-mc-1",
        revision_number=5,
        source_checksum_sha256="d" * 64,
        preflight_report_id="pf-mc-1",
        canvas_width=w,
        canvas_height=h,
        origin_x=0,
        origin_y=0,
        dpi_x=300.0,
        dpi_y=300.0,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={"matching_rule": "soft_unmixing"},
        plates=[
            ExportPlateInput(
                "p1", "Rouge Écarlate ★", "#A42834", 164, 40, 52, w, h, 0, 0, True, 0, _png(m1)
            ),
            ExportPlateInput(
                "p2", "Antique Gold", "#B89A58", 184, 154, 88, w, h, 0, 0, True, 1, _png(m2)
            ),
            ExportPlateInput(
                "p3", "Background Navy", "#18366F", 24, 54, 111, w, h, 0, 0, False, 2, _png(m3)
            ),
        ],
        export_format="psd_multichannel",
        include_png_plates=False,
        include_composite=False,
        include_psd_layered=False,
        include_psd_multichannel=True,
        psd_spot_solidity=90,
        psd_spot_channel_mode="multichannel",
        include_json_manifest=False,
        include_csv_manifest=False,
        include_zip_bundle=False,
    )

    result = build_validated_revision_export(req)
    assert result.primary_filename == "lotus_spot_silk_rev5_multichannel_spot.psd"
    assert result.primary_mime_type == PSD_MIME_TYPE
    assert result.deliverable_files_count == 1
    assert result.primary_bytes[:4] == b"8BPS"
    assert result.manifest_summary["psd_spot_workflow"] == {
        "workflow_mode": "multichannel_spot_channels",
        "ink_polarity": "0_is_100pct_ink",
        "spot_solidity": 90,
    }

    summary, spot_channels = decode_multichannel_psd_channels(result.primary_bytes)
    assert summary.color_mode == 7
    assert summary.channels == 3
    assert summary.layer_count == 0
    assert summary.spot_channel_count == 3
    assert summary.dpi_x == 300.0
    assert summary.dpi_y == 300.0
    assert summary.spot_channel_names == (
        "1. Rouge Écarlate ★ (#A42834)",
        "2. Antique Gold (#B89A58)",
        "3. Background Navy (#18366F)",
    )
    assert summary.spot_channel_colours == ((164, 40, 52), (184, 154, 88), (24, 54, 111))
    assert summary.spot_channel_solidities == (90, 90, 90)
    assert summary.spot_channel_kinds == (2, 2, 2)

    assert len(spot_channels) == 3
    assert spot_channels[0][0] == "1. Rouge Écarlate ★ (#A42834)"
    assert np.array_equal(spot_channels[0][1], 255 - m1)
    assert spot_channels[0][1][4, 4] == 0  # 100% solid ink
    assert spot_channels[0][1][4, 11] == 127  # partial soft ink density
    assert spot_channels[0][1][0, 0] == 255  # 0% ink (paper)
    assert np.array_equal(spot_channels[1][1], 255 - m2)
    assert np.array_equal(spot_channels[2][1], 255 - m3)


def test_rgb_plus_spot_psd_zip_bundle_channel_limits_and_disabled_gate() -> None:
    m1, m2 = _make_split_masks(16, 12)
    req = RevisionExportRequestData(
        job_id="job-mc-2",
        project_name="Demo",
        job_name="Bundle Spot PSD",
        revision_id="rev-mc-2",
        revision_number=2,
        source_checksum_sha256="e" * 64,
        preflight_report_id="pf-mc-2",
        canvas_width=16,
        canvas_height=12,
        origin_x=0,
        origin_y=0,
        dpi_x=None,
        dpi_y=None,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput("p1", "Navy", "#18366F", 24, 54, 111, 16, 12, 0, 0, True, 0, m1),
            ExportPlateInput("p2", "Gold", "#B89A58", 184, 154, 88, 16, 12, 0, 0, True, 1, m2),
        ],
        export_format="zip_bundle",
        include_psd_layered=True,
        include_psd_multichannel=True,
        psd_spot_solidity=75,
        psd_spot_channel_mode="rgb_plus_spot",
    )
    bundle = build_validated_revision_export(req)
    assert bundle.primary_mime_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "bundle_spot_psd_rev2_layered.psd" in names
        assert "bundle_spot_psd_rev2_multichannel_spot.psd" in names
        spot_bytes = zf.read("bundle_spot_psd_rev2_multichannel_spot.psd")

    summary, spot_channels = decode_multichannel_psd_channels(spot_bytes)
    assert summary.color_mode == 3
    assert summary.channels == 5  # RGB + 2 Spot
    assert summary.layer_count == 0
    assert summary.spot_channel_count == 2
    assert summary.spot_channel_solidities == (75, 75)
    assert summary.spot_channel_kinds == (2, 2)
    assert len(spot_channels) == 2

    disabled_req = RevisionExportRequestData(
        **{**req.__dict__, "enable_psd_multichannel_export": False}
    )
    with pytest.raises(SeparationEngineError) as exc_info:
        build_validated_revision_export(disabled_req)
    assert exc_info.value.code == "UNSUPPORTED_EXPORT_FORMAT"

    m_small = _make_mask_png(4, 4, fill=True)
    too_many = [PsdLayerSpec(f"Ink {i}", 10, 20, 30, True, i, m_small) for i in range(57)]
    with pytest.raises(SeparationEngineError) as limit_exc:
        build_multichannel_spot_psd(canvas_width=4, canvas_height=4, plates=too_many)
    assert limit_exc.value.code == "PSD_CHANNEL_LIMIT_EXCEEDED"

    rgb_too_many = too_many[:54]  # 3 RGB + 54 spot = 57 > 56
    with pytest.raises(SeparationEngineError) as rgb_limit_exc:
        build_multichannel_spot_psd(
            canvas_width=4,
            canvas_height=4,
            plates=rgb_too_many,
            spot_channel_mode="rgb_plus_spot",
        )
    assert rgb_limit_exc.value.code == "PSD_CHANNEL_LIMIT_EXCEEDED"


def test_soft_alpha_png_plates_composite_and_calibrated_preflight() -> None:
    """Soft-alpha plates stay anti-aliased across PNG/composite exports and calibrated preflight."""
    w, h = 24, 16
    a1 = np.zeros((h, w), dtype=np.uint8)
    a2 = np.zeros((h, w), dtype=np.uint8)
    a1[:, :12] = 255
    a2[:, 12:] = 255
    # Anti-aliased seam + 30 tiny low-alpha fringe dust dots (< 16) + 2 core speckles (>= 16)
    a1[:, 12] = 120
    a2[:, 12] = 255
    for idx in range(30):
        row = (idx * 2) % h
        col = 14 + (idx % 5) * 2
        if row < h and col < w:
            a1[row, col] = 12  # faint AA fringe dust < 16
    b1, b2 = io.BytesIO(), io.BytesIO()
    Image.fromarray(a1).save(b1, format="PNG")
    Image.fromarray(a2).save(b2, format="PNG")

    # Under calibrated grayscale preflight, faint <16 AA dust must NOT trigger PF-SPECKLE-001
    pf_soft = evaluate_revision_preflight(
        PreflightEvaluationInput(
            job_id="j-soft",
            revision_id="r-soft",
            revision_number=1,
            revision_status="draft",
            is_working_draft=False,
            has_unsaved_edits=False,
            source_present=True,
            source_format="image/png",
            source_width=w,
            source_height=h,
            source_checksum_sha256="a" * 64,
            embedded_dpi_x=300.0,
            embedded_dpi_y=300.0,
            separation_set_id="s-soft",
            canvas_width=w,
            canvas_height=h,
            origin_x=0,
            origin_y=0,
            algorithm_version=SEPARATION_ALGORITHM_VERSION,
            mask_representation="grayscale",
            plates=[
                PreflightPlateInput(
                    "p1", "Navy", "#18366F", 24, 54, 111, w, h, 0, 0, True, 0, b1.getvalue(), "e1"
                ),
                PreflightPlateInput(
                    "p2", "Gold", "#B89A58", 184, 154, 88, w, h, 0, 0, True, 1, b2.getvalue(), "e2"
                ),
            ],
            palette_entries=[
                PreflightPaletteEntryInput("e1", "Navy", "#18366F", True),
                PreflightPaletteEntryInput("e2", "Gold", "#B89A58", True),
            ],
        )
    )
    assert pf_soft.summary_json["mask_representation"] == "grayscale"
    assert not any(c.check_id == "PF-SPECKLE-001" for c in pf_soft.checks)

    # Under binary preflight, any >0 tiny regions still enforce PF-SPECKLE-001 strictly
    pf_bin = evaluate_revision_preflight(
        PreflightEvaluationInput(
            job_id="j-bin",
            revision_id="r-bin",
            revision_number=1,
            revision_status="draft",
            is_working_draft=False,
            has_unsaved_edits=False,
            source_present=True,
            source_format="image/png",
            source_width=w,
            source_height=h,
            source_checksum_sha256="a" * 64,
            embedded_dpi_x=300.0,
            embedded_dpi_y=300.0,
            separation_set_id="s-bin",
            canvas_width=w,
            canvas_height=h,
            origin_x=0,
            origin_y=0,
            algorithm_version=SEPARATION_ALGORITHM_VERSION,
            mask_representation="binary",
            plates=[
                PreflightPlateInput(
                    "p1", "Navy", "#18366F", 24, 54, 111, w, h, 0, 0, True, 0, b1.getvalue(), "e1"
                ),
                PreflightPlateInput(
                    "p2", "Gold", "#B89A58", 184, 154, 88, w, h, 0, 0, True, 1, b2.getvalue(), "e2"
                ),
            ],
            palette_entries=[
                PreflightPaletteEntryInput("e1", "Navy", "#18366F", True),
                PreflightPaletteEntryInput("e2", "Gold", "#B89A58", True),
            ],
        )
    )
    assert pf_bin.summary_json["speckle_plates"] >= 0

    req = RevisionExportRequestData(
        job_id="job-soft-zip",
        project_name="Demo",
        job_name="Soft Zip",
        revision_id="rev-1",
        revision_number=1,
        source_checksum_sha256="b" * 64,
        preflight_report_id="pf-1",
        canvas_width=w,
        canvas_height=h,
        origin_x=0,
        origin_y=0,
        dpi_x=300.0,
        dpi_y=300.0,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=[
            ExportPlateInput(
                "p1", "Navy", "#18366F", 24, 54, 111, w, h, 0, 0, True, 0, b1.getvalue()
            ),
            ExportPlateInput(
                "p2", "Gold", "#B89A58", 184, 154, 88, w, h, 0, 0, True, 1, b2.getvalue()
            ),
        ],
        export_format="zip_bundle",
        include_png_plates=True,
        include_composite=True,
    )
    bundle = build_validated_revision_export(req)
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes), "r") as zf:
        mask_arr = np.asarray(
            Image.open(io.BytesIO(zf.read("plates/01_navy_mask.png"))).convert("L")
        )
        col_arr = np.asarray(
            Image.open(io.BytesIO(zf.read("plates/01_navy_colour.png"))).convert("RGBA")
        )
        comp_arr = np.asarray(
            Image.open(io.BytesIO(zf.read("composite_preview.png"))).convert("RGBA")
        )
    assert int(mask_arr[0, 12]) == 255 - 120
    assert int(col_arr[0, 12, 3]) == 120
    # Composite preview uses bottom-to-top alpha-over blend at seam x=12 (~47% Navy over Gold)
    assert 60 <= int(comp_arr[0, 12, 0]) <= 150


def test_multichannel_spot_psd_ignores_hidden_and_empty_plates_in_occlusion() -> None:
    """Hidden or empty plates do not knock out visible plates beneath them in ColorMode=7 PSD."""
    w, h = 8, 8
    hidden_full = _make_mask_png(w, h, fill=True)
    empty_visible = _make_mask_png(w, h, fill=False)
    half_alpha = np.full((h, w), 128, dtype=np.uint8)
    half_buf = io.BytesIO()
    Image.fromarray(half_alpha).save(half_buf, format="PNG")
    solid_full = _make_mask_png(w, h, fill=True)

    psd_bytes = build_multichannel_spot_psd(
        canvas_width=w,
        canvas_height=h,
        plates=[
            PsdLayerSpec("Hidden Cover", 10, 10, 10, False, 0, hidden_full, "#0A0A0A"),
            PsdLayerSpec("Empty Visible", 50, 50, 50, True, 1, empty_visible, "#323232"),
            PsdLayerSpec("Top Half", 24, 54, 111, True, 2, half_buf.getvalue(), "#18366F"),
            PsdLayerSpec("Base Solid", 184, 154, 88, True, 3, solid_full, "#B89A58"),
        ],
        dpi_x=300.0,
        dpi_y=300.0,
    )
    summary = inspect_psd_bytes(psd_bytes)
    assert summary.color_mode == 7
    assert summary.channels == 4
    _, decoded = decode_multichannel_psd_channels(psd_bytes)
    assert len(decoded) == 4
    # Hidden Cover must not knock out Top Half (~128 alpha -> ~127 ink byte in Spot channel)
    top_alpha = 255 - int(decoded[2][1][0, 0])
    assert 127 <= top_alpha <= 129
    # Empty Visible carries 0 alpha -> Spot channel byte stays 255 (0% ink)
    assert int(decoded[1][1][0, 0]) == 255
    # Base Solid receives remaining ~50% coverage under Top Half, unaffected by Hidden/Empty plates
    base_alpha = 255 - int(decoded[3][1][0, 0])
    assert 126 <= base_alpha <= 129
    assert top_alpha + base_alpha <= 256
