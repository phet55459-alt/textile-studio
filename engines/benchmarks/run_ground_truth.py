"""
Ground-truth separation benchmark CLI (screen correctness, not composite similarity).

Runs the production path -- palette analysis (quantized, known ink count) followed by
binary rotary-screen separation -- on synthetic textile designs whose true ink per pixel is
known, and prints palette error, screen accuracy, per-screen IoU, stray islands, pinholes
and hairline continuity per case.

    python -m engines.benchmarks.run_ground_truth
    python -m engines.benchmarks.run_ground_truth --oracle            # separation only
    python -m engines.benchmarks.run_ground_truth --cases paisley_jpeg many_inks_scan
    python -m engines.benchmarks.run_ground_truth --json results.json
"""

from __future__ import annotations

import argparse
import io
import json
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
from PIL import Image

from engines.benchmarks.ground_truth import (
    CASES,
    GroundTruthFixture,
    SeparationScore,
    build_fixture,
    build_upscale_fixture,
    labels_from_masks,
    score_separation,
)
from engines.palette.analyzer import analyze_image_bytes
from engines.separation.engine import SeparationPaletteEntry, generate_separation_plates_from_file


def run_case(
    fx: GroundTruthFixture,
    *,
    oracle: bool = False,
    min_feature_px: int | None = None,
    work_dir: Path,
    processing_scale: int = 1,
) -> SeparationScore:
    """Score one fixture through the production analysis + separation path."""
    t0 = time.perf_counter()
    inks: list[tuple[int, int, int]]
    if oracle:
        inks = [(int(c[0]), int(c[1]), int(c[2])) for c in fx.inks]
    else:
        pal = analyze_image_bytes(
            fx.image_bytes, mode="quantized", target_colour_count=len(fx.inks)
        )
        inks = [(e.rgb_r, e.rgb_g, e.rgb_b) for e in pal.entries]
    entries = [
        SeparationPaletteEntry(
            palette_entry_id=f"ink-{i}",
            entry_key=f"ink-{i}",
            name=f"Ink {i + 1}",
            hex_value="#{:02X}{:02X}{:02X}".format(*c),
            rgb_r=c[0],
            rgb_g=c[1],
            rgb_b=c[2],
            sort_order=i,
            is_selected=True,
        )
        for i, c in enumerate(inks)
    ]
    path = work_dir / f"{fx.case_id}{fx.file_ext}"
    path.write_bytes(fx.image_bytes)
    res = generate_separation_plates_from_file(
        path,
        entries=entries,
        matching_rule="nearest_cielab",
        mask_representation="binary",
        min_speckle_px=min_feature_px,
        processing_scale=processing_scale,
    )
    if res.canvas_width != fx.labels.shape[1] or res.canvas_height != fx.labels.shape[0]:
        raise RuntimeError(
            f"{fx.case_id}: screens are {res.canvas_width}x{res.canvas_height}, "
            f"truth is {fx.labels.shape[1]}x{fx.labels.shape[0]}"
        )
    masks = [np.asarray(Image.open(io.BytesIO(p.mask_png_bytes)).convert("L")) for p in res.plates]
    return score_separation(fx, inks, labels_from_masks(masks), seconds=time.perf_counter() - t0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ground-truth rotary separation benchmark")
    parser.add_argument("--cases", nargs="*", default=None, help="case ids (default: all)")
    parser.add_argument("--oracle", action="store_true", help="use the true inks (no palette)")
    parser.add_argument("--width", type=int, default=900)
    parser.add_argument("--height", type=int, default=700)
    parser.add_argument("--min-feature-px", type=int, default=None)
    parser.add_argument("--json", type=Path, default=None, help="write scores as JSON")
    parser.add_argument(
        "--upscale",
        type=int,
        default=1,
        help="upload at 1/N of print resolution and score N x working screens (2-4)",
    )
    args = parser.parse_args()

    specs = [c for c in CASES if not args.cases or c.case_id in args.cases]
    scores: list[SeparationScore] = []
    print(SeparationScore.header())
    with tempfile.TemporaryDirectory() as tmp:
        for spec in specs:
            if args.upscale > 1:
                fx = build_upscale_fixture(
                    spec, scale=args.upscale, width=args.width, height=args.height
                )
            else:
                fx = build_fixture(spec, width=args.width, height=args.height)
            sc = run_case(
                fx,
                oracle=args.oracle,
                min_feature_px=args.min_feature_px,
                work_dir=Path(tmp),
                processing_scale=args.upscale,
            )
            scores.append(sc)
            print(sc.row(), flush=True)
    if scores:
        print(
            f"MEAN  pixel acc {np.mean([s.pixel_accuracy for s in scores]) * 100:.2f}%  "
            f"mIoU {np.mean([s.mean_iou for s in scores]):.3f}  "
            f"min IoU {np.mean([s.min_iou for s in scores]):.3f}  "
            f"islands {sum(s.false_islands for s in scores)}  "
            f"pinholes {sum(s.pinholes for s in scores)}  "
            f"hairline {np.mean([s.hairline_recall for s in scores]) * 100:.1f}%"
        )
    if args.json is not None:
        args.json.write_text(json.dumps([asdict(s) for s in scores], indent=2))


if __name__ == "__main__":
    main()
