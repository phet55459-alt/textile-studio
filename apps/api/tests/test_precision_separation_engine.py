"""Regression and integration tests for ultra-precise textile colour separation,
soft-alpha PSD/ORA round-trips, perceptual near-exact extraction, and validation telemetry.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from engines.benchmarks.fixtures import generate_benchmark_suite
from engines.benchmarks.metrics import evaluate_reconstruction
from engines.palette import (
    PaletteEngineError,
    StructuralRegionProvider,
    analyze_image_file,
)
from engines.palette.analyzer import load_normalized_srgb_from_file
from engines.palette.quantizer import ciede2000_distance_matrix, srgb_to_lab
from engines.separation import (
    ORA_MIME_TYPE,
    PSD_MIME_TYPE,
    PsdLayerSpec,
    SeparationEngineError,
    SeparationPaletteEntry,
    apply_brush_stroke_on_mask,
    build_layered_rgb_psd,
    build_multichannel_spot_psd,
    build_openraster_ora,
    decode_layered_psd_pixels,
    decode_multichannel_psd_channels,
    decode_plate_mask_alpha_png,
    generate_separation_plates_from_file,
    inspect_psd_bytes,
    render_tinted_plate_preview_from_mask_png,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.enums import AuthProvider, MembershipStatus, OrgRole
from app.core.rate_limit import get_rate_limiter
from app.core.security import hash_password
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import Base, Organization, OrganizationMembership, User


def _fixture_by_id(tmp_path: Path, case_id: str) -> Path:
    specs = {s.case_id: s.image_path for s in generate_benchmark_suite(tmp_path / "bench_fixtures")}
    return specs[case_id]


def _decode_rgba_png(png_bytes: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(png_bytes)) as im:
        return np.asarray(im.convert("RGBA"), dtype=np.uint8)


def test_rose_thin_dark_veins_preserved_and_soft_alpha_high_ssim(tmp_path: Path) -> None:
    """1-2 px dark rose veins (#4E0A18) survive extraction and achieve >=0.985 SSIM at K=10."""
    rose_path = _fixture_by_id(tmp_path, "cat03_rose_veins")

    pal_res = analyze_image_file(
        rose_path,
        mode="quantized",
        target_colour_count=10,
        strategy="auto",
    )
    assert len(pal_res.entries) == 10
    assert pal_res.metadata.unique_colour_count > 1000

    # Deep vein colour (#4E0A18 -> RGB (78, 10, 24)) must match a dark red/burgundy ink (<12 DE00)
    vein_lab = srgb_to_lab(np.array([[78, 10, 24]], dtype=np.uint8))
    pal_lab = srgb_to_lab(
        np.array([[e.rgb_r, e.rgb_g, e.rgb_b] for e in pal_res.entries], dtype=np.uint8)
    )
    min_vein_de = float(np.min(ciede2000_distance_matrix(vein_lab, pal_lab)))
    assert min_vein_de <= 12.0

    entries = [
        SeparationPaletteEntry(
            palette_entry_id=e.entry_key,
            entry_key=e.entry_key,
            name=e.display_name,
            hex_value=e.hex_value,
            rgb_r=e.rgb_r,
            rgb_g=e.rgb_g,
            rgb_b=e.rgb_b,
            sort_order=e.sort_order,
            is_selected=True,
        )
        for e in pal_res.entries
    ]
    sep_soft = generate_separation_plates_from_file(
        rose_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        region_provider=StructuralRegionProvider(),
    )
    assert sep_soft.mask_representation == "grayscale"
    assert len(sep_soft.plates) == 10
    assert sep_soft.validation is not None
    assert sep_soft.validation.is_valid
    assert sep_soft.validation.ssim >= 0.985
    assert sep_soft.validation.psnr_db >= 36.0
    assert sep_soft.validation.boundary_f1 >= 0.96
    assert sep_soft.validation.overlapping_pixels > 0


def test_similar_low_de_shades_preserve_midnight_navy(tmp_path: Path) -> None:
    """Subtle deep midnight (#162238) is retained cleanly alongside black without AA pollution."""
    shades_path = _fixture_by_id(tmp_path, "cat07_similar_shades")

    pal_res = analyze_image_file(shades_path, mode="quantized", target_colour_count=8)
    assert len(pal_res.entries) == 8

    midnight_lab = srgb_to_lab(np.array([[22, 34, 56]], dtype=np.uint8))
    pal_lab = srgb_to_lab(
        np.array([[e.rgb_r, e.rgb_g, e.rgb_b] for e in pal_res.entries], dtype=np.uint8)
    )
    assert float(np.min(ciede2000_distance_matrix(midnight_lab, pal_lab))) <= 5.0

    entries = [
        SeparationPaletteEntry(
            e.entry_key, e.entry_key, e.display_name, e.hex_value,
            e.rgb_r, e.rgb_g, e.rgb_b, e.sort_order, True,
        )
        for e in pal_res.entries
    ]
    sep = generate_separation_plates_from_file(
        shades_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
    )
    assert sep.validation is not None
    assert sep.validation.ssim >= 0.995
    assert sep.validation.mae_rgb <= 0.8


def test_strict_exact_guard_vs_smart_perceptual_exact_grouping(tmp_path: Path) -> None:
    """
    Strict exact mode still blocks >max_exact_colours cleanly, while opt-in `perceptual_grouping`
    resolves >256-colour floral motifs accurately into grouped perceptual plates.
    """
    floral_path = _fixture_by_id(tmp_path, "cat02_complex_floral")

    with pytest.raises(PaletteEngineError) as exc_info:
        analyze_image_file(
            floral_path, mode="exact", max_exact_colours=256, perceptual_grouping=False
        )
    assert exc_info.value.code == "EXACT_COLOUR_LIMIT_EXCEEDED"

    grouped = analyze_image_file(
        floral_path,
        mode="exact",
        max_exact_colours=256,
        perceptual_grouping=True,
        exact_grouping_max_plates=28,
    )
    assert grouped.mode == "exact"
    assert grouped.resolved_strategy == "perceptual_exact"
    assert 12 <= len(grouped.entries) <= 28


def test_grayscale_soft_alpha_psd_and_openraster_roundtrip(tmp_path: Path) -> None:
    """
    Soft-alpha grayscale layers serialize into valid 8BPS PSD and OpenRaster (.ora) archives
    whose Photoshop bottom-to-top Normal blend matches Textile Studio's composite pixel-for-pixel.
    """
    rose_path = _fixture_by_id(tmp_path, "cat03_rose_veins")
    pal_res = analyze_image_file(rose_path, mode="quantized", target_colour_count=10)
    entries = [
        SeparationPaletteEntry(
            e.entry_key, e.entry_key, e.display_name, e.hex_value,
            e.rgb_r, e.rgb_g, e.rgb_b, e.sort_order, True,
        )
        for e in pal_res.entries
    ]
    sep_res = generate_separation_plates_from_file(
        rose_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
    )

    layer_specs = [
        PsdLayerSpec(
            name=pl.name,
            rgb_r=pl.rgb_r,
            rgb_g=pl.rgb_g,
            rgb_b=pl.rgb_b,
            is_visible=True,
            sort_order=pl.sort_order,
            mask_png_bytes=pl.mask_png_bytes,
        )
        for pl in sep_res.plates
    ]

    psd_bytes = build_layered_rgb_psd(
        canvas_width=sep_res.canvas_width,
        canvas_height=sep_res.canvas_height,
        plates=layer_specs,
        dpi_x=300.0,
        dpi_y=300.0,
    )
    summary, layers_rgba, psd_comp = decode_layered_psd_pixels(psd_bytes)
    assert summary.layer_count == 10
    assert summary.has_merged_transparency_flag is True

    # Verify true soft alpha (0 < a < 255) survived PackBits encoding inside individual PSD layers!
    has_fractional_alpha = any(
        bool(np.any((rgba[:, :, 3] > 0) & (rgba[:, :, 3] < 255)))
        for rgba in layers_rgba.values()
    )
    assert has_fractional_alpha is True

    sep_comp = _decode_rgba_png(sep_res.composite_png_bytes)
    assert float(np.max(np.abs(psd_comp.astype(np.int16) - sep_comp.astype(np.int16)))) <= 1

    # Verify tinted plate preview and brush stroke preserve soft alpha on untouched boundaries
    target_plate = next(
        pl
        for pl in sep_res.plates
        if np.any(
            (
                a := decode_plate_mask_alpha_png(
                    pl.mask_png_bytes,
                    expected_width=sep_res.canvas_width,
                    expected_height=sep_res.canvas_height,
                )
            )
            > 0
        )
        and np.any((a > 0) & (a < 255))
        and np.any(a == 0)
    )
    tinted_bytes = render_tinted_plate_preview_from_mask_png(
        target_plate.mask_png_bytes,
        canvas_width=sep_res.canvas_width,
        canvas_height=sep_res.canvas_height,
        rgb_r=target_plate.rgb_r,
        rgb_g=target_plate.rgb_g,
        rgb_b=target_plate.rgb_b,
    )
    tinted_rgba = _decode_rgba_png(tinted_bytes)
    orig_alpha = decode_plate_mask_alpha_png(
        target_plate.mask_png_bytes,
        expected_width=sep_res.canvas_width,
        expected_height=sep_res.canvas_height,
    )
    assert np.array_equal(tinted_rgba[:, :, 3], orig_alpha)

    empty_y, empty_x = np.argwhere(orig_alpha == 0)[0]
    edited_png, _, _, _, changed = apply_brush_stroke_on_mask(
        target_plate.mask_png_bytes,
        canvas_width=sep_res.canvas_width,
        canvas_height=sep_res.canvas_height,
        points=[[int(empty_x), int(empty_y)], [int(empty_x), int(empty_y)]],
        size_px=1,
        paint_value=255,
    )
    edited_alpha = decode_plate_mask_alpha_png(
        edited_png,
        expected_width=sep_res.canvas_width,
        expected_height=sep_res.canvas_height,
    )
    assert changed >= 1
    assert np.any((edited_alpha > 0) & (edited_alpha < 255))

    # OpenRaster (.ora) verification
    ora_bytes = build_openraster_ora(
        canvas_width=sep_res.canvas_width,
        canvas_height=sep_res.canvas_height,
        plates=layer_specs,
    )
    with zipfile.ZipFile(io.BytesIO(ora_bytes), "r") as zf:
        assert zf.read("mimetype").decode("ascii") == ORA_MIME_TYPE
        stack_xml = zf.read("stack.xml").decode("utf-8")
        assert "<layer " in stack_xml
        assert "mergedimage.png" in set(zf.namelist())
        merged_ora = _decode_rgba_png(zf.read("mergedimage.png"))
        assert float(np.max(np.abs(merged_ora.astype(np.int16) - sep_comp.astype(np.int16)))) <= 1


@pytest.fixture
def precision_api_env(tmp_path: Path) -> Generator[dict[str, Any], None, None]:
    get_rate_limiter().reset()
    db_file = tmp_path / "precision_api.db"
    storage_dir = tmp_path / "storage"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)

    test_settings = Settings(
        app_env="test",
        auth_provider="local",
        auth_secret="precision-api-test-secret-with-safe-length-32",
        auth_rate_limit_requests=100,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
        storage_backend="local",
        local_storage_path=storage_dir,
        analysis_max_exact_colours=256,
        enable_psd_export=True,
    )

    with session_factory() as session:
        org = Organization(name="Mill Test", slug="mill-test")
        session.add(org)
        session.flush()
        roles = seed_role_catalog(session)
        user = User(
            email="lead@mill.test",
            full_name="Lead Prepress",
            password_hash=hash_password("TestPass123!"),
            auth_provider=AuthProvider.LOCAL,
            is_active=True,
        )
        session.add(user)
        session.flush()
        session.add(
            OrganizationMembership(
                organization_id=org.id,
                user_id=user.id,
                role_id=roles[OrgRole.PREPRESS_OPERATOR].id,
                status=MembershipStatus.ACTIVE,
            )
        )
        session.commit()
        org_id = str(org.id)

    def override_db() -> Generator[Session, None, None]:
        with session_factory() as db:
            yield db

    app: FastAPI = create_app()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as client:
        yield {"client": client, "org_id": org_id}

    app.dependency_overrides.clear()
    engine.dispose()


