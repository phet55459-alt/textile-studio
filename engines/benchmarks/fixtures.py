"""Deterministic 10-category complex textile artwork fixtures for separation benchmarking."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw


@dataclass(frozen=True)
class BenchmarkCaseSpec:
    """Metadata and expected challenge profile for one benchmark artwork fixture."""

    case_id: str
    category: str
    title: str
    image_path: Path
    recommended_plate_count: int
    description: str
    expected_min_unique_colours: int


def _draw_bezier_vein(
    draw: ImageDraw.ImageDraw,
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    color: tuple[int, int, int, int],
    width: int,
    steps: int = 24,
) -> None:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        pts.append((x, y))
    draw.line(pts, fill=color, width=width, joint="curve")


def _render_floral_petal(
    base_rgba: NDArray[np.uint8],
    *,
    cx: float,
    cy: float,
    angle_rad: float,
    length: float,
    width: float,
    inner_rgb: tuple[int, int, int],
    outer_rgb: tuple[int, int, int],
    vein_rgb: tuple[int, int, int],
    edge_rgb: tuple[int, int, int] | None = None,
) -> None:
    """Composite one shaded botanical petal with delicate branching veins into RGBA array."""
    h, w = base_rgba.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    dx = xx - cx
    dy = yy - cy
    cos_a = math.cos(-angle_rad)
    sin_a = math.sin(-angle_rad)
    u = dx * cos_a - dy * sin_a  # along petal length [0..length]
    v = dx * sin_a + dy * cos_a  # across petal width

    t = u / max(1.0, length)
    # Teardrop / rose-petal envelope
    half_w = width * 0.5 * np.sin(np.clip(t, 0.0, 1.0) * math.pi) ** 0.72
    valid = (t >= 0.0) & (t <= 1.0)
    dist = np.abs(v) - half_w
    aa_alpha = np.where(valid, np.clip(0.5 - dist * 0.8, 0.0, 1.0), 0.0)
    if not np.any(aa_alpha > 0.01):
        return

    grad_t = np.clip(0.65 * t + 0.35 * (np.abs(v) / np.maximum(half_w, 1.0)), 0.0, 1.0)
    petal_rgb = np.empty((h, w, 3), dtype=np.float32)
    for c in range(3):
        petal_rgb[:, :, c] = inner_rgb[c] * (1.0 - grad_t) + outer_rgb[c] * grad_t

    # Delicate 1.2px branching veins inside petal
    norm_v = v / np.maximum(half_w, 1.0)
    center_vein = np.exp(-((v / 0.85) ** 2)) * np.clip(1.0 - np.abs(t - 0.45) * 1.4, 0.0, 1.0)
    side_veins = np.zeros((h, w), dtype=np.float32)
    for branch_t in (0.28, 0.48, 0.68):
        curve = np.abs(v) * 0.38 - (t - branch_t) * length * 0.48
        mask_b = (np.abs(norm_v) > 0.06) & (np.abs(norm_v) < 0.86) & (t > branch_t - 0.04)
        side_veins = np.maximum(
            side_veins,
            np.where(mask_b, np.exp(-((curve / 0.75) ** 2)), 0.0),
        )
    vein_strength = np.clip(np.maximum(center_vein, side_veins * 0.85), 0.0, 1.0)

    for c in range(3):
        petal_rgb[:, :, c] = (
            petal_rgb[:, :, c] * (1.0 - vein_strength * 0.85) + vein_rgb[c] * vein_strength * 0.85
        )

    if edge_rgb is not None:
        rim = np.exp(-((dist + 0.5) / 0.9) ** 2) * valid
        for c in range(3):
            petal_rgb[:, :, c] = (
                petal_rgb[:, :, c] * (1.0 - rim * 0.75) + edge_rgb[c] * (rim * 0.75)
            )

    a = aa_alpha[:, :, None]
    base_f = base_rgba[:, :, :3].astype(np.float32)
    out_rgb = petal_rgb * a + base_f * (1.0 - a)
    base_rgba[:, :, :3] = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
    base_rgba[:, :, 3] = np.clip(
        np.maximum(base_rgba[:, :, 3], np.rint(aa_alpha * 255.0).astype(np.uint8)), 0, 255
    )


def _save_rgba(path: Path, arr: NDArray[np.uint8]) -> None:
    Image.fromarray(arr).save(path, format="PNG")


def _count_unique_rgb(arr: NDArray[np.uint8]) -> int:
    vis = arr[arr[:, :, 3] >= 128][:, :3] if arr.shape[2] == 4 else arr.reshape(-1, 3)
    if vis.size == 0:
        return 0
    packed = (
        (vis[:, 0].astype(np.uint32) << 16)
        | (vis[:, 1].astype(np.uint32) << 8)
        | vis[:, 2].astype(np.uint32)
    )
    return int(np.unique(packed).size)


def generate_benchmark_suite(output_dir: Path) -> list[BenchmarkCaseSpec]:
    """Generate deterministic, reproducible artwork fixtures covering all 10 categories."""
    output_dir.mkdir(parents=True, exist_ok=True)
    specs: list[BenchmarkCaseSpec] = []

    # 1. Solid flat spot graphic
    c1 = np.full((320, 400, 4), [245, 243, 236, 255], dtype=np.uint8)
    cv2.rectangle(c1, (30, 30), (190, 290), (24, 54, 111, 255), -1)
    cv2.circle(c1, (285, 160), 82, (184, 56, 48, 255), -1)
    cv2.circle(c1, (285, 160), 34, (218, 174, 72, 255), -1)
    p1 = output_dir / "01_solid_spot.png"
    _save_rgba(p1, c1)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat01_solid_spot",
            category="1. Simple solid-colour artwork",
            title="Geometric Spot Graphic (4 exact inks)",
            image_path=p1,
            recommended_plate_count=4,
            description="Clean 4-ink flat colour geometric reference.",
            expected_min_unique_colours=4,
        )
    )

    # 2. Complex floral print (AA multi-petal blossoms, foliage, stem, stipple dots)
    img2 = Image.new("RGBA", (640, 640), (244, 238, 224, 255))
    arr2 = np.asarray(img2, dtype=np.uint8).copy()
    # Add wavy textile background vines in sage green
    pil2 = Image.fromarray(arr2)
    d2 = ImageDraw.Draw(pil2)
    for k in range(4):
        ox = 110 + k * 140
        _draw_bezier_vein(d2, (ox, 610), (ox - 45, 390), (ox + 30, 120), (42, 92, 62, 255), width=5)
        for ly in (220, 340, 470):
            side = -1 if (ly // 100) % 2 == 0 else 1
            d2.polygon(
                [
                    (ox, ly),
                    (ox + side * 48, ly - 24),
                    (ox + side * 74, ly - 4),
                    (ox + side * 38, ly + 18),
                ],
                fill=(66, 128, 84, 255),
                outline=(26, 62, 42, 255),
            )
            d2.line([(ox, ly), (ox + side * 56, ly - 6)], fill=(154, 198, 124, 255), width=2)
    arr2 = np.asarray(pil2, dtype=np.uint8).copy()
    for bx, by, r_outer, pcol_in, pcol_out in [
        (185, 190, 92, (242, 168, 178), (188, 36, 66)),
        (455, 210, 88, (250, 218, 128), (218, 118, 28)),
        (320, 410, 108, (186, 162, 236), (92, 54, 152)),
    ]:
        for i in range(8):
            _render_floral_petal(
                arr2,
                cx=bx,
                cy=by,
                angle_rad=(i * math.pi * 2.0) / 8.0,
                length=r_outer,
                width=r_outer * 0.54,
                inner_rgb=pcol_in,
                outer_rgb=pcol_out,
                vein_rgb=(44, 22, 34),
            )
        cv2.circle(arr2, (bx, by), 22, (238, 196, 62, 255), -1, lineType=cv2.LINE_AA)
        cv2.circle(arr2, (bx, by), 22, (58, 34, 24, 255), 2, lineType=cv2.LINE_AA)
    p2 = output_dir / "02_complex_floral.png"
    _save_rgba(p2, arr2)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat02_complex_floral",
            category="2. Complex floral artwork",
            title="Botanical Floral Print (AA petals, stems, foliage)",
            image_path=p2,
            recommended_plate_count=12,
            description="Multi-motif anti-aliased botanical floral print.",
            expected_min_unique_colours=_count_unique_rgb(arr2),
        )
    )

    # 3. Detailed rose with fine 1-2px petal veins & concentric cupped petals
    arr3 = np.full((640, 640, 4), [248, 242, 238, 255], dtype=np.uint8)
    for ring_idx, (n_petals, rad, p_in, p_out, v_col) in enumerate(
        [
            (9, 235, (232, 112, 126), (146, 22, 46), (78, 10, 24)),
            (7, 165, (245, 146, 156), (178, 32, 58), (94, 16, 30)),
            (6, 105, (252, 188, 192), (206, 54, 82), (112, 22, 38)),
            (5, 58, (255, 226, 226), (226, 86, 108), (130, 32, 48)),
        ]
    ):
        for i in range(n_petals):
            ang = (i * math.pi * 2.0) / n_petals + ring_idx * 0.37
            _render_floral_petal(
                arr3,
                cx=320.0 + math.cos(ang) * 14.0,
                cy=320.0 + math.sin(ang) * 14.0,
                angle_rad=ang,
                length=rad,
                width=rad * 0.78,
                inner_rgb=p_in,
                outer_rgb=p_out,
                vein_rgb=v_col,
                edge_rgb=(255, 242, 240),
            )
    p3 = output_dir / "03_rose_veins.png"
    _save_rgba(p3, arr3)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat03_rose_veins",
            category="3. Rose with detailed petal veins",
            title="Layered Rose with Delicate Petal Veins",
            image_path=p3,
            recommended_plate_count=10,
            description="Fine 1-2px branching dark petal veins inside shaded rose petals.",
            expected_min_unique_colours=_count_unique_rgb(arr3),
        )
    )

    # 4. Overlapping flowers & layered translucent foliage
    arr4 = np.full((600, 600, 4), [24, 38, 56, 255], dtype=np.uint8)
    for idx, (fx, fy, pin, pout, vc) in enumerate(
        [
            (220, 240, (248, 220, 140), (214, 144, 38), (98, 52, 14)),
            (375, 260, (190, 228, 252), (56, 134, 212), (22, 54, 108)),
            (295, 380, (252, 186, 210), (206, 56, 118), (92, 18, 48)),
        ]
    ):
        for p in range(7):
            _render_floral_petal(
                arr4,
                cx=fx,
                cy=fy,
                angle_rad=(p * 2 * math.pi / 7.0) + idx * 0.4,
                length=145,
                width=82,
                inner_rgb=pin,
                outer_rgb=pout,
                vein_rgb=vc,
            )
        cv2.circle(arr4, (fx, fy), 20, (250, 242, 198, 255), -1, lineType=cv2.LINE_AA)
    p4 = output_dir / "04_overlapping_flowers.png"
    _save_rgba(p4, arr4)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat04_overlapping_flowers",
            category="4. Overlapping flowers",
            title="Overlapping Multi-Hue Blossoms on Navy Ground",
            image_path=p4,
            recommended_plate_count=12,
            description="Overlapping gold/blue/magenta flowers with dark ground contrast.",
            expected_min_unique_colours=_count_unique_rgb(arr4),
        )
    )

    # 5. Multicolour decorative paisley ornament
    pil5 = Image.new("RGBA", (600, 600), (242, 232, 212, 255))
    d5 = ImageDraw.Draw(pil5)
    # Teardrop paisley outer contour & dense ornamental details
    pts_outer = [
        (300, 90),
        (430, 140),
        (465, 275),
        (420, 430),
        (300, 515),
        (175, 430),
        (140, 275),
        (195, 145),
    ]
    d5.polygon(pts_outer, fill=(28, 78, 128, 255), outline=(184, 140, 52, 255))
    d5.line(pts_outer + [pts_outer[0]], fill=(184, 140, 52, 255), width=6, joint="curve")
    pts_mid = [(int(300 + (x - 300) * 0.68), int(300 + (y - 300) * 0.68)) for x, y in pts_outer]
    d5.polygon(pts_mid, fill=(192, 54, 48, 255))
    d5.line(pts_mid + [pts_mid[0]], fill=(246, 224, 168, 255), width=3, joint="curve")
    for k in range(18):
        ang = k * (2 * math.pi / 18.0)
        rx = 300 + math.cos(ang) * 145
        ry = 305 + math.sin(ang) * 155
        d5.ellipse((rx - 8, ry - 8, rx + 8, ry + 8), fill=(52, 164, 134, 255))
        d5.ellipse((rx - 3, ry - 3, rx + 3, ry + 3), fill=(250, 240, 200, 255))
    # Anti-alias edges slightly via supersampled slight smoothing along motif lines
    pil5_aa = pil5.resize((1200, 1200), Image.Resampling.BILINEAR).resize(
        (600, 600), Image.Resampling.LANCZOS
    )
    arr5 = np.asarray(pil5_aa, dtype=np.uint8)
    p5 = output_dir / "05_decorative_paisley.png"
    _save_rgba(p5, arr5)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat05_paisley_ornament",
            category="5. Multicolour decorative artwork",
            title="Decorative Paisley & Micro-Bead Ornament",
            image_path=p5,
            recommended_plate_count=8,
            description="Multicolour decorative ornament with gold borders and 6px micro beads.",
            expected_min_unique_colours=_count_unique_rgb(arr5),
        )
    )

    # 6. Fine outlines and 1-2px thin strokes (tiny <1.5% coverage dark/gold linework!)
    arr6 = np.full((600, 600, 4), [248, 245, 236, 255], dtype=np.uint8)
    for cx, cy, col in [
        (170, 180, (226, 134, 148, 255)),
        (430, 180, (124, 188, 174, 255)),
        (300, 390, (238, 186, 98, 255)),
    ]:
        cv2.circle(arr6, (cx, cy), 108, col, -1, lineType=cv2.LINE_AA)
        # Fine 1.5px dark charcoal ink outline + delicate internal hairline hatch lines
        cv2.circle(arr6, (cx, cy), 108, (22, 24, 28, 255), 2, lineType=cv2.LINE_AA)
        for ray in range(12):
            ang = ray * math.pi / 6.0
            ray_start = (int(cx + math.cos(ang) * 16), int(cy + math.sin(ang) * 16))
            ray_end = (int(cx + math.cos(ang) * 98), int(cy + math.sin(ang) * 98))
            cv2.line(arr6, ray_start, ray_end, (22, 24, 28, 255), 1, lineType=cv2.LINE_AA)
    p6 = output_dir / "06_fine_outlines.png"
    _save_rgba(p6, arr6)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat06_fine_outlines",
            category="6. Fine outlines and thin strokes",
            title="1px Hairline Strokes & Thin Enclosing Outlines",
            image_path=p6,
            recommended_plate_count=6,
            description="Thin 1-2px dark charcoal linework over soft pastel fills.",
            expected_min_unique_colours=_count_unique_rgb(arr6),
        )
    )

    # 7. Similar-looking low-Delta-E colour combinations
    arr7 = np.full((520, 640, 4), [248, 244, 234, 255], dtype=np.uint8)  # Warm Ivory
    bands = [
        ((30, 40), (200, 240), (235, 226, 206, 255)),   # Cream (DE ~ 5)
        ((220, 40), (410, 240), (218, 204, 180, 255)),  # Sand (DE ~ 6)
        ((430, 40), (610, 240), (196, 180, 156, 255)),  # Taupe Mist (DE ~ 6)
        ((30, 270), (200, 480), (48, 72, 108, 255)),    # Indigo
        ((220, 270), (410, 480), (32, 50, 82, 255)),    # Navy (DE ~ 6)
        ((430, 270), (610, 480), (22, 34, 58, 255)),    # Deep Midnight (DE ~ 5)
    ]
    for tl, br, col in bands:
        cv2.rectangle(arr7, tl, br, col, -1)
        # Subtle curved emblem inside each close-shade block
        midx = (tl[0] + br[0]) // 2
        midy = (tl[1] + br[1]) // 2
        cv2.circle(arr7, (midx, midy), 42, (250, 248, 244, 255), 3, lineType=cv2.LINE_AA)
    p7 = output_dir / "07_similar_colours.png"
    _save_rgba(p7, arr7)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat07_similar_shades",
            category="7. Similar-looking colour combinations",
            title="Low-ΔE Neutral Ecru/Taupe & Navy/Midnight Blocks",
            image_path=p7,
            recommended_plate_count=8,
            description="Subtle tonal differences (ΔE00 ~ 5-7) that aggressive merging destroys.",
            expected_min_unique_colours=_count_unique_rgb(arr7),
        )
    )

    # 8. High-resolution repeat textile pattern (1600x1600 = 2.56 MP)
    tile = np.full((400, 400, 4), [24, 64, 58, 255], dtype=np.uint8)
    for ox, oy in [(200, 200), (0, 0), (400, 0), (0, 400), (400, 400)]:
        for p in range(6):
            _render_floral_petal(
                tile,
                cx=float(ox),
                cy=float(oy),
                angle_rad=p * math.pi / 3.0,
                length=110.0,
                width=58.0,
                inner_rgb=(244, 204, 128),
                outer_rgb=(196, 98, 52),
                vein_rgb=(64, 28, 16),
            )
    arr8 = np.tile(tile, (4, 4, 1))
    p8 = output_dir / "08_highres_repeat.png"
    _save_rgba(p8, arr8)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat08_highres_repeat",
            category="8. High-resolution textile patterns",
            title="1600×1600 (2.56 MP) Seamless Tile Repeat Floral",
            image_path=p8,
            recommended_plate_count=8,
            description="Multi-megapixel seamless pattern benchmarking speed & peak memory.",
            expected_min_unique_colours=_count_unique_rgb(arr8),
        )
    )

    # 9. Artwork with smooth gradients & crisp foreground leaves
    h9, w9 = 540, 640
    yy9, xx9 = np.mgrid[0:h9, 0:w9].astype(np.float32)
    tx9 = xx9 / max(1, w9 - 1)
    ty9 = yy9 / max(1, h9 - 1)
    arr9 = np.zeros((h9, w9, 4), dtype=np.uint8)
    arr9[:, :, 0] = np.clip(
        np.rint(248 - 110 * ty9 + 18 * np.sin(tx9 * math.pi)), 0, 255
    ).astype(np.uint8)
    arr9[:, :, 1] = np.clip(
        np.rint(120 + 95 * (1.0 - ty9) * tx9 + 30 * (1.0 - tx9)), 0, 255
    ).astype(np.uint8)
    arr9[:, :, 2] = np.clip(np.rint(68 + 150 * ty9), 0, 255).astype(np.uint8)
    arr9[:, :, 3] = 255
    for p in range(6):
        _render_floral_petal(
            arr9,
            cx=320.0,
            cy=270.0,
            angle_rad=p * math.pi / 3.0,
            length=150.0,
            width=76.0,
            inner_rgb=(250, 248, 242),
            outer_rgb=(36, 78, 128),
            vein_rgb=(18, 26, 48),
        )
    p9 = output_dir / "09_smooth_gradients.png"
    _save_rgba(p9, arr9)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat09_smooth_gradient",
            category="9. Artwork with gradients",
            title="Smooth Continuous Ombre + Foreground Botanical Motifs",
            image_path=p9,
            recommended_plate_count=12,
            description="Smooth continuous tonal gradient testing banding, SSIM & edge transition.",
            expected_min_unique_colours=_count_unique_rgb(arr9),
        )
    )

    # 10. Extreme artwork containing 40,000+ unique pixel colours (reproducing EXACT limit error!)
    h10, w10 = 768, 768
    yy10, xx10 = np.mgrid[0:h10, 0:w10].astype(np.float32)
    u10 = xx10 / w10
    v10 = yy10 / h10
    # Rich multi-hue botanical warp/weft textured tapestry -> guaranteed > 45k unique colours
    wave_r = 128.0 + 78.0 * np.sin(u10 * 9.0 + np.cos(v10 * 7.0)) + 28.0 * np.sin(u10 * 37.0)
    wave_g = 112.0 + 72.0 * np.cos(v10 * 8.0 - np.sin(u10 * 6.0)) + 22.0 * np.cos(v10 * 31.0)
    wave_b = 132.0 + 82.0 * np.sin((u10 + v10) * 7.5) + 25.0 * np.sin((u10 - v10) * 29.0)
    arr10 = np.zeros((h10, w10, 4), dtype=np.uint8)
    arr10[:, :, 0] = np.clip(np.rint(wave_r), 0, 255).astype(np.uint8)
    arr10[:, :, 1] = np.clip(np.rint(wave_g), 0, 255).astype(np.uint8)
    arr10[:, :, 2] = np.clip(np.rint(wave_b), 0, 255).astype(np.uint8)
    arr10[:, :, 3] = 255
    for i in range(10):
        _render_floral_petal(
            arr10,
            cx=384.0,
            cy=384.0,
            angle_rad=i * math.pi / 5.0,
            length=280.0,
            width=120.0,
            inner_rgb=(252, 232, 168),
            outer_rgb=(174, 34, 72),
            vein_rgb=(32, 14, 24),
        )
    p10 = output_dir / "10_40k_unique_tapestry.png"
    _save_rgba(p10, arr10)
    specs.append(
        BenchmarkCaseSpec(
            case_id="cat10_40k_unique",
            category="10. Artwork containing thousands of unique colours",
            title="40k+ Unique-Colour Woven Botanical Tapestry",
            image_path=p10,
            recommended_plate_count=16,
            description="Adversarial >40k unique-colour artwork triggering baseline 256 limit.",
            expected_min_unique_colours=_count_unique_rgb(arr10),
        )
    )

    return specs
