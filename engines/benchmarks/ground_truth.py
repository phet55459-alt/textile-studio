"""
Ground-truth accuracy benchmark for rotary-screen colour separation.

Each fixture is rendered from a known label map (one label per ink / screen) at 4x
supersampling, box-downsampled (anti-aliased edges like real artwork exports), then
degraded the way customer files arrive in a textile studio: JPEG re-compression,
scanner noise + softening, woven-fabric texture, close tonal shades, and hairlines.

Because the true ink of every pixel is known, we can score what actually matters for
engraving screens -- not just how similar the recombined composite looks:

* palette accuracy  : CIEDE2000 between recovered inks and true inks (Hungarian match)
* pixel accuracy    : fraction of pixels assigned to the correct screen
* interior accuracy : same, excluding the 1 px anti-aliased boundary band
* per-screen IoU    : mean and worst screen
* false islands     : predicted connected components (< 16 px) absent from the truth --
                      each one is a stray dot that would be engraved onto a screen
* pinholes          : small holes inside predicted screens absent from the truth
* hairline recall   : fraction of true thin-line pixels kept on the right screen
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

SS = 4  # supersampling factor used to render anti-aliased edges


# ----------------------------------------------------------------------------------------
# Colour maths (local, so the benchmark does not depend on the code it measures)
# ----------------------------------------------------------------------------------------


def _srgb_to_lab(rgb: NDArray[np.uint8]) -> NDArray[np.float64]:
    c = rgb.astype(np.float64).reshape(-1, 3) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ]
    )
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    eps, kappa = 216.0 / 24389.0, 24389.0 / 27.0
    f = np.where(xyz > eps, np.cbrt(xyz), (kappa * xyz + 16.0) / 116.0)
    lab = np.stack(
        [116.0 * f[:, 1] - 16.0, 500.0 * (f[:, 0] - f[:, 1]), 200.0 * (f[:, 1] - f[:, 2])],
        axis=1,
    )
    return lab


def ciede2000(lab1: NDArray[np.float64], lab2: NDArray[np.float64]) -> NDArray[np.float64]:
    """Vectorised CIEDE2000 between broadcastable Lab arrays (..., 3)."""
    l1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    l2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    c1 = np.hypot(a1, b1)
    c2 = np.hypot(a2, b2)
    cm = (c1 + c2) / 2.0
    g = 0.5 * (1 - np.sqrt(cm**7 / (cm**7 + 25.0**7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    dlp = l2 - l1
    dcp = c2p - c1p
    dhp = h2p - h1p
    dhp = np.where(dhp > 180, dhp - 360, dhp)
    dhp = np.where(dhp < -180, dhp + 360, dhp)
    dhp = np.where((c1p * c2p) == 0, 0, dhp)
    dhp_big = 2 * np.sqrt(c1p * c2p) * np.sin(np.radians(dhp) / 2)
    lpm = (l1 + l2) / 2
    cpm = (c1p + c2p) / 2
    hsum = h1p + h2p
    hpm = np.where(
        (c1p * c2p) == 0,
        hsum,
        np.where(
            np.abs(h1p - h2p) > 180, np.where(hsum < 360, hsum + 360, hsum - 360) / 2, hsum / 2
        ),
    )
    t = (
        1
        - 0.17 * np.cos(np.radians(hpm - 30))
        + 0.24 * np.cos(np.radians(2 * hpm))
        + 0.32 * np.cos(np.radians(3 * hpm + 6))
        - 0.20 * np.cos(np.radians(4 * hpm - 63))
    )
    d_theta = 30 * np.exp(-(((hpm - 275) / 25) ** 2))
    rc = 2 * np.sqrt(cpm**7 / (cpm**7 + 25.0**7))
    sl = 1 + (0.015 * (lpm - 50) ** 2) / np.sqrt(20 + (lpm - 50) ** 2)
    sc = 1 + 0.045 * cpm
    sh = 1 + 0.015 * cpm * t
    rt = -np.sin(np.radians(2 * d_theta)) * rc
    de: NDArray[np.float64] = np.sqrt(
        (dlp / sl) ** 2 + (dcp / sc) ** 2 + (dhp_big / sh) ** 2 + rt * (dcp / sc) * (dhp_big / sh)
    ).astype(np.float64)
    return de


# ----------------------------------------------------------------------------------------
# Fixture rendering
# ----------------------------------------------------------------------------------------


@dataclass
class GroundTruthFixture:
    case_id: str
    title: str
    inks: list[tuple[int, int, int]]  # true screen colours, index == label
    labels: NDArray[np.int32]  # (H, W) true screen per pixel
    thin_mask: NDArray[np.bool_]  # (H, W) pixels belonging to hairlines (<= ~2 px)
    image_bytes: bytes  # encoded file as a customer would upload it
    file_ext: str
    notes: str = ""
    extra: dict[str, object] = field(default_factory=dict)


class _Canvas:
    """Draw labelled shapes at SS x resolution; track which strokes are hairlines."""

    def __init__(self, w: int, h: int, ground: int) -> None:
        self.w, self.h = w, h
        self.lab = Image.new("L", (w * SS, h * SS), ground)
        self.thin = Image.new("L", (w * SS, h * SS), 0)
        self.d = ImageDraw.Draw(self.lab)
        self.dt = ImageDraw.Draw(self.thin)

    def ellipse(self, cx: float, cy: float, rx: float, ry: float, ink: int) -> None:
        s = SS
        box = [(cx - rx) * s, (cy - ry) * s, (cx + rx) * s, (cy + ry) * s]
        self.d.ellipse(box, fill=ink)
        self.dt.ellipse(box, fill=0)

    def polygon(self, pts: list[tuple[float, float]], ink: int) -> None:
        spts = [(x * SS, y * SS) for x, y in pts]
        self.d.polygon(spts, fill=ink)
        self.dt.polygon(spts, fill=0)

    def line(
        self, pts: list[tuple[float, float]], ink: int, width: float, thin: bool | None = None
    ) -> None:
        wpx = max(1, round(width * SS))
        spts = [(x * SS, y * SS) for x, y in pts]
        self.d.line(spts, fill=ink, width=wpx, joint="curve")
        is_thin = thin if thin is not None else width <= 2.0
        # later strokes overwrite earlier ones: clear the hairline record under any stroke
        self.dt.line(spts, fill=(ink + 1) if is_thin else 0, width=wpx, joint="curve")

    def finish(self) -> tuple[NDArray[np.int32], NDArray[np.int32], NDArray[np.bool_]]:
        lab_ss = np.asarray(self.lab, dtype=np.int32)
        thin_ss = np.asarray(self.thin, dtype=np.int32)  # 0 = none, else hairline ink + 1
        h, w = self.h, self.w
        blocks = lab_ss.reshape(h, SS, w, SS).transpose(0, 2, 1, 3).reshape(h, w, SS * SS)
        n_ink = int(lab_ss.max()) + 1
        counts = np.stack([(blocks == k).sum(axis=2) for k in range(n_ink)], axis=2)
        labels = np.argmax(counts, axis=2).astype(np.int32)
        # A hairline is a deliberate design element: a separator must keep it continuous even
        # where it covers < 50 % of a pixel, so pixels with >= 35 % hairline coverage belong
        # to the hairline ink in the ground truth.
        tb = thin_ss.reshape(h, SS, w, SS).transpose(0, 2, 1, 3).reshape(h, w, SS * SS)
        thin_cov = (tb > 0).mean(axis=2)
        thin = thin_cov >= 0.35
        if np.any(thin):
            t_counts = np.stack([(tb == k + 1).sum(axis=2) for k in range(n_ink)], axis=2)
            labels = np.where(thin, np.argmax(t_counts, axis=2), labels).astype(np.int32)
        return lab_ss, labels, thin


def _render_rgb(
    lab_ss: NDArray[np.int32], inks: list[tuple[int, int, int]], w: int, h: int
) -> NDArray[np.uint8]:
    pal = np.array(inks, dtype=np.float32)
    # average in linear light like a real rasteriser / downsampler would
    lin_pal = np.where(
        pal / 255.0 <= 0.04045, pal / 255.0 / 12.92, ((pal / 255.0 + 0.055) / 1.055) ** 2.4
    )
    hi = lin_pal[lab_ss]
    lo = hi.reshape(h, SS, w, SS, 3).mean(axis=(1, 3))
    srgb = np.where(lo <= 0.0031308, lo * 12.92, 1.055 * np.power(lo, 1 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8)


def _teardrop(
    cx: float, cy: float, size: float, angle: float, curl: float = 0.55
) -> list[tuple[float, float]]:
    """Paisley ("boteh") outline as a polygon."""
    pts = []
    for i in range(72):
        t = i / 72 * 2 * math.pi
        r = size * (0.55 + 0.45 * math.cos(t)) * (1 + 0.18 * math.sin(2 * t))
        x = r * math.cos(t)
        y = 0.62 * r * math.sin(t) + curl * size * 0.25 * math.sin(t) ** 3 * (1 if x > 0 else -0.2)
        pts.append(
            (
                cx + x * math.cos(angle) - y * math.sin(angle),
                cy + x * math.sin(angle) + y * math.cos(angle),
            )
        )
    return pts


def _petal_flower(
    cv: _Canvas,
    cx: float,
    cy: float,
    r: float,
    n: int,
    petal: int,
    centre: int,
    vein: int,
    rot: float,
) -> None:
    for i in range(n):
        a = rot + i * 2 * math.pi / n
        px, py = cx + math.cos(a) * r * 0.55, cy + math.sin(a) * r * 0.55
        pts = []
        for j in range(40):
            t = j / 40 * 2 * math.pi
            x = r * 0.55 * math.cos(t)
            y = r * 0.24 * math.sin(t) * (1 - 0.3 * math.cos(t))
            pts.append(
                (px + x * math.cos(a) - y * math.sin(a), py + x * math.sin(a) + y * math.cos(a))
            )
        cv.polygon(pts, petal)
        cv.line(
            [
                (cx + math.cos(a) * r * 0.2, cy + math.sin(a) * r * 0.2),
                (cx + math.cos(a) * r * 0.95, cy + math.sin(a) * r * 0.95),
            ],
            vein,
            1.6,
        )
    cv.ellipse(cx, cy, r * 0.22, r * 0.22, centre)


def _leaf(
    cv: _Canvas, cx: float, cy: float, length: float, angle: float, body: int, vein: int
) -> None:
    pts = []
    for j in range(48):
        t = j / 48 * 2 * math.pi
        x = length * 0.5 * math.cos(t)
        y = length * 0.18 * math.sin(t) * (1 + 0.35 * math.cos(t))
        pts.append(
            (
                cx + x * math.cos(angle) - y * math.sin(angle),
                cy + x * math.sin(angle) + y * math.cos(angle),
            )
        )
    cv.polygon(pts, body)
    ex, ey = math.cos(angle) * length * 0.48, math.sin(angle) * length * 0.48
    cv.line([(cx - ex, cy - ey), (cx + ex, cy + ey)], vein, 1.4)
    for k in (-0.25, 0.0, 0.25):
        bx, by = cx + math.cos(angle) * length * k, cy + math.sin(angle) * length * k
        for side in (-1, 1):
            a2 = angle + side * 0.8
            cv.line(
                [(bx, by), (bx + math.cos(a2) * length * 0.16, by + math.sin(a2) * length * 0.16)],
                vein,
                1.2,
            )


def _encode(rgb: NDArray[np.uint8], fmt: str, quality: int = 90) -> tuple[bytes, str]:
    buf = io.BytesIO()
    im = Image.fromarray(rgb)
    if fmt == "jpeg":
        im.save(buf, format="JPEG", quality=quality, subsampling=2)  # 4:2:0 like most exports
        return buf.getvalue(), ".jpg"
    im.save(buf, format="PNG")
    return buf.getvalue(), ".png"


def _degrade_scan(
    rgb: NDArray[np.uint8], rng: np.random.Generator, sigma_noise: float, blur: float
) -> NDArray[np.uint8]:
    f = rgb.astype(np.float32)
    if blur > 0:
        f = np.asarray(cv2.GaussianBlur(f, (0, 0), blur), dtype=np.float32)
    f += rng.normal(0.0, sigma_noise, f.shape).astype(np.float32)
    return np.clip(np.rint(f), 0, 255).astype(np.uint8)


def _fabric_texture(rgb: NDArray[np.uint8], amp: float) -> NDArray[np.uint8]:
    h, w = rgb.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    weave = np.sin(xx * 2 * math.pi / 3.0) * np.sin(yy * 2 * math.pi / 3.0)
    slub = np.sin(yy * 0.07 + np.sin(xx * 0.013) * 3) * 0.6
    tex = (weave * 0.7 + slub * 0.3) * amp
    f = rgb.astype(np.float32) * (1.0 + tex[:, :, None] / 255.0 * 2.2) + tex[:, :, None] * 0.4
    out: NDArray[np.uint8] = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    return out


# --- design generators -----------------------------------------------------------------


def _design_paisley(
    w: int, h: int, rng: np.random.Generator
) -> tuple[_Canvas, list[tuple[int, int, int]]]:
    inks = [
        (236, 226, 204),  # 0 ivory ground
        (128, 24, 42),  # 1 maroon
        (24, 60, 112),  # 2 indigo
        (214, 158, 46),  # 3 saffron
        (34, 104, 72),  # 4 bottle green
        (196, 82, 54),  # 5 rust
        (38, 30, 28),  # 6 near-black outline
        (232, 170, 160),  # 7 rose
    ]
    cv = _Canvas(w, h, 0)
    for gy in range(0, h + 120, 150):
        for gx in range(0, w + 120, 170):
            ox = gx + (85 if (gy // 150) % 2 else 0) + rng.uniform(-8, 8)
            oy = gy + rng.uniform(-8, 8)
            ang = rng.uniform(-0.6, 0.6)
            cv.polygon(_teardrop(ox, oy, 62, ang), 1)
            cv.polygon(_teardrop(ox + 4, oy, 46, ang), 7)
            cv.polygon(_teardrop(ox + 8, oy, 32, ang), 2)
            outline = _teardrop(ox, oy, 62, ang)
            cv.line(outline + [outline[0]], 6, 1.8)
            _petal_flower(cv, ox + 8, oy, 15, 6, 3, 5, 6, ang)
            for k in range(14):  # dotted border of 3 px beads
                t = k / 14 * 2 * math.pi
                bx = ox + math.cos(t) * 70
                by = oy + math.sin(t) * 46
                cv.ellipse(bx, by, 1.8, 1.8, 3)
            _leaf(cv, ox - 60, oy + 50, 38, ang + 0.9, 4, 6)
    return cv, inks


def _design_floral_tonal(
    w: int, h: int, rng: np.random.Generator
) -> tuple[_Canvas, list[tuple[int, int, int]]]:
    # Tone-on-tone shades separated by only ~6-10 dE00 -- typical of rotary florals
    inks = [
        (246, 238, 236),  # 0 off-white ground
        (240, 196, 204),  # 1 blush
        (226, 150, 168),  # 2 pink
        (198, 92, 120),  # 3 deep pink
        (150, 40, 78),  # 4 berry
        (176, 204, 160),  # 5 sage light
        (110, 150, 98),  # 6 sage mid
        (58, 96, 62),  # 7 forest
        (246, 214, 140),  # 8 butter
        (70, 52, 64),  # 9 aubergine outline
    ]
    cv = _Canvas(w, h, 0)
    for _ in range(26):
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.uniform(26, 58)
        for k, (ink, rr) in enumerate([(1, 1.0), (2, 0.78), (3, 0.55), (4, 0.3)]):
            _petal_flower(
                cv,
                cx,
                cy,
                r * rr,
                7 - (k % 2),
                ink,
                8,
                9 if k == 0 else ink + 1 if ink < 4 else 9,
                rng.uniform(0, 6.28),
            )
        for _j in range(3):
            _leaf(
                cv,
                cx + rng.uniform(-r, r) * 1.4,
                cy + rng.uniform(-r, r) * 1.4,
                r * rng.uniform(0.8, 1.2),
                rng.uniform(0, 6.28),
                int(rng.choice([5, 6, 7])),
                7,
            )
    return cv, inks


def _design_hairline_geo(
    w: int, h: int, rng: np.random.Generator
) -> tuple[_Canvas, list[tuple[int, int, int]]]:
    inks = [
        (24, 34, 58),  # 0 navy ground
        (230, 222, 200),  # 1 cream
        (200, 60, 50),  # 2 red
        (240, 190, 60),  # 3 gold
        (90, 170, 190),  # 4 teal
        (150, 120, 190),  # 5 lilac
    ]
    cv = _Canvas(w, h, 0)
    step = 46
    for y in range(-step, h + step, step):
        for x in range(-step, w + step, step):
            cx, cy = x + (step / 2 if (y // step) % 2 else 0), y
            pts: list[tuple[float, float]] = [
                (cx, cy - 20),
                (cx + 20, cy),
                (cx, cy + 20),
                (cx - 20, cy),
            ]
            cv.polygon(pts, 4 if ((x + y) // step) % 3 else 5)
            cv.line(pts + [pts[0]], 1, 1.2)
            cv.ellipse(cx, cy, 4.5, 4.5, 2)
            cv.ellipse(cx, cy, 1.6, 1.6, 3)
    for k in range(0, w, 23):  # pinstripes 1-1.5 px
        cv.line([(k, 0), (k + h * 0.15, h)], 3, 1.1 + 0.4 * (k % 2))
    for k in range(0, h, 61):
        cv.line([(0, k), (w, k + 9)], 2, 1.3)
    return cv, inks


def _design_many_inks(
    w: int, h: int, rng: np.random.Generator
) -> tuple[_Canvas, list[tuple[int, int, int]]]:
    inks = [
        (250, 246, 240),
        (20, 20, 24),
        (190, 30, 45),
        (240, 120, 40),
        (250, 210, 60),
        (120, 180, 60),
        (30, 120, 80),
        (40, 150, 200),
        (30, 60, 140),
        (110, 60, 150),
        (220, 120, 170),
        (140, 90, 60),
        (200, 170, 130),
        (120, 120, 125),
        (90, 200, 190),
        (245, 170, 150),
    ]
    cv = _Canvas(w, h, 0)
    for _ in range(140):
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        kind = rng.integers(0, 4)
        ink = int(rng.integers(1, len(inks)))
        if kind == 0:
            cv.ellipse(cx, cy, rng.uniform(5, 30), rng.uniform(5, 30), ink)
        elif kind == 1:
            cv.polygon(_teardrop(cx, cy, rng.uniform(14, 40), rng.uniform(0, 6.28)), ink)
        elif kind == 2:
            _petal_flower(
                cv,
                cx,
                cy,
                rng.uniform(12, 34),
                int(rng.integers(5, 9)),
                ink,
                int(rng.integers(1, len(inks))),
                1,
                rng.uniform(0, 6.28),
            )
        else:
            _leaf(cv, cx, cy, rng.uniform(16, 44), rng.uniform(0, 6.28), ink, 1)
    for _ in range(260):  # small 2-4 px accent dots
        cv.ellipse(
            rng.uniform(0, w),
            rng.uniform(0, h),
            rng.uniform(1.2, 2.2),
            rng.uniform(1.2, 2.2),
            int(rng.integers(1, len(inks))),
        )
    return cv, inks


DesignFn = Callable[[int, int, np.random.Generator], tuple[_Canvas, list[tuple[int, int, int]]]]


@dataclass(frozen=True)
class _CaseSpec:
    case_id: str
    title: str
    design: DesignFn
    degrade: str  # "png" | "jpeg85" | "jpeg70" | "scan" | "fabric"


CASES: tuple[_CaseSpec, ...] = (
    _CaseSpec("paisley_png", "Paisley 8 inks, clean anti-aliased PNG", _design_paisley, "png"),
    _CaseSpec("paisley_jpeg", "Paisley 8 inks, JPEG q70 4:2:0", _design_paisley, "jpeg70"),
    _CaseSpec(
        "paisley_scan", "Paisley 8 inks, scanned (noise+soften) JPEG", _design_paisley, "scan"
    ),
    _CaseSpec(
        "tonal_floral_jpeg", "Tone-on-tone floral 10 inks, JPEG q85", _design_floral_tonal, "jpeg85"
    ),
    _CaseSpec(
        "tonal_floral_fabric",
        "Tone-on-tone floral 10 inks on fabric texture",
        _design_floral_tonal,
        "fabric",
    ),
    _CaseSpec(
        "hairline_geo_jpeg",
        "Geometric with 1-1.5 px pinstripes, JPEG q85",
        _design_hairline_geo,
        "jpeg85",
    ),
    _CaseSpec(
        "many_inks_jpeg",
        "16-ink multicolour with 2-4 px dots, JPEG q85",
        _design_many_inks,
        "jpeg85",
    ),
    _CaseSpec(
        "many_inks_scan",
        "16-ink multicolour, scanned (noise+soften) JPEG",
        _design_many_inks,
        "scan",
    ),
)


def build_fixture(
    spec: _CaseSpec, *, width: int = 900, height: int = 700, seed: int = 7
) -> GroundTruthFixture:
    rng = np.random.default_rng(seed + sum(map(ord, spec.case_id)) % 1000)
    cv, inks = spec.design(width, height, rng)
    lab_ss, labels, thin = cv.finish()
    rgb = _render_rgb(lab_ss, inks, width, height)
    del lab_ss
    deg = spec.degrade
    if deg == "png":
        data, ext = _encode(rgb, "png")
    elif deg == "jpeg85":
        data, ext = _encode(rgb, "jpeg", 85)
    elif deg == "jpeg70":
        data, ext = _encode(rgb, "jpeg", 70)
    elif deg == "scan":
        data, ext = _encode(_degrade_scan(rgb, rng, sigma_noise=5.0, blur=0.6), "jpeg", 88)
    elif deg == "fabric":
        data, ext = _encode(_fabric_texture(_degrade_scan(rgb, rng, 2.5, 0.0), amp=7.0), "jpeg", 90)
    else:  # pragma: no cover
        raise ValueError(deg)
    return GroundTruthFixture(
        case_id=spec.case_id,
        title=spec.title,
        inks=inks,
        labels=labels,
        thin_mask=thin,
        image_bytes=data,
        file_ext=ext,
    )


def build_suite(out_dir: Path | None = None, **kw: int) -> list[GroundTruthFixture]:
    fixtures = [build_fixture(s, **kw) for s in CASES]
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        for fx in fixtures:
            (out_dir / f"{fx.case_id}{fx.file_ext}").write_bytes(fx.image_bytes)
    return fixtures


# ----------------------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------------------


@dataclass
class SeparationScore:
    case_id: str
    n_true: int
    n_pred: int
    palette_mean_de: float
    palette_max_de: float
    pixel_accuracy: float
    interior_accuracy: float
    mean_iou: float
    min_iou: float
    false_islands: int
    pinholes: int
    hairline_recall: float
    seconds: float = 0.0

    def row(self) -> str:
        return (
            f"{self.case_id:<22} {self.n_true:>3}/{self.n_pred:<3} "
            f"{self.palette_mean_de:>6.2f} {self.palette_max_de:>6.2f} "
            f"{self.pixel_accuracy * 100:>7.2f} {self.interior_accuracy * 100:>7.2f} "
            f"{self.mean_iou:>6.3f} {self.min_iou:>6.3f} {self.false_islands:>7d} "
            f"{self.pinholes:>6d} {self.hairline_recall * 100:>7.2f} {self.seconds:>7.2f}"
        )

    @staticmethod
    def header() -> str:
        return (
            f"{'case':<22} {'K t/p':>7} {'palDE':>6} {'palMx':>6} {'pixAcc':>7} {'intAcc':>7} "
            f"{'mIoU':>6} {'minIoU':>6} {'islands':>7} {'holes':>6} {'hairR':>7} {'sec':>7}"
        )


def _small_components(
    mask: NDArray[np.bool_], max_area: int
) -> tuple[NDArray[np.int32], NDArray[np.int32], int]:
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    return np.asarray(lab, dtype=np.int32), np.asarray(stats, dtype=np.int32), int(n)


def score_separation(
    fx: GroundTruthFixture,
    pred_rgb: list[tuple[int, int, int]],
    pred_labels: NDArray[np.int32],
    *,
    seconds: float = 0.0,
    island_max_area: int = 16,
) -> SeparationScore:
    """Score a predicted per-pixel screen assignment (`-1` = unassigned) against truth."""
    true_lab = _srgb_to_lab(np.array(fx.inks, dtype=np.uint8))
    pred_lab = _srgb_to_lab(np.array(pred_rgb, dtype=np.uint8)) if pred_rgb else np.zeros((0, 3))
    n_t, n_p = len(fx.inks), len(pred_rgb)

    # Hungarian match on colour + spatial overlap so a swapped-but-similar ink is still caught
    de = ciede2000(true_lab[:, None, :], pred_lab[None, :, :]) if n_p else np.zeros((n_t, 0))
    gt = fx.labels
    conf = np.zeros((n_t, max(n_p, 1)), dtype=np.int64)
    valid = pred_labels >= 0
    np.add.at(conf, (gt[valid], pred_labels[valid]), 1)
    gt_sizes = np.bincount(gt.ravel(), minlength=n_t).astype(np.float64)
    overlap_frac = conf[:, :n_p] / np.maximum(gt_sizes[:, None], 1.0)
    cost = de / 10.0 - overlap_frac * 4.0
    rows, cols = linear_sum_assignment(cost) if n_p else (np.array([], int), np.array([], int))
    mapping = np.full(max(n_p, 1), -1, dtype=np.int64)  # pred -> true
    mapping[cols] = rows
    matched_de = de[rows, cols] if n_p else np.array([99.0])
    unmatched_true = n_t - len(rows)
    pal_mean = float(np.mean(np.concatenate([matched_de, np.full(unmatched_true, 50.0)])))
    pal_max = float(np.max(np.concatenate([matched_de, np.full(unmatched_true, 50.0)])))

    mapped = np.where(valid, mapping[np.clip(pred_labels, 0, None)], -1)
    correct = mapped == gt
    pix_acc = float(np.mean(correct))

    # 1 px boundary band of the truth is excluded for interior accuracy
    edge = np.zeros_like(gt, dtype=bool)
    edge[:, 1:] |= gt[:, 1:] != gt[:, :-1]
    edge[:, :-1] |= gt[:, 1:] != gt[:, :-1]
    edge[1:, :] |= gt[1:, :] != gt[:-1, :]
    edge[:-1, :] |= gt[1:, :] != gt[:-1, :]
    interior = ~edge
    int_acc = float(np.mean(correct[interior]))

    ious = []
    islands = 0
    holes = 0
    for k in range(n_t):
        t_m = gt == k
        p_m = mapped == k
        inter = np.count_nonzero(t_m & p_m)
        union = np.count_nonzero(t_m | p_m)
        ious.append(inter / union if union else 1.0)
        # false islands: small predicted components that do not touch the true region
        lab_p, st_p, n_cc = _small_components(p_m, island_max_area)
        if n_cc > 1:
            t_dil = cv2.dilate(t_m.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            small_ids = np.nonzero(st_p[1:, cv2.CC_STAT_AREA] < island_max_area)[0] + 1
            if len(small_ids):
                touch = np.zeros(n_cc, dtype=bool)
                ids_touch = np.unique(lab_p[t_dil & p_m])
                touch[ids_touch] = True
                islands += int(np.count_nonzero(~touch[small_ids]))
        # pinholes: small holes in predicted plate that are not holes in truth
        lab_h, st_h, n_h = _small_components(~p_m, island_max_area)
        if n_h > 1:
            small_h = np.nonzero(st_h[1:, cv2.CC_STAT_AREA] < island_max_area)[0] + 1
            if len(small_h):
                not_t = cv2.dilate((~t_m).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
                genuine = np.zeros(n_h, dtype=bool)
                genuine[np.unique(lab_h[not_t & ~t_m & ~p_m])] = True
                holes += int(np.count_nonzero(~genuine[small_h]))

    # hairline continuity: centreline pixels of true hairlines that have the same ink
    # predicted within 1 px (line present and unbroken; +-1 px width is irrelevant)
    from skimage.morphology import skeletonize

    thin = fx.thin_mask
    if np.any(thin):
        hits = 0
        total = 0
        for k in np.unique(gt[thin]):
            sk = np.asarray(skeletonize(thin & (gt == k)), dtype=np.bool_)  # type: ignore[no-untyped-call]
            if not sk.any():
                continue
            near = cv2.dilate((mapped == k).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            hits += int(np.count_nonzero(sk & near))
            total += int(np.count_nonzero(sk))
        hair = hits / total if total else 1.0
    else:
        hair = 1.0
    return SeparationScore(
        case_id=fx.case_id,
        n_true=n_t,
        n_pred=n_p,
        palette_mean_de=pal_mean,
        palette_max_de=pal_max,
        pixel_accuracy=pix_acc,
        interior_accuracy=int_acc,
        mean_iou=float(np.mean(ious)),
        min_iou=float(np.min(ious)),
        false_islands=islands,
        pinholes=holes,
        hairline_recall=hair,
        seconds=seconds,
    )


def labels_from_masks(masks: list[NDArray[np.uint8]]) -> NDArray[np.int32]:
    """Collapse binary/soft plate masks into a per-pixel argmax screen map (-1 where empty)."""
    stack = np.stack(masks, axis=0)
    lbl = np.argmax(stack, axis=0).astype(np.int32)
    lbl[np.max(stack, axis=0) == 0] = -1
    return lbl


# ----------------------------------------------------------------------------------------
# Print-resolution truth for low-resolution uploads
# ----------------------------------------------------------------------------------------


def _render_rgb_strips(
    lab_ss: NDArray[np.uint8], inks: list[tuple[int, int, int]], w: int, h: int, ss: int
) -> NDArray[np.uint8]:
    """Like `_render_rgb` (linear-light box filter) for any supersampling, in row strips."""
    pal = np.array(inks, dtype=np.float32) / 255.0
    lin_pal = np.where(pal <= 0.04045, pal / 12.92, ((pal + 0.055) / 1.055) ** 2.4).astype(
        np.float32
    )
    out = np.empty((h, w, 3), dtype=np.uint8)
    step = max(1, 2_000_000 // (w * ss * ss))
    for y0 in range(0, h, step):
        y1 = min(h, y0 + step)
        lo = lin_pal[lab_ss[y0 * ss : y1 * ss]].reshape(y1 - y0, ss, w, ss, 3).mean(axis=(1, 3))
        srgb = np.where(lo <= 0.0031308, lo * 12.92, 1.055 * np.power(lo, 1 / 2.4) - 0.055)
        out[y0:y1] = np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8)
    return out


def _labels_from_supersampled(
    lab_ss: NDArray[np.uint8], thin_ss: NDArray[np.uint8], w: int, h: int, n_ink: int
) -> tuple[NDArray[np.int32], NDArray[np.bool_]]:
    """`_Canvas.finish` labelling (majority, hairlines at >= 35 %) in row strips."""
    labels = np.empty((h, w), dtype=np.int32)
    thin = np.empty((h, w), dtype=np.bool_)
    step = max(1, 1_000_000 // (w * SS * SS))
    for y0 in range(0, h, step):
        y1 = min(h, y0 + step)
        rows = y1 - y0
        b = (
            lab_ss[y0 * SS : y1 * SS]
            .reshape(rows, SS, w, SS)
            .transpose(0, 2, 1, 3)
            .reshape(rows, w, SS * SS)
        )
        tb = (
            thin_ss[y0 * SS : y1 * SS]
            .reshape(rows, SS, w, SS)
            .transpose(0, 2, 1, 3)
            .reshape(rows, w, SS * SS)
        )
        lab = np.argmax(np.stack([(b == k).sum(axis=2) for k in range(n_ink)], axis=2), axis=2)
        th = (tb > 0).mean(axis=2) >= 0.35
        if np.any(th):
            tc = np.stack([(tb == k + 1).sum(axis=2) for k in range(n_ink)], axis=2)
            lab = np.where(th, np.argmax(tc, axis=2), lab)
        labels[y0:y1] = lab
        thin[y0:y1] = th
    return labels, thin


def build_upscale_fixture(
    spec: _CaseSpec, *, scale: int, width: int = 600, height: int = 450, seed: int = 7
) -> GroundTruthFixture:
    """
    A low-resolution upload with print-resolution truth.

    The design is drawn at `scale` x its size (the truth labels, at `scale * width` x
    `scale * height`), area-downsampled in linear light to `width` x `height` -- what a
    web-size or reduced copy of the artwork looks like -- and degraded like `spec`.
    """
    global SS
    rng = np.random.default_rng(seed + sum(map(ord, spec.case_id)) % 1000)
    base_ss = SS
    SS = base_ss * scale
    try:
        cv, inks = spec.design(width, height, rng)
    finally:
        SS = base_ss
    lab_ss = np.asarray(cv.lab, dtype=np.uint8)
    thin_ss = np.asarray(cv.thin, dtype=np.uint8)
    labels, thin = _labels_from_supersampled(
        lab_ss, thin_ss, width * scale, height * scale, len(inks)
    )
    rgb = _render_rgb_strips(lab_ss, inks, width, height, base_ss * scale)
    del lab_ss, thin_ss
    deg = spec.degrade
    if deg == "png":
        data, ext = _encode(rgb, "png")
    elif deg == "jpeg85":
        data, ext = _encode(rgb, "jpeg", 85)
    elif deg == "jpeg70":
        data, ext = _encode(rgb, "jpeg", 70)
    elif deg == "scan":
        data, ext = _encode(_degrade_scan(rgb, rng, sigma_noise=5.0, blur=0.6), "jpeg", 88)
    elif deg == "fabric":
        data, ext = _encode(_fabric_texture(_degrade_scan(rgb, rng, 2.5, 0.0), amp=7.0), "jpeg", 90)
    else:  # pragma: no cover
        raise ValueError(deg)
    return GroundTruthFixture(
        case_id=spec.case_id,
        title=f"{spec.title} (uploaded at 1/{scale} of print resolution)",
        inks=inks,
        labels=labels,
        thin_mask=thin,
        image_bytes=data,
        file_ext=ext,
        extra={"scale": scale, "upload_width": width, "upload_height": height},
    )