def test_api_perceptual_exact_and_grayscale_psd_end_to_end(
    precision_api_env: dict[str, Any], tmp_path: Path
) -> None:
    """
    Full API workflow: >256-colour floral -> perceptual_grouping Exact analysis -> confirm ->
    grayscale soft-alpha separation with SSIM telemetry -> brush edit preserving draft -> PSD.
    """
    client: TestClient = precision_api_env["client"]
    org_id: str = precision_api_env["org_id"]

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "lead@mill.test", "password": "TestPass123!"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["ts_csrf"]

    proj_id = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Rose Repeat"},
    ).json()["id"]
    job_id = client.post(
        f"/api/v1/organizations/{org_id}/projects/{proj_id}/jobs",
        json={"name": "Rose Scarf", "workflow_type": "colour_layers"},
    ).json()["id"]

    rose_path = _fixture_by_id(tmp_path, "cat03_rose_veins")
    up = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/artwork",
        files={"file": ("rose.png", rose_path.read_bytes(), "image/png")},
    )
    assert up.status_code == 201
    asset_id = up.json()["source_asset"]["id"]

    ana = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis",
        json={
            "mode": "exact",
            "perceptual_grouping": True,
            "exact_grouping_max_plates": 20,
            "source_asset_id": asset_id,
        },
    )
    assert ana.status_code == 202
    pal_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/analysis").json()
    pal = pal_state["latest_palette"]
    assert pal is not None
    assert 10 <= len(pal["entries"]) <= 20

    assert (
        client.patch(
            f"/api/v1/organizations/{org_id}/palettes/{pal['id']}",
            json={"is_confirmed": True},
        ).status_code
        == 200
    )

    sep = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations",
        json={
            "palette_id": pal["id"],
            "matching_rule": "nearest_cielab",
            "mask_representation": "grayscale",
        },
    )
    assert sep.status_code == 202
    sep_state = client.get(f"/api/v1/organizations/{org_id}/jobs/{job_id}/separations").json()
    sep_set = sep_state["active_separation_set"]
    assert sep_set["mask_representation"] == "grayscale"
    val = sep_set["settings_json"]["validation"]
    assert val["ssim"] >= 0.985
    assert val["psnr_db"] >= 35.0
    assert val["overlapping_pixels"] > 0

    # Edit first plate and save revision preserving grayscale mask_representation
    first_plate = sep_set["plates"][0]
    edit_res = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{sep_set['id']}/edits",
        json={
            "plate_id": first_plate["id"],
            "operation_type": "brush",
            "parameters": {"size": 1, "points": [[0, 0], [2, 0]]},
        },
    )
    assert edit_res.status_code == 200
    draft_set = edit_res.json()["separation_set"]
    assert draft_set["mask_representation"] == "grayscale"

    save_res = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/separation-sets/{draft_set['id']}/save-revision",
        json={"notes": "Cleaned edge pixel"},
    )
    assert save_res.status_code == 200
    saved_rev_id = save_res.json()["separation_set"]["revision_id"]

    # Run preflight cleanly on saved grayscale revision before export
    pf_res = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/revisions/{saved_rev_id}/preflight"
    )
    assert pf_res.status_code == 201, pf_res.text
    assert pf_res.json()["has_blocking_errors"] is False

    # Export Layered PSD from the saved grayscale revision
    exp_res = client.post(
        f"/api/v1/organizations/{org_id}/jobs/{job_id}/exports",
        json={
            "revision_id": saved_rev_id,
            "export_format": "psd_layered",
            "include_psd_layered": True,
            "include_png_plates": False,
            "include_composite": False,
            "include_json_manifest": False,
            "include_csv_manifest": False,
            "include_zip_bundle": False,
            "warning_acknowledged": True,
        },
    )
    assert exp_res.status_code == 202
    exp_id = exp_res.json()["id"]
    dl = client.get(f"/api/v1/organizations/{org_id}/exports/{exp_id}/download")
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith(PSD_MIME_TYPE)
    psd_summary = inspect_psd_bytes(dl.content)
    # Print-ready by default: locked paper layer + one layer and one spot channel per ink,
    # even from a grayscale revision (soft plates resolve to one screen per pixel).
    assert psd_summary.layer_count == len(pal["entries"]) + 1
    assert psd_summary.layer_names[0] == "Paper (white)"
    assert psd_summary.spot_channel_count == len(pal["entries"])


