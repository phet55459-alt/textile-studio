"""Reproducible CLI benchmark harness comparing Baseline vs Experimental/Production separation."""

from __future__ import annotations

import argparse
import json
import time
import tracemalloc
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from engines.benchmarks.fixtures import BenchmarkCaseSpec, generate_benchmark_suite
from engines.benchmarks.metrics import evaluate_reconstruction
from engines.palette.analyzer import (
    PaletteEngineError,
    analyze_image_file,
    load_normalized_srgb_from_file,
)
from engines.palette.quantizer import StructuralRegionProvider
from engines.separation.engine import (
    MaskRepresentationMode,
    SeparationPaletteEntry,
    generate_separation_plates_from_file,
)
from engines.separation.psd_exporter import (
    PsdLayerSpec,
    build_layered_rgb_psd,
    build_multichannel_spot_psd,
    build_openraster_ora,
    decode_layered_psd_pixels,
    decode_multichannel_psd_channels,
)


def _decode_rgba_png(png_bytes: bytes) -> np.ndarray:
    import io

    with Image.open(io.BytesIO(png_bytes)) as im:
        return np.asarray(im.convert("RGBA"), dtype=np.uint8)


def _decode_mask_u8(png_bytes: bytes) -> np.ndarray:
    import io

    with Image.open(io.BytesIO(png_bytes)) as im:
        return np.asarray(im.convert("L"), dtype=np.uint8)


