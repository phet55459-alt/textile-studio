"""Representative benchmark & peak-memory profiler for Textile Studio pipelines.

Measures wall-clock latency and Python + NumPy `tracemalloc` peak heap usage
across representative artwork dimensions (512x512, 2048x2048, 4096x4096) plus
high-dimension preview generation / intake bounds checks.

Usage (from workspace root):
    .venv\\Scripts\\python.exe apps/api/scripts/benchmark_pipeline.py
"""

from __future__ import annotations

import gc
import hashlib
import json
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"
for p in (str(ROOT_DIR), str(API_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.core.config import Settings  # noqa: E402
from app.services.workspace.artwork_inspector import (  # noqa: E402
    generate_thumbnail_png_bytes,
    inspect_artwork_file,
)

from engines.palette.analyzer import analyze_image_file  # noqa: E402
from engines.separation.engine import (  # noqa: E402
    SeparationPaletteEntry,
    generate_separation_plates_from_file,
)
from engines.separation.exporter import (  # noqa: E402
    ExportPlateInput,
    RevisionExportRequestData,
    build_validated_revision_export,
)

_BENCHMARK_COLOURS: tuple[tuple[int, int, int], ...] = (
    (21, 52, 98),
    (201, 62, 48),
    (235, 184, 52),
    (36, 128, 92),
    (242, 238, 226),
    (82, 48, 118),
    (224, 122, 64),
    (18, 24, 34),
)


def _create_synthetic_textile_png(path: Path, width: int, height: int) -> int:
    """Create a multi-colour tileable geometric textile repeat PNG."""
    yy, xx = np.mgrid[0:height, 0:width]
    block = max(16, min(width, height) // 16)
    pattern_idx = ((xx // block) + (yy // block) * 3) % len(_BENCHMARK_COLOURS)
    # Add diagonal stripe motif inside alternate cells for realistic screen edges
    stripe = (((xx + yy) // max(4, block // 4)) % 4 == 0) & (pattern_idx % 2 == 0)
    idx = np.where(stripe, (pattern_idx + 1) % len(_BENCHMARK_COLOURS), pattern_idx)

    lut = np.array(_BENCHMARK_COLOURS, dtype=np.uint8)
    rgb = lut[idx]
    img = Image.fromarray(rgb)
    img.save(path, format="PNG", dpi=(300, 300), compress_level=3)
    del yy, xx, pattern_idx, stripe, idx, rgb
    return path.stat().st_size


def _measure_step(fn: Any) -> tuple[Any, float, float]:
    """Run callable under fresh GC + tracemalloc window, returning (result, ms, peak_mb)."""
    gc.collect()
    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        res = fn()
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        tracemalloc.stop()
    return res, round(elapsed_ms, 2), round(peak_bytes / (1024 * 1024), 2)


def run_benchmark() -> dict[str, Any]:
    """Execute synthetic intake, analysis, separation, and export benchmarks."""
    settings = Settings(app_env="test")
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="ts_bench_") as tmp_str:
        tmp_dir = Path(tmp_str)

        for width, height in ((512, 512), (2048, 2048), (4096, 4096)):
            src_path = tmp_dir / f"textile_{width}x{height}.png"
            file_bytes = _create_synthetic_textile_png(src_path, width, height)

            inspected, inspect_ms, inspect_mb = _measure_step(
                lambda p=src_path: inspect_artwork_file(
                    p, raw_filename=p.name, settings=settings
                )
            )
            thumb_bytes, thumb_ms, thumb_mb = _measure_step(
                lambda p=src_path: generate_thumbnail_png_bytes(p, settings=settings)
            )
            analysis_res, analyze_ms, analyze_mb = _measure_step(
                lambda p=src_path: analyze_image_file(
                    p,
                    mode="quantized",
                    target_colour_count=8,
                    strategy="spot_graphic",
                    max_image_pixels=settings.max_image_pixels,
                )
            )

            sep_entries = [
                SeparationPaletteEntry(
                    palette_entry_id=f"entry-{idx}",
                    entry_key=entry.entry_key,
                    name=entry.display_name,
                    hex_value=entry.hex_value,
                    rgb_r=entry.rgb_r,
                    rgb_g=entry.rgb_g,
                    rgb_b=entry.rgb_b,
                    sort_order=idx,
                    is_selected=True,
                )
                for idx, entry in enumerate(analysis_res.entries)
            ]

            sep_res, sep_ms, sep_mb = _measure_step(
                lambda p=src_path, ents=sep_entries: generate_separation_plates_from_file(
                    p,
                    entries=ents,
                    matching_rule="nearest_cielab",
                    max_image_pixels=settings.max_image_pixels,
                    max_image_dimension_px=settings.max_image_dimension_px,
                )
            )

            export_plates = [
                ExportPlateInput(
                    plate_id=f"plate-{idx}",
                    name=p.name,
                    colour_hex=p.colour_hex,
                    rgb_r=p.rgb_r,
                    rgb_g=p.rgb_g,
                    rgb_b=p.rgb_b,
                    canvas_width=p.canvas_width,
                    canvas_height=p.canvas_height,
                    origin_x=p.origin_x,
                    origin_y=p.origin_y,
                    is_visible=True,
                    sort_order=idx,
                    mask_png_bytes=p.mask_png_bytes,
                )
                for idx, p in enumerate(sep_res.plates)
            ]
            export_req = RevisionExportRequestData(
                job_id="bench-job",
                project_name="Benchmark Textile",
                job_name=f"Repeat {width}x{height}",
                revision_id="bench-rev-1",
                revision_number=1,
                source_checksum_sha256=hashlib.sha256(src_path.read_bytes()).hexdigest(),
                preflight_report_id="bench-pf-1",
                canvas_width=width,
                canvas_height=height,
                origin_x=0,
                origin_y=0,
                dpi_x=inspected.embedded_dpi_x,
                dpi_y=inspected.embedded_dpi_y,
                algorithm_name=sep_res.algorithm_name,
                algorithm_version=sep_res.algorithm_version,
                processing_settings={"matching_rule": "nearest_cielab"},
                plates=export_plates,
                export_format="zip_bundle",
            )
            export_res, export_ms, export_mb = _measure_step(
                lambda r=export_req: build_validated_revision_export(r)
            )

            results.append(
                {
                    "dimensions": f"{width}x{height}",
                    "pixels": width * height,
                    "source_png_kb": round(file_bytes / 1024, 1),
                    "thumbnail_kb": round(len(thumb_bytes) / 1024, 1),
                    "plates_generated": len(sep_res.plates),
                    "export_zip_kb": round(len(export_res.primary_bytes) / 1024, 1),
                    "inspect_ms": inspect_ms,
                    "inspect_peak_mb": inspect_mb,
                    "thumb_ms": thumb_ms,
                    "thumb_peak_mb": thumb_mb,
                    "analyze_ms": analyze_ms,
                    "analyze_peak_mb": analyze_mb,
                    "separate_ms": sep_ms,
                    "separate_peak_mb": sep_mb,
                    "export_zip_ms": export_ms,
                    "export_zip_peak_mb": export_mb,
                }
            )

        # High-dimension intake + thumbnail cap verification (8000x8000 = 64 MP)
        hi_path = tmp_dir / "highres_8000x8000.png"
        # Minimal memory construction: replicate 256x256 tile via Pillow/numpy uint8 only
        tile = np.zeros((8000, 8000, 3), dtype=np.uint8)
        tile[:4000, :, 0] = 24
        tile[:4000, :, 1] = 64
        tile[:4000, :, 2] = 140
        tile[4000:, :, 0] = 210
        tile[4000:, :, 1] = 88
        tile[4000:, :, 2] = 48
        Image.fromarray(tile).save(hi_path, format="PNG", compress_level=1)
        del tile

        hi_inspected, hi_inspect_ms, hi_inspect_mb = _measure_step(
            lambda p=hi_path: inspect_artwork_file(p, raw_filename=p.name, settings=settings)
        )
        hi_thumb, hi_thumb_ms, hi_thumb_mb = _measure_step(
            lambda p=hi_path: generate_thumbnail_png_bytes(p, settings=settings)
        )
        high_dim_check = {
            "dimensions": f"{hi_inspected.width}x{hi_inspected.height}",
            "pixels": hi_inspected.width * hi_inspected.height,
            "inspect_ms": hi_inspect_ms,
            "inspect_peak_mb": hi_inspect_mb,
            "thumb_ms": hi_thumb_ms,
            "thumb_peak_mb": hi_thumb_mb,
            "thumb_kb": round(len(hi_thumb) / 1024, 1),
        }

    return {"benchmarks": results, "high_dim_intake": high_dim_check}


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