def test_soft_alpha_guided_despeckle_and_multichannel_spot_psd(tmp_path: Path) -> None:
    """Soft-alpha guided separation cuts speckles, improves ΔE2000/SSIM, and writes ColorMode=7."""
    import cv2

    floral_path = _fixture_by_id(tmp_path, "cat02_complex_floral")
    w, h, rgb_src, alpha_src = load_normalized_srgb_from_file(floral_path)
    vis = (
        (alpha_src >= 128)
        if alpha_src is not None
        else np.ones(rgb_src.shape[:2], dtype=np.bool_)
    )

    pal_res = analyze_image_file(
        floral_path,
        mode="quantized",
        target_colour_count=12,
        strategy="auto",
    )
    entries = [
        SeparationPaletteEntry(
            palette_entry_id=e.entry_key,
            entry_key=e.entry_key,
            name=e.display_name,
            hex_value=e.hex_value,
            rgb_r=e.rgb_r,
            rgb_g=e.rgb_g,
            rgb_b=e.rgb_b,
            sort_order=e.sort_order,
            is_selected=True,
        )
        for e in pal_res.entries
    ]
    k_cnt = len(entries)

    legacy_bin = generate_separation_plates_from_file(
        floral_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="binary",
        edge_refine=False,
        min_speckle_px=0,
    )
    soft_clean = generate_separation_plates_from_file(
        floral_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        edge_refine=True,
        min_speckle_px=2,
    )

    def _tiny_counts(res_obj: Any) -> tuple[int, int]:
        counts: list[int] = []
        for p in res_obj.plates:
            m = decode_plate_mask_alpha_png(p.mask_png_bytes, expected_width=w, expected_height=h)
            n_cc, _, st, _ = cv2.connectedComponentsWithStats(
                (m > 0).astype(np.uint8), connectivity=8
            )
            counts.append(
                int(np.count_nonzero(st[1:, cv2.CC_STAT_AREA] <= 2)) if n_cc > 1 else 0
            )
        return sum(counts), max(counts)

    legacy_sum, _ = _tiny_counts(legacy_bin)
    soft_sum, soft_max = _tiny_counts(soft_clean)
    assert soft_sum < legacy_sum
    assert soft_sum <= max(25, int(legacy_sum * 0.25))
    assert soft_max < 25

    assert soft_clean.validation is not None
    assert soft_clean.validation.missing_opaque_pixels == 0
    legacy_ssim = legacy_bin.validation.ssim if legacy_bin.validation else 0.0
    assert soft_clean.validation.ssim > legacy_ssim

    masks_soft = [
        decode_plate_mask_alpha_png(p.mask_png_bytes, expected_width=w, expected_height=h)
        for p in soft_clean.plates
    ]
    met_soft, _ = evaluate_reconstruction(
        source_rgb=rgb_src,
        visible_mask=vis,
        reconstructed_rgba=_decode_rgba_png(soft_clean.composite_png_bytes),
        plate_masks_u8=masks_soft,
    )
    masks_bin = [
        decode_plate_mask_alpha_png(p.mask_png_bytes, expected_width=w, expected_height=h)
        for p in legacy_bin.plates
    ]
    met_bin, _ = evaluate_reconstruction(
        source_rgb=rgb_src,
        visible_mask=vis,
        reconstructed_rgba=_decode_rgba_png(legacy_bin.composite_png_bytes),
        plate_masks_u8=masks_bin,
    )
    assert met_soft.ssim >= 0.985
    assert met_soft.mean_delta_e00 < met_bin.mean_delta_e00

    # No negligible low-alpha dust (1..8) should pollute cleaned plates
    for m_u8 in masks_soft:
        assert not np.any((m_u8 >= 1) & (m_u8 <= 8))

    # Build Multichannel Spot-Channel PSD and verify ColorMode=7 with K Spot channels
    psd_bytes = build_multichannel_spot_psd(
        canvas_width=w,
        canvas_height=h,
        dpi_x=300.0,
        dpi_y=300.0,
        spot_solidity=85,
        spot_channel_mode="multichannel",
        plates=[
            PsdLayerSpec(
                name=p.name,
                rgb_r=p.rgb_r,
                rgb_g=p.rgb_g,
                rgb_b=p.rgb_b,
                is_visible=True,
                sort_order=p.sort_order,
                mask_png_bytes=p.mask_png_bytes,
                colour_hex=p.colour_hex,
            )
            for p in soft_clean.plates
        ],
    )
    summary, spot_channels = decode_multichannel_psd_channels(psd_bytes)
    assert summary.color_mode == 7
    assert summary.channels == k_cnt
    assert summary.spot_channel_count == k_cnt
    assert summary.spot_channel_kinds == tuple([2] * k_cnt)
    assert summary.dpi_x == 300.0
    assert len(spot_channels) == k_cnt
    # Soft transitions preserved (0=100% ink .. 255=0% ink) and net spot ink <= 100%
    has_intermediate_tone = any(
        bool(np.any((ch_arr > 0) & (ch_arr < 255))) for _, ch_arr in spot_channels
    )
    assert has_intermediate_tone
    spot_planes = [
        (255 - ch_arr).astype(np.float32) / 255.0 for _, ch_arr in spot_channels
    ]
    spot_ink_sum = np.sum(np.stack(spot_planes, axis=0), axis=0)
    assert float(np.max(spot_ink_sum)) <= 1.02