def run_benchmark_case(
    spec: BenchmarkCaseSpec,
    out_dir: Path,
    *,
    tag: str,
    mask_representation: MaskRepresentationMode,
    min_speckle_px: int = 2,
    perceptual_exact: bool = False,
    export_psd_ora: bool = False,
) -> dict[str, Any]:
    """Run upgraded production palette + separation (+ optional PSD/ORA round-trip) benchmark."""
    case_out = out_dir / tag / spec.case_id
    case_out.mkdir(parents=True, exist_ok=True)
    plates_dir = case_out / "plates"
    plates_dir.mkdir(parents=True, exist_ok=True)

    _w, _h, rgb_src, alpha_src = load_normalized_srgb_from_file(spec.image_path)
    visible_mask = (
        (alpha_src >= 128) if alpha_src is not None else np.ones(rgb_src.shape[:2], dtype=np.bool_)
    )

    strict_exact_error: str | None = None
    try:
        analyze_image_file(spec.image_path, mode="exact", perceptual_grouping=False)
    except PaletteEngineError as exc:
        strict_exact_error = f"{exc.code}: {exc.message}"

    tracemalloc.start()
    t0 = time.perf_counter()
    if perceptual_exact:
        mode = "exact"
        pal_res = analyze_image_file(
            spec.image_path,
            mode="exact",
            perceptual_grouping=True,
            exact_grouping_max_plates=28,
            strategy="auto",
        )
    else:
        mode = "exact" if spec.expected_min_unique_colours <= 256 else "quantized"
        pal_res = analyze_image_file(
            spec.image_path,
            mode=mode,  # type: ignore[arg-type]
            target_colour_count=None if mode == "exact" else spec.recommended_plate_count,
            strategy="auto",
        )

    sep_entries = [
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
    sep_res = generate_separation_plates_from_file(
        spec.image_path,
        entries=sep_entries,
        matching_rule="nearest_cielab",
        mask_representation=mask_representation,
        min_speckle_px=min_speckle_px,
        region_provider=StructuralRegionProvider(),
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    rec_rgba = _decode_rgba_png(sep_res.composite_png_bytes)
    masks_u8 = [_decode_mask_u8(p.mask_png_bytes) for p in sep_res.plates]

    core_thresh = 16 if mask_representation == "grayscale" else 1
    plate_tiny_counts: list[int] = []
    for m_u8 in masks_u8:
        fg = (m_u8 >= core_thresh).astype(np.uint8)
        n_cc, _lbls, stats, _c = cv2.connectedComponentsWithStats(fg, connectivity=8)
        tiny = int(np.count_nonzero(stats[1:, cv2.CC_STAT_AREA] <= 2)) if n_cc > 1 else 0
        plate_tiny_counts.append(tiny)
    total_tiny_speckles = int(sum(plate_tiny_counts))
    max_plate_speckles = int(max(plate_tiny_counts)) if plate_tiny_counts else 0
    speckle_warning_plates = int(sum(1 for c in plate_tiny_counts if c >= 25))

    metrics, diff_png = evaluate_reconstruction(
        source_rgb=rgb_src,
        visible_mask=visible_mask,
        reconstructed_rgba=rec_rgba,
        plate_masks_u8=masks_u8,
    )

    (case_out / "composite.png").write_bytes(sep_res.composite_png_bytes)
    (case_out / "diff_heatmap.png").write_bytes(diff_png)
    for pl in sep_res.plates:
        (plates_dir / f"{pl.sort_order + 1:02d}_{pl.colour_hex[1:]}.png").write_bytes(
            pl.mask_png_bytes
        )
    palette_payload = [
        {
            "sort_order": e.sort_order,
            "name": e.display_name,
            "hex": e.hex_value,
            "rgb": [e.rgb_r, e.rgb_g, e.rgb_b],
            "pixel_count": e.pixel_count,
            "coverage_percent": e.coverage_percent,
        }
        for e in pal_res.entries
    ]
    (case_out / "palette.json").write_text(json.dumps(palette_payload, indent=2), encoding="utf-8")

    psd_size_kb = 0.0
    mc_psd_size_kb = 0.0
    mc_spot_channels = 0
    mc_color_mode = 0
    ora_size_kb = 0.0
    psd_roundtrip_mae = 0.0
    if export_psd_ora:
        layer_specs = [
            PsdLayerSpec(
                name=pl.name,
                rgb_r=pl.rgb_r,
                rgb_g=pl.rgb_g,
                rgb_b=pl.rgb_b,
                is_visible=True,
                sort_order=pl.sort_order,
                mask_png_bytes=pl.mask_png_bytes,
                colour_hex=pl.colour_hex,
            )
            for pl in sep_res.plates
        ]
        psd_bytes = build_layered_rgb_psd(
            canvas_width=sep_res.canvas_width,
            canvas_height=sep_res.canvas_height,
            plates=layer_specs,
        )
        (case_out / "layered.psd").write_bytes(psd_bytes)
        psd_size_kb = round(len(psd_bytes) / 1024.0, 2)
        _summary, _layers_rgba, psd_comp = decode_layered_psd_pixels(psd_bytes)
        psd_diff = np.abs(
            psd_comp[visible_mask, :3].astype(np.float32)
            - rec_rgba[visible_mask, :3].astype(np.float32)
        )
        psd_roundtrip_mae = round(float(np.mean(psd_diff)), 4)
        mc_bytes = build_multichannel_spot_psd(
            canvas_width=sep_res.canvas_width,
            canvas_height=sep_res.canvas_height,
            plates=layer_specs,
            dpi_x=300.0,
            dpi_y=300.0,
        )
        (case_out / "multichannel_spot.psd").write_bytes(mc_bytes)
        mc_psd_size_kb = round(len(mc_bytes) / 1024.0, 2)
        mc_summary, mc_channels = decode_multichannel_psd_channels(mc_bytes)
        mc_spot_channels = len(mc_channels)
        mc_color_mode = int(mc_summary.color_mode)
        ora_bytes = build_openraster_ora(
            canvas_width=sep_res.canvas_width,
            canvas_height=sep_res.canvas_height,
            plates=layer_specs,
        )
        (case_out / "layered.ora").write_bytes(ora_bytes)
        ora_size_kb = round(len(ora_bytes) / 1024.0, 2)

    return {
        "case_id": spec.case_id,
        "title": spec.title,
        "unique_source_colours": spec.expected_min_unique_colours,
        "strict_exact_blocked": strict_exact_error is not None,
        "mode_used": mode,
        "resolved_strategy": pal_res.resolved_strategy,
        "palette_count": len(pal_res.entries),
        "plate_count": len(sep_res.plates),
        "mask_representation": sep_res.mask_representation,
        "min_speckle_px": sep_res.min_speckle_px,
        "total_tiny_speckles": total_tiny_speckles,
        "max_plate_speckles": max_plate_speckles,
        "speckle_warning_plates": speckle_warning_plates,
        "elapsed_ms": elapsed_ms,
        "peak_memory_mb": round(peak_bytes / (1024.0 * 1024.0), 2),
        "psd_size_kb": psd_size_kb,
        "mc_psd_size_kb": mc_psd_size_kb,
        "mc_color_mode": mc_color_mode,
        "mc_spot_channels": mc_spot_channels,
        "ora_size_kb": ora_size_kb,
        "psd_roundtrip_mae": psd_roundtrip_mae,
        "metrics": metrics.to_dict(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Textile Studio colour separation benchmark")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("benchmark_output"),
        help="Output directory for generated fixtures, diff maps, PSDs, and JSON report.",
    )
    parser.add_argument(
        "--baseline-json",
        type=Path,
        default=None,
        help="Optional pre-upgrade baseline report.json to include side-by-side in output.",
    )
    args = parser.parse_args()
    fixtures_dir = args.out_dir / "fixtures"
    specs = generate_benchmark_suite(fixtures_dir)

    baseline_by_id: dict[str, dict[str, Any]] = {}
    if args.baseline_json is not None and args.baseline_json.exists():
        raw_b = json.loads(args.baseline_json.read_text(encoding="utf-8"))
        for row in raw_b.get("baseline", []):
            baseline_by_id[str(row["case_id"])] = row

    prod_binary = [
        run_benchmark_case(
            spec,
            args.out_dir,
            tag="prod_binary",
            mask_representation="binary",
            min_speckle_px=0,
        )
        for spec in specs
    ]
    prod_soft = [
        run_benchmark_case(
            spec,
            args.out_dir,
            tag="prod_soft_alpha",
            mask_representation="grayscale",
            min_speckle_px=2,
            export_psd_ora=True,
        )
        for spec in specs
    ]
    near_exact = [
        run_benchmark_case(
            spec,
            args.out_dir,
            tag="perceptual_exact",
            mask_representation="grayscale",
            min_speckle_px=2,
            perceptual_exact=True,
        )
        for spec in specs
        if spec.expected_min_unique_colours > 256
    ]

    report = {
        "baseline": list(baseline_by_id.values()),
        "prod_binary": prod_binary,
        "prod_soft_alpha": prod_soft,
        "perceptual_exact": near_exact,
    }
    (args.out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    near_by_id = {r["case_id"]: r for r in near_exact}
    print(
        f"{'Case':<24} | {'Variant':<16} | {'K':>3} | {'MAE':>6} | {'PSNR':>6} | "
        f"{'SSIM':>6} | {'MeanDE':>6} | {'SpkTot':>6} | {'SpkMax':>6} | "
        f"{'SpotCh':>6} | {'PSD(KB)':>8} | {'ms':>7}"
    )
    print("-" * 136)
    for row_b, row_s in zip(prod_binary, prod_soft, strict=True):
        cid = row_s["case_id"]
        if cid in baseline_by_id:
            rb = baseline_by_id[cid]
            mb = rb["metrics"]
            print(
                f"{cid:<24} | {'pre_baseline':<16} | {rb['plate_count']:>3} | "
                f"{mb['mae_rgb']:>6.2f} | {mb['psnr_db']:>6.2f} | {mb['ssim']:>6.4f} | "
                f"{mb['mean_delta_e00']:>6.2f} | {'-':>6} | {'-':>6} | {'-':>6} | "
                f"{'-':>8} | {rb['elapsed_ms']:>7.1f}"
            )
        m1 = row_b["metrics"]
        cid_col = cid if cid not in baseline_by_id else ""
        print(
            f"{cid_col:<24} | {'prod_binary':<16} | {row_b['plate_count']:>3} | "
            f"{m1['mae_rgb']:>6.2f} | {m1['psnr_db']:>6.2f} | {m1['ssim']:>6.4f} | "
            f"{m1['mean_delta_e00']:>6.2f} | {row_b['total_tiny_speckles']:>6} | "
            f"{row_b['max_plate_speckles']:>6} | {'-':>6} | {'-':>8} | "
            f"{row_b['elapsed_ms']:>7.1f}"
        )
        m2 = row_s["metrics"]
        print(
            f"{'':<24} | {'prod_soft_alpha':<16} | {row_s['plate_count']:>3} | "
            f"{m2['mae_rgb']:>6.2f} | {m2['psnr_db']:>6.2f} | {m2['ssim']:>6.4f} | "
            f"{m2['mean_delta_e00']:>6.2f} | {row_s['total_tiny_speckles']:>6} | "
            f"{row_s['max_plate_speckles']:>6} | {row_s['mc_spot_channels']:>6} | "
            f"{row_s['psd_size_kb']:>8.1f} | {row_s['elapsed_ms']:>7.1f}"
        )
        if cid in near_by_id:
            rn = near_by_id[cid]
            mn = rn["metrics"]
            print(
                f"{'':<24} | {'perceptual_exact':<16} | {rn['plate_count']:>3} | "
                f"{mn['mae_rgb']:>6.2f} | {mn['psnr_db']:>6.2f} | {mn['ssim']:>6.4f} | "
                f"{mn['mean_delta_e00']:>6.2f} | {rn['total_tiny_speckles']:>6} | "
                f"{rn['max_plate_speckles']:>6} | {'-':>6} | {'-':>8} | "
                f"{rn['elapsed_ms']:>7.1f}"
            )


if __name__ == "__main__":
    main()