def test_grayscale_region_provider_rose_veins_speckle_reduction_and_spot_accuracy(
    tmp_path: Path,
) -> None:
    """
    Grayscale mode invokes region_provider, hits >95% speckle reduction (< 25/plate) on dense
    veined floral artwork, and keeps exact_rgb metadata honest (`binary`, min_speckle_px=0).
    """
    import cv2

    rose_path = _fixture_by_id(tmp_path, "cat03_rose_veins")
    pal = analyze_image_file(rose_path, mode="quantized", target_colour_count=12)
    entries = [
        SeparationPaletteEntry(
            e.entry_key,
            e.entry_key,
            e.display_name,
            e.hex_value,
            e.rgb_r,
            e.rgb_g,
            e.rgb_b,
            e.sort_order,
            True,
        )
        for e in pal.entries
    ]

    class _CountingRegionProvider:
        def __init__(self) -> None:
            self.calls = 0
            self._inner = StructuralRegionProvider()

        def segment_regions(self, rgb: np.ndarray, visible_mask: np.ndarray) -> np.ndarray:
            self.calls += 1
            return self._inner.segment_regions(rgb, visible_mask)

    bin0 = generate_separation_plates_from_file(
        rose_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="binary",
        edge_refine=False,
        min_speckle_px=0,
    )
    provider = _CountingRegionProvider()
    gs2 = generate_separation_plates_from_file(
        rose_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        edge_refine=True,
        min_speckle_px=2,
        region_provider=provider,
    )
    assert provider.calls == 1
    w, h = gs2.canvas_width, gs2.canvas_height

    def _core_tiny(res_obj: Any, min_a: int) -> list[int]:
        out: list[int] = []
        for pl in res_obj.plates:
            m = decode_plate_mask_alpha_png(pl.mask_png_bytes, expected_width=w, expected_height=h)
            n_cc, _, st, _ = cv2.connectedComponentsWithStats(
                (m >= min_a).astype(np.uint8), connectivity=8
            )
            out.append(int(np.count_nonzero(st[1:, cv2.CC_STAT_AREA] <= 2)) if n_cc > 1 else 0)
        return out

    bin_counts = _core_tiny(bin0, 1)
    gs_counts = _core_tiny(gs2, 16)
    assert max(gs_counts) < 25
    assert sum(gs_counts) <= int(sum(bin_counts) * 0.05)

    # Smooth 2-color gradient spot rendering accuracy in ColorMode=7 Multichannel PSD
    gw, gh = 64, 16
    c_top = np.array([250, 245, 230], dtype=np.float32)
    c_bot = np.array([120, 20, 20], dtype=np.float32)
    g_arr = np.zeros((gh, gw, 3), dtype=np.uint8)
    for x in range(gw):
        t = x / (gw - 1)
        g_arr[:, x] = np.rint((1.0 - t) * c_top + t * c_bot).astype(np.uint8)
    g_path = tmp_path / "grad2.png"
    Image.fromarray(g_arr).save(g_path, format="PNG")
    g_entries = [
        SeparationPaletteEntry("e0", "k0", "Cream", "#FAF5E6", 250, 245, 230, 0, True),
        SeparationPaletteEntry("e1", "k1", "DarkRed", "#781414", 120, 20, 20, 1, True),
    ]
    g_sep = generate_separation_plates_from_file(
        g_path,
        entries=g_entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        min_speckle_px=2,
    )
    g_psd = build_multichannel_spot_psd(
        canvas_width=gw,
        canvas_height=gh,
        plates=[
            PsdLayerSpec(
                pl.name,
                pl.rgb_r,
                pl.rgb_g,
                pl.rgb_b,
                True,
                pl.sort_order,
                pl.mask_png_bytes,
                pl.colour_hex,
            )
            for pl in g_sep.plates
        ],
    )
    _gs, g_chs = decode_multichannel_psd_channels(g_psd)
    a0 = (255.0 - g_chs[0][1].astype(np.float32)) / 255.0
    a1 = (255.0 - g_chs[1][1].astype(np.float32)) / 255.0
    assert float(np.max(a0 + a1)) <= 1.02
    spot_sim = np.full((gh, gw, 3), 255.0, dtype=np.float32)
    spot_sim = spot_sim * ((1.0 - a0[:, :, None]) + a0[:, :, None] * (c_top / 255.0))
    spot_sim = spot_sim * ((1.0 - a1[:, :, None]) + a1[:, :, None] * (c_bot / 255.0))
    assert float(np.mean(np.abs(spot_sim - g_arr.astype(np.float32)))) < 4.0

    # exact_rgb normalizes effective mask_representation & min_speckle_px cleanly
    exact_p = tmp_path / "exact_flat.png"
    flat = np.full((16, 16, 3), [250, 245, 230], dtype=np.uint8)
    flat[4:12, 4:12] = [120, 20, 20]
    Image.fromarray(flat).save(exact_p, format="PNG")
    exact_res = generate_separation_plates_from_file(
        exact_p,
        entries=g_entries,
        matching_rule="exact_rgb",
        mask_representation="grayscale",
        min_speckle_px=4,
    )
    assert exact_res.mask_representation == "binary"
    assert exact_res.min_speckle_px == 0


def test_contrast_guarded_despeckle_and_region_provider_invocation(tmp_path: Path) -> None:
    """Despeckling cleans low-contrast noise without erasing high-contrast accents or holes."""
    w, h = 48, 48
    img = np.full((h, w, 3), [24, 54, 111], dtype=np.uint8)  # Deep Indigo background
    # 1px low-contrast speckle inside Indigo (almost Indigo #1D3E78 -> ~2-3 DE00)
    img[12, 12] = [34, 68, 128]
    # 1px bright Gold accent (#F5D042) inside Indigo (>60 DE00 contrast -> MUST survive!)
    img[24, 24] = [245, 208, 66]

    src_path = tmp_path / "contrast_speckle.png"
    Image.fromarray(img).save(src_path, format="PNG")

    entries = [
        SeparationPaletteEntry("e1", "c1", "Indigo", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c2", "Slate", "#284E8A", 40, 78, 138, 1, True),
        SeparationPaletteEntry("e3", "c3", "Gold", "#F5D042", 245, 208, 66, 2, True),
    ]

    class _CountingRegionProvider:
        def __init__(self) -> None:
            self.calls = 0

        def segment_regions(self, rgb: np.ndarray, visible_mask: np.ndarray) -> np.ndarray:
            self.calls += 1
            return np.where(visible_mask, 1, -1).astype(np.int32)

    provider = _CountingRegionProvider()
    res = generate_separation_plates_from_file(
        src_path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="binary",
        edge_refine=True,
        min_speckle_px=2,
        region_provider=provider,
    )
    # Binary screens go through the rotary spot core, which does its own contrast-aware
    # spatial reasoning; the legacy region provider is only consulted for tonal output.
    assert provider.calls == 0
    assert res.validation is not None and res.validation.missing_opaque_pixels == 0

    m_indigo = decode_plate_mask_alpha_png(
        res.plates[0].mask_png_bytes, expected_width=w, expected_height=h
    )
    m_slate = decode_plate_mask_alpha_png(
        res.plates[1].mask_png_bytes, expected_width=w, expected_height=h
    )
    m_gold = decode_plate_mask_alpha_png(
        res.plates[2].mask_png_bytes, expected_width=w, expected_height=h
    )
    # Low-contrast 1px Slate noise pixel absorbed cleanly into Indigo
    assert int(m_slate[12, 12]) == 0
    assert int(m_indigo[12, 12]) == 255
    # High-contrast 1px Gold micro-accent strictly protected!
    assert int(m_gold[24, 24]) == 255


def test_soft_alpha_and_speckle_boundary_edge_cases(tmp_path: Path) -> None:
    """Validate min_speckle_px bounds, <6x6 images, 1-colour, and all-out-of-tol fallbacks."""
    tiny_p = tmp_path / "tiny_4x4.png"
    tiny_arr = np.zeros((4, 4, 3), dtype=np.uint8)
    tiny_arr[:, :2] = [24, 54, 111]
    tiny_arr[:, 2:] = [184, 154, 88]
    Image.fromarray(tiny_arr).save(tiny_p, format="PNG")

    two_entries = [
        SeparationPaletteEntry("e1", "c1", "Navy", "#18366F", 24, 54, 111, 0, True),
        SeparationPaletteEntry("e2", "c2", "Gold", "#B89A58", 184, 154, 88, 1, True),
    ]

    for bad_speckle in (-1, 65, True):
        with pytest.raises(SeparationEngineError) as bad_exc:
            generate_separation_plates_from_file(
                tiny_p,
                entries=two_entries,
                matching_rule="nearest_cielab",
                mask_representation="grayscale",
                min_speckle_px=bad_speckle,
            )
        assert bad_exc.value.code == "INVALID_SPECKLE_CLEANUP"

    # 4x4 image cleanly skips 6x6 despeckle / 12x12 guided refine without crashing
    tiny_res = generate_separation_plates_from_file(
        tiny_p,
        entries=two_entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        min_speckle_px=4,
    )
    assert tiny_res.canvas_width == 4 and tiny_res.canvas_height == 4
    assert tiny_res.mask_representation == "grayscale"

    # Single-colour grayscale request executes safely without division/indexing issues
    single_p = tmp_path / "single_16x16.png"
    Image.fromarray(np.full((16, 16, 3), [24, 54, 111], dtype=np.uint8)).save(
        single_p, format="PNG"
    )
    single_res = generate_separation_plates_from_file(
        single_p,
        entries=two_entries[:1],
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        min_speckle_px=2,
    )
    assert len(single_res.plates) == 1
    assert single_res.plates[0].pixel_count == 256

    # All-out-of-tolerance strict matching cleanly outputs empty/zero-coverage plates
    neon_p = tmp_path / "all_oot.png"
    Image.fromarray(np.full((12, 12, 3), [0, 255, 0], dtype=np.uint8)).save(
        neon_p, format="PNG"
    )
    oot_res = generate_separation_plates_from_file(
        neon_p,
        entries=two_entries,
        matching_rule="nearest_cielab",
        mask_representation="grayscale",
        tolerance_delta_e=2.0,
        min_speckle_px=2,
    )
    assert sum(p.pixel_count for p in oot_res.plates) == 0
    assert oot_res.validation is not None
    assert oot_res.validation.opaque_source_pixels == 144
    assert oot_res.validation.covered_opaque_pixels == 0
    assert oot_res.validation.missing_opaque_pixels == 0
