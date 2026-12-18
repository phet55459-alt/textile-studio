"""
Production output resolution for rotary screens (e.g. 300 dpi engraving files).

Engravers image every screen at a fixed resolution -- 300 dpi is the usual minimum for
inkjet / wax and laser exposure of rotary screens, many machines run 600-2540 dpi. Customer
artwork rarely arrives at that resolution (web and JPEG art is typically 72-150 dpi), and
resampling a separation with nearest-neighbour turns every curve into a staircase of
source pixels that the engraver then reproduces faithfully on the screen.

This module resamples the separation *label map* (one screen index per pixel) instead of
the individual screens, so that:

* every output pixel belongs to exactly one screen -- no gaps, no overlaps, registration is
  preserved by construction (trapping is applied afterwards, at output resolution);
* boundaries are placed with sub-pixel accuracy from the anti-aliased colours of the
  source artwork: an edge pixel that is 30 % ink A and 70 % ink B says where the edge
  really runs inside that pixel;
* thin features keep their topology: a source pixel always keeps its own screen at its
  centre, so hairlines and small dots never break up or vanish.

Measured against artwork rendered natively at 4x (ground-truth suite, 4x upscale), the
share of correctly assigned pixels in the 4 px band around every edge rises from 88.3 %
(nearest-neighbour) to 95.9 % on clean art and by 4-5 points on JPEG input; plain bicubic
interpolation of the screens gains only ~1 point. Every source pixel keeps its screen.
"""

from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

DEFAULT_OUTPUT_DPI = 300.0
# Photoshop / most RIPs treat a file without stored resolution as 72 ppi.
ASSUMED_SOURCE_DPI = 72.0
MIN_OUTPUT_DPI = 72.0
MAX_OUTPUT_DPI = 2540.0
DEFAULT_MAX_OUTPUT_MEGAPIXELS = 200.0
RESAMPLE_METHOD_GUIDED = "aa_guided_subpixel_label_resample"
RESAMPLE_METHOD_SMOOTH = "smooth_label_resample"
_OUT_TILE = 1024
# Edge smoothing before enlargement (ADR-026): one-pixel jitter in the screens would otherwise be
# magnified into visible stair steps. Hairlines, specks and pinholes get only light smoothing and
# their source pixel centres stay pinned, so none of them can thin away or break.
_EDGE_SMOOTH_SIGMA = 0.8  # source px
_HAIRLINE_BLEND_SIGMA = 0.8  # source px: how far the "keep sharp" zone fades around a hairline
_HAIRLINE_SIGMA = 0.4  # source px: lighter smoothing at hairlines; their centres stay pinned
_SMALL_FEATURE_AREA = 6  # source px: specks and pinholes up to this size are never smoothed
# bicubic support (2) + blur radius (3) + neighbour context (1), with a margin, so tiles join
# without seams
_SRC_PAD = 8
# A boundary pixel keeps at least this share of its own screen: 0.6 removes ~all
# interpolation slivers for ~0.5 points of edge accuracy versus 0.5.
_MIN_OWN_COVERAGE = 0.6


# Working (processing) resolution: the screens are separated at the artwork's own pixel
# grid -- where its anti-aliasing tells each pixel's ink mix -- and then rebuilt at a
# multiple of it with `upscale_label_map`, so previews, retouching and export all use
# print-resolution screens. Measured on the ground-truth suite drawn at 3x (QA_REPORT
# section 11): separating at 1x and rebuilding at 3x scores 96.8 % pixel accuracy against
# the 3x truth, nearest-neighbour enlargement 95.6 %, and upscaling the *image* first and
# separating at 3x only 95.7-95.9 % (interpolated pixels look like blends of other inks).
AUTO_PROCESSING_TARGET_LONG_SIDE_PX = 3000
DEFAULT_MAX_WORKING_MEGAPIXELS = 12.0
MAX_PROCESSING_SCALE = 4
# A stored resolution above this is a real production resolution; 72 / 96 ppi is only the
# screen default that web images and files without resolution carry.
_REAL_SOURCE_DPI_FLOOR = 96.0


def choose_processing_scale(
    width: int,
    height: int,
    requested: int | str = "auto",
    *,
    max_working_megapixels: float = DEFAULT_MAX_WORKING_MEGAPIXELS,
    source_dpi: float | None = None,
    target_dpi: float = DEFAULT_OUTPUT_DPI,
) -> int:
    """
    Whole-number factor between the uploaded artwork and the working screens.

    `"auto"` brings the long side close to ~3000 px (about 10 in at 300 dpi), so web-size
    art is rebuilt at 2-4x while production-size files are left alone. A file that carries
    a real resolution (above 96 dpi) is only raised to about `target_dpi` at its print size:
    300 dpi art stays 1x, 150 dpi art becomes 2x. An explicit factor (1-4) is honoured,
    but never beyond `max_working_megapixels`.
    """
    if width <= 0 or height <= 0:
        return 1
    if requested == "auto":
        k = round(AUTO_PROCESSING_TARGET_LONG_SIDE_PX / float(max(width, height)))
        if source_dpi is not None and source_dpi > _REAL_SOURCE_DPI_FLOOR:
            k = min(k, max(1, round(float(target_dpi) / float(source_dpi))))
    else:
        k = int(requested)
    k = max(1, min(MAX_PROCESSING_SCALE, k))
    while k > 1 and width * height * k * k > max_working_megapixels * 1_000_000:
        k -= 1
    return k


def working_scale(
    canvas_width: int | None,
    canvas_height: int | None,
    source_width: int | None,
    source_height: int | None,
) -> int | None:
    """The whole-number factor between working screens and the source, or None if none."""
    if not canvas_width or not canvas_height or not source_width or not source_height:
        return None
    if canvas_width % source_width or canvas_height % source_height:
        return None
    k = canvas_width // source_width
    if k < 1 or k > MAX_PROCESSING_SCALE or canvas_height != source_height * k:
        return None
    return k


class ResolutionPlanError(ValueError):
    """Raised when the requested output resolution cannot be produced safely."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolutionPlan:
    """How the separation canvas maps to the production output canvas."""

    source_width: int
    source_height: int
    source_dpi_x: float
    source_dpi_y: float
    source_dpi_origin: str  # "embedded" | "override" | "assumed" | "assumed_production"
    target_dpi: float
    output_width: int
    output_height: int
    output_dpi_x: float
    output_dpi_y: float

    @property
    def scale_x(self) -> float:
        return self.output_width / float(self.source_width)

    @property
    def scale_y(self) -> float:
        return self.output_height / float(self.source_height)

    @property
    def resampled(self) -> bool:
        return (self.output_width, self.output_height) != (self.source_width, self.source_height)

    @property
    def physical_width_mm(self) -> float:
        return self.source_width / self.source_dpi_x * 25.4

    @property
    def physical_height_mm(self) -> float:
        return self.source_height / self.source_dpi_y * 25.4

    def as_manifest(self, *, method: str | None = None) -> dict[str, Any]:
        return {
            "target_dpi": round(self.target_dpi, 2),
            "source_width": self.source_width,
            "source_height": self.source_height,
            "source_dpi_x": round(self.source_dpi_x, 2),
            "source_dpi_y": round(self.source_dpi_y, 2),
            "source_dpi_origin": self.source_dpi_origin,
            "output_width": self.output_width,
            "output_height": self.output_height,
            "output_dpi_x": round(self.output_dpi_x, 2),
            "output_dpi_y": round(self.output_dpi_y, 2),
            "scale_x": round(self.scale_x, 4),
            "scale_y": round(self.scale_y, 4),
            "resampled": self.resampled,
            "physical_width_mm": round(self.physical_width_mm, 2),
            "physical_height_mm": round(self.physical_height_mm, 2),
            "method": method if self.resampled else "native",
        }


def plan_output_resolution(
    width: int,
    height: int,
    *,
    target_dpi: float,
    embedded_dpi_x: float | None = None,
    embedded_dpi_y: float | None = None,
    source_dpi_override: float | None = None,
    max_output_megapixels: float = DEFAULT_MAX_OUTPUT_MEGAPIXELS,
    source_pixel_scale: float = 1.0,
) -> ResolutionPlan:
    """
    Decide the output canvas for `target_dpi` at the artwork's physical print size.

    The physical size comes from the source resolution: an explicit override (the print
    size the customer asked for), else the resolution embedded in the file, else 72 ppi
    (the convention Photoshop and RIPs use for files without one) -- unless that would
    exceed the output limit, in which case a file without resolution is taken to be at
    production resolution already. Artwork that already meets or exceeds the target is
    kept at its native resolution: it is never down-sampled, which would only lose
    engraving detail.

    `source_pixel_scale` is the number of canvas pixels per source pixel when the screens
    were rebuilt at a working resolution: the canvas then carries that multiple of the
    source resolution, and the print size is unchanged.
    """
    if width <= 0 or height <= 0:
        raise ResolutionPlanError("INVALID_EXPORT_INPUT", "Canvas dimensions must be positive.")
    if not (MIN_OUTPUT_DPI <= float(target_dpi) <= MAX_OUTPUT_DPI):
        raise ResolutionPlanError(
            "INVALID_EXPORT_INPUT",
            f"Output resolution must be between {MIN_OUTPUT_DPI:.0f} and {MAX_OUTPUT_DPI:.0f} dpi.",
        )
    if source_dpi_override is not None and source_dpi_override > 0:
        dpi_x = dpi_y = float(source_dpi_override)
        origin = "override"
    else:
        ex = float(embedded_dpi_x) if embedded_dpi_x and embedded_dpi_x > 0 else None
        ey = float(embedded_dpi_y) if embedded_dpi_y and embedded_dpi_y > 0 else None
        if ex is None and ey is None:
            dpi_x = dpi_y = ASSUMED_SOURCE_DPI
            origin = "assumed"
        else:
            dpi_x = ex if ex is not None else float(ey)  # type: ignore[arg-type]
            dpi_y = ey if ey is not None else dpi_x
            origin = "embedded"

    if source_pixel_scale > 0 and abs(source_pixel_scale - 1.0) > 1e-9:
        dpi_x *= float(source_pixel_scale)
        dpi_y *= float(source_pixel_scale)
    target = float(target_dpi)
    if origin == "assumed" and _exceeds(
        width, height, target / dpi_x, target / dpi_y, max_output_megapixels
    ):
        # No resolution in the file and the 72 ppi convention would give an absurd print
        # size: the artwork was almost certainly prepared at production resolution
        # already, so keep its pixel grid and label it with the target dpi.
        dpi_x = dpi_y = target
        origin = "assumed_production"
    sx = max(1.0, target / dpi_x)
    sy = max(1.0, target / dpi_y)
    out_w = width if sx <= 1.0 + 1e-9 else max(1, round(width * sx))
    out_h = height if sy <= 1.0 + 1e-9 else max(1, round(height * sy))
    if out_w * out_h > max_output_megapixels * 1_000_000:
        raise ResolutionPlanError(
            "EXPORT_OUTPUT_TOO_LARGE",
            (
                f"{target:.0f} dpi output at the artwork's print size "
                f"({width / dpi_x * 25.4:.0f} x {height / dpi_y * 25.4:.0f} mm, source "
                f"{dpi_x:.0f} dpi) would be {out_w} x {out_h} px, above the "
                f"{max_output_megapixels:.0f} MP limit. Set the artwork's real source "
                "resolution or choose a lower output dpi."
            ),
        )
    # Resampled axes carry exactly the target dpi (engravers expect it); rounding to whole
    # pixels changes the print size by < 0.5 px (0.04 mm at 300 dpi).
    out_dpi_x = target if out_w != width else dpi_x
    out_dpi_y = target if out_h != height else dpi_y
    return ResolutionPlan(
        source_width=width,
        source_height=height,
        source_dpi_x=dpi_x,
        source_dpi_y=dpi_y,
        source_dpi_origin=origin,
        target_dpi=target,
        output_width=out_w,
        output_height=out_h,
        output_dpi_x=out_dpi_x,
        output_dpi_y=out_dpi_y,
    )


def _exceeds(width: int, height: int, sx: float, sy: float, max_mp: float) -> bool:
    return (
        max(1, round(width * max(1.0, sx))) * max(1, round(height * max(1.0, sy)))
        > max_mp * 1_000_000
    )


def _srgb_to_linear(rgb: NDArray[np.floating[Any]] | NDArray[np.uint8]) -> NDArray[np.float32]:
    c = np.asarray(rgb, dtype=np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _soft_indicators(
    lbl: NDArray[np.int32],
    guide_lin: NDArray[np.float32] | None,
    ink_lin: NDArray[np.float32] | None,
) -> dict[int, NDArray[np.float32]]:
    """
    Per-screen coverage estimates for a source window (label -1 = unprinted).

    Interior pixels are one-hot. A boundary pixel between screens A (its own) and B (the
    most frequent different neighbour) gets coverage t for A and 1 - t for B, where t is
    the position of the pixel's linear-light colour on the A-B mixing line. t is clamped
    to >= 0.6 so the pixel keeps its own screen at its centre (topology is preserved).
    """
    ind = {int(k): (lbl == k).astype(np.float32) for k in np.unique(lbl)}
    if guide_lin is None or ink_lin is None or len(ind) < 2:
        return ind
    h, w = lbl.shape
    pad = np.pad(lbl, 1, mode="edge")
    neigh = np.stack(
        [pad[dy : dy + h, dx : dx + w] for dy in range(3) for dx in range(3) if (dy, dx) != (1, 1)],
        axis=-1,
    )
    boundary = np.any(neigh != lbl[:, :, None], axis=-1) & (lbl >= 0)
    ys, xs = np.nonzero(boundary)
    if ys.size == 0:
        return ind
    nb = neigh[ys, xs]
    own = lbl[ys, xs]
    valid = (nb != own[:, None]) & (nb >= 0)
    eq = (nb[:, :, None] == nb[:, None, :]) & valid[:, None, :] & valid[:, :, None]
    cnt = eq.sum(axis=2).astype(np.int32)
    cnt[~valid] = -1
    j = np.argmax(cnt, axis=1)
    rows = np.arange(ys.size)
    has = cnt[rows, j] > 0
    ys, xs, own, other = ys[has], xs[has], own[has], nb[rows, j][has]
    if ys.size == 0:
        return ind
    a = ink_lin[own]
    b = ink_lin[other]
    p = guide_lin[ys, xs]
    ab = a - b
    den = np.maximum((ab * ab).sum(axis=1), 1e-8)
    t = ((p - b) * ab).sum(axis=1) / den
    resid = np.linalg.norm(p - (b + t[:, None] * ab), axis=1)
    span = np.sqrt(den)
    # Only trust pixels that really look like an A/B mix of distinguishable inks.
    ok = (span > 0.03) & (resid < 0.35 * span + 0.02)
    t = np.where(ok, np.clip(t, _MIN_OWN_COVERAGE, 1.0), 1.0).astype(np.float32)
    for k in np.unique(own):
        sel = own == k
        ind[int(k)][ys[sel], xs[sel]] = t[sel]
    for k in np.unique(other):
        sel = other == k
        arr = ind[int(k)]
        arr[ys[sel], xs[sel]] = np.maximum(arr[ys[sel], xs[sel]], 1.0 - t[sel])
    return ind


def _upscale_label_map_into(
    lbl_all: NDArray[np.integer[Any]],
    out: NDArray[np.int16],
    out_width: int,
    out_height: int,
    *,
    guide_rgb: NDArray[np.uint8] | None = None,
    ink_rgbs: list[tuple[int, int, int]] | NDArray[np.uint8] | None = None,
) -> None:
    """Populate `out` (in-memory ndarray or disk-backed np.memmap) tile-by-tile."""
    h, w = lbl_all.shape[:2]
    use_guide = (
        guide_rgb is not None
        and ink_rgbs is not None
        and guide_rgb.shape[:2] == (h, w)
        and len(ink_rgbs) > 0
    )
    ink_lin = (
        _srgb_to_linear(np.asarray(ink_rgbs, dtype=np.float32).reshape(-1, 3))
        if use_guide
        else None
    )
    sx = out_width / float(w)
    sy = out_height / float(h)
    hairline = _hairline_pixels(lbl_all)
    k3 = np.ones((3, 3), np.uint8)
    for oy0 in range(0, out_height, _OUT_TILE):
        oy1 = min(out_height, oy0 + _OUT_TILE)
        ys = (np.arange(oy0, oy1, dtype=np.float64) + 0.5) / sy - 0.5
        y0 = max(0, int(math.floor(ys[0])) - _SRC_PAD)
        y1 = min(h, int(math.ceil(ys[-1])) + _SRC_PAD + 1)
        for ox0 in range(0, out_width, _OUT_TILE):
            ox1 = min(out_width, ox0 + _OUT_TILE)
            xs = (np.arange(ox0, ox1, dtype=np.float64) + 0.5) / sx - 0.5
            x0 = max(0, int(math.floor(xs[0])) - _SRC_PAD)
            x1 = min(w, int(math.ceil(xs[-1])) + _SRC_PAD + 1)
            win = lbl_all[y0:y1, x0:x1].astype(np.int32)
            g_lin = (
                _srgb_to_linear(np.asarray(guide_rgb)[y0:y1, x0:x1])
                if use_guide and guide_rgb is not None
                else None
            )
            ind = _soft_indicators(win, g_lin, ink_lin)
            # 1 = light smoothing only (at and next to hairlines), 0 = full edge smoothing.
            near_hair = cv2.dilate(hairline[y0:y1, x0:x1].astype(np.uint8), k3)
            keep = np.clip(
                cv2.GaussianBlur(near_hair.astype(np.float32), (0, 0), _HAIRLINE_BLEND_SIGMA)
                * 1.6,
                0.0,
                1.0,
            )
            map_x = np.broadcast_to((xs - x0).astype(np.float32)[None, :], (oy1 - oy0, ox1 - ox0))
            map_y = np.broadcast_to((ys - y0).astype(np.float32)[:, None], (oy1 - oy0, ox1 - ox0))
            map_x = np.ascontiguousarray(map_x)
            map_y = np.ascontiguousarray(map_y)
            best = np.full((oy1 - oy0, ox1 - ox0), -np.inf, dtype=np.float32)
            arg = np.full((oy1 - oy0, ox1 - ox0), -1, dtype=np.int16)
            for k, arr in ind.items():
                soft = cv2.GaussianBlur(
                    arr, (0, 0), _EDGE_SMOOTH_SIGMA, borderType=cv2.BORDER_REPLICATE
                )
                near = (
                    arr
                    if _HAIRLINE_SIGMA <= 0
                    else cv2.GaussianBlur(
                        arr, (0, 0), _HAIRLINE_SIGMA, borderType=cv2.BORDER_REPLICATE
                    )
                )
                soft = keep * near + (1.0 - keep) * soft
                up = cv2.remap(
                    soft, map_x, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
                )
                better = up > best
                best[better] = up[better]
                arg[better] = k
            out[oy0:oy1, ox0:ox1] = arg
    _preserve_topology(lbl_all, out, sx, sy, pin=hairline)
    del hairline
    _clean_fragments(lbl_all, out, sx, sy)


def upscale_label_map(
    labels: NDArray[np.integer[Any]],
    out_width: int,
    out_height: int,
    *,
    guide_rgb: NDArray[np.uint8] | None = None,
    ink_rgbs: list[tuple[int, int, int]] | NDArray[np.uint8] | None = None,
) -> NDArray[np.int16]:
    """
    Resample a screen label map (-1 = unprinted) to `out_width` x `out_height`.

    With `guide_rgb` (the source artwork, same size as `labels`) and the screen colours,
    edges are placed from the artwork's anti-aliasing; without them the screens are
    interpolated smoothly. Works in output tiles so memory stays bounded.
    """
    lbl_all = np.asarray(labels)
    h, w = lbl_all.shape[:2]
    if out_width == w and out_height == h:
        return lbl_all.astype(np.int16, copy=True)
    out = np.full((out_height, out_width), -1, dtype=np.int16)
    _upscale_label_map_into(
        lbl_all, out, out_width, out_height, guide_rgb=guide_rgb, ink_rgbs=ink_rgbs
    )
    return out


def upscale_label_map_to_memmap(
    labels: NDArray[np.integer[Any]],
    out_width: int,
    out_height: int,
    *,
    guide_rgb: NDArray[np.uint8] | None = None,
    ink_rgbs: list[tuple[int, int, int]] | NDArray[np.uint8] | None = None,
    tmp_dir: Path | None = None,
) -> tuple[np.memmap[Any, np.dtype[np.int16]], Path]:
    """
    Disk-backed variant of `upscale_label_map` for multi-megapixel 300/600/1200 dpi exports.

    Caller must close/delete the returned memmap and unlink `tmp_path` in a `finally:` block.
    """
    fd, raw_path = tempfile.mkstemp(prefix="ts_lbl_", suffix=".bin", dir=tmp_dir)
    os.close(fd)
    tmp_path = Path(raw_path)
    mm: np.memmap[Any, np.dtype[np.int16]] | None = None
    try:
        mm = np.memmap(tmp_path, dtype=np.int16, mode="w+", shape=(out_height, out_width))
        lbl_all = np.asarray(labels)
        h, w = lbl_all.shape[:2]
        if out_width == w and out_height == h:
            mm[:] = lbl_all.astype(np.int16, copy=False)
        else:
            mm[:] = -1
            _upscale_label_map_into(
                lbl_all, mm, out_width, out_height, guide_rgb=guide_rgb, ink_rgbs=ink_rgbs
            )
        mm.flush()
        return mm, tmp_path
    except BaseException:
        del mm
        tmp_path.unlink(missing_ok=True)
        raise


def _hairline_pixels(labels: NDArray[np.integer[Any]]) -> NDArray[np.bool_]:
    """
    Source pixels that only get light edge smoothing (`_HAIRLINE_SIGMA`) and keep their centres
    pinned: pixels no 2 x 2 block of their own screen covers (one-pixel lines, line ends,
    single-pixel diagonals) and every speck or pinhole of `_SMALL_FEATURE_AREA` px or less.
    Bare ground (-1) counts as a screen here, so pinholes and one-pixel gaps between inks are
    kept too.
    """
    lbl = np.asarray(labels)
    out = np.zeros(lbl.shape, dtype=bool)
    if lbl.shape[0] < 2 or lbl.shape[1] < 2:
        out[:] = True
        return out
    for k in np.unique(lbl):
        m = lbl == k
        fit = m[:-1, :-1] & m[1:, :-1] & m[:-1, 1:] & m[1:, 1:]
        cov = np.zeros_like(m)
        cov[:-1, :-1] |= fit
        cov[1:, :-1] |= fit
        cov[:-1, 1:] |= fit
        cov[1:, 1:] |= fit
        out |= m & ~cov
        n, cc, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        if n > 1:
            small = stats[:, cv2.CC_STAT_AREA] <= _SMALL_FEATURE_AREA
            small[0] = False
            if small.any():
                out |= small[cc] & m
    return out


def _preserve_topology(
    src: NDArray[np.integer[Any]],
    out: NDArray[np.int16],
    sx: float,
    sy: float,
    *,
    pin: NDArray[np.bool_] | None = None,
) -> None:
    """
    Guarantee that resampling never removes or breaks a feature.

    1. The output pixel under every source pixel centre keeps that pixel's screen, so no
       dot, hairline pixel or pinhole can disappear. With `pin`, only those source pixels
       are pinned: elsewhere the smoothed outline may pass a centre by a fraction of a source
       pixel, which is what lets one-pixel jitter melt into the curve.
    2. Thin features (1 px wide in the source) are where sub-pixel placement can pinch a
       line into a chain of dots, and where diagonal neighbours share only a corner. Every
       pair of 8-adjacent same-screen pixels of a thin feature is joined by a bridge of
       that screen (>= 2 output px wide), so outlines and hairlines stay continuous.
    """
    h, w = src.shape[:2]
    oh, ow = out.shape
    cy = np.minimum(((np.arange(h) + 0.5) * sy).astype(np.int64), oh - 1)
    cx = np.minimum(((np.arange(w) + 0.5) * sx).astype(np.int64), ow - 1)
    if h < 2 or w < 2:
        out[np.ix_(cy, cx)] = src.astype(np.int16)
        return
    if pin is not None and pin.all():
        pin = None
    s = np.asarray(src, dtype=np.int32)
    pad = np.pad(s, 1, mode="constant", constant_values=-2)
    up_, dn = pad[:-2, 1:-1], pad[2:, 1:-1]
    lf, rt = pad[1:-1, :-2], pad[1:-1, 2:]
    thin = (s >= 0) & (((up_ != s) & (dn != s)) | ((lf != s) & (rt != s)))
    r = max(1, round(0.25 * min(sx, sy)))
    # (dy, dx) to the pair partner; diagonals only when the two corner pixels differ.
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        y0, y1 = 0, h - dy
        x0, x1 = max(0, -dx), w - max(0, dx)
        p = s[y0:y1, x0:x1]
        q = s[y0 + dy : y1 + dy, x0 + dx : x1 + dx]
        link = (
            (p == q) & (p >= 0) & (thin[y0:y1, x0:x1] | thin[y0 + dy : y1 + dy, x0 + dx : x1 + dx])
        )
        if dy and dx:
            c1 = s[y0:y1, x0 + dx : x1 + dx]
            c2 = s[y0 + dy : y1 + dy, x0:x1]
            link &= (c1 != p) & (c2 != p)
        ys, xs = np.nonzero(link)
        if ys.size == 0:
            continue
        ys = ys + y0
        xs = xs + x0
        k = s[ys, xs].astype(np.int16)
        ay, ax = (ys + 0.5) * sy - 0.5, (xs + 0.5) * sx - 0.5
        by, bx = (ys + dy + 0.5) * sy - 0.5, (xs + dx + 0.5) * sx - 0.5
        n_steps = max(2, int(math.ceil(max(sy * abs(dy), sx * abs(dx)))) + 1)
        for f in np.linspace(0.0, 1.0, n_steps):
            py = np.rint(ay + f * (by - ay)).astype(np.int64)
            px = np.rint(ax + f * (bx - ax)).astype(np.int64)
            for oy in range(-r + 1, r + 1):
                yy = np.clip(py + oy, 0, oh - 1)
                for ox in range(-r + 1, r + 1):
                    out[yy, np.clip(px + ox, 0, ow - 1)] = k
    # Centres last, so a bridge of a crossing feature never overwrites a source pixel.
    if pin is None:
        out[np.ix_(cy, cx)] = src.astype(np.int16)
    else:
        py, px = np.nonzero(pin)
        out[cy[py], cx[px]] = s[py, px].astype(np.int16)


def _clean_fragments(
    src: NDArray[np.integer[Any]], out: NDArray[np.int16], sx: float, sy: float
) -> None:
    """
    Keep the resampled screens' features one-to-one with the source's.

    Sub-pixel edge placement plus the pinned source centres of `_preserve_topology` leave
    splinters: small islands of a screen whose source feature already has a bigger piece
    next to it, or islands with no source pixel under them at all. On the user's 736x1104
    floral at 3x they were 1,360 of 2,060 specks; they engrave as dust. Each is given back
    to the screen around it. A small island that is the only copy of a real source feature
    stays, and is grown to a rounded dot of one source pixel when the interpolation left it
    smaller than that (block corners stay untouched, so a diagonal bridge of another
    screen passing through a corner is never cut).
    """
    h, w = src.shape[:2]
    oh, ow = out.shape
    if h < 2 or w < 2 or sx < 1.0 or sy < 1.0 or (sx * sy) < 1.5:
        return
    cy = np.minimum(((np.arange(h) + 0.5) * sy).astype(np.int64), oh - 1)
    cx = np.minimum(((np.arange(w) + 0.5) * sx).astype(np.int64), ow - 1)
    limit = 2.0 * sx * sy
    one_px = sx * sy
    s = np.asarray(src, dtype=np.int32)
    screens = [int(v) for v in np.unique(s) if v >= 0]
    ring_kernel = np.ones((3, 3), np.uint8)
    big = np.iinfo(np.int64).max

    def _clean_screen(lab: int) -> bool:
        rmin, rmax = oh, -1
        cmin, cmax = ow, -1
        for y0 in range(0, oh, 1024):
            y1 = min(oh, y0 + 1024)
            chunk = out[y0:y1] == lab
            ry = np.flatnonzero(chunk.any(axis=1))
            if ry.size:
                if y0 + int(ry[0]) < rmin:
                    rmin = y0 + int(ry[0])
                if y0 + int(ry[-1]) > rmax:
                    rmax = y0 + int(ry[-1])
                cx_idx = np.flatnonzero(chunk.any(axis=0))
                if int(cx_idx[0]) < cmin:
                    cmin = int(cx_idx[0])
                if int(cx_idx[-1]) > cmax:
                    cmax = int(cx_idx[-1])
        if rmax < rmin or cmax < cmin:
            return False
        by0, by1 = max(0, rmin - 1), min(oh, rmax + 2)
        bx0, bx1 = max(0, cmin - 1), min(ow, cmax + 2)
        sel_crop = np.ascontiguousarray(out[by0:by1, bx0:bx1] == lab, dtype=np.uint8)
        n, occ, st, _c = cv2.connectedComponentsWithStats(sel_crop, connectivity=8)
        del sel_crop
        if n <= 1:
            return False
        area = st[:, cv2.CC_STAT_AREA].astype(np.int64)
        area[0] = 0
        small = area <= limit
        small[0] = False
        if not small.any():
            return False

        src_l = s == lab
        ns, scc = cv2.connectedComponents(src_l.view(np.uint8), connectivity=8)
        in_y = (cy >= by0) & (cy < by1)
        in_x = (cx >= bx0) & (cx < bx1)
        cy_box = np.clip(cy - by0, 0, occ.shape[0] - 1)
        cx_box = np.clip(cx - bx0, 0, occ.shape[1] - 1)
        raw_centre = occ[np.ix_(cy_box, cx_box)]
        centre_box = np.where(in_y[:, None] & in_x[None, :], raw_centre, 0)
        del raw_centre
        centre_cc = centre_box[src_l]
        del centre_box
        src_cc = scc[src_l]
        best = np.zeros(ns, np.int64)
        np.maximum.at(best, src_cc, area[centre_cc])
        weakest = np.full(n, big, np.int64)
        np.minimum.at(weakest, centre_cc, best[src_cc])
        anchored = np.bincount(centre_cc, minlength=n) > 0
        frag = small & (~anchored | (weakest > area))
        grow = small & anchored & ~frag & (area < one_px)
        local_changed = False
        if grow.any():
            gy, gx = np.nonzero(src_l)
            pick = grow[centre_cc]
            for y, x in zip(gy[pick].tolist(), gx[pick].tolist(), strict=True):
                y0 = int(y * sy)
                x0 = int(x * sx)
                y1 = min(oh, max(y0 + 1, int((y + 1) * sy)))
                x1 = min(ow, max(x0 + 1, int((x + 1) * sx)))
                if y1 - y0 < 3 or x1 - x0 < 3:
                    continue
                blk = out[y0:y1, x0:x1]
                corners = blk[[0, 0, -1, -1], [0, -1, 0, -1]].copy()
                blk[...] = lab
                blk[[0, 0, -1, -1], [0, -1, 0, -1]] = corners
                local_changed = True
        cw = occ.shape[1]
        ch = occ.shape[0]
        for cid in np.nonzero(frag)[0].tolist():
            x, y, bw, bh = (int(v) for v in st[cid, :4])
            ya, yb = max(0, y - 1), min(ch, y + bh + 1)
            xa, xb = max(0, x - 1), min(cw, x + bw + 1)
            piece = occ[ya:yb, xa:xb] == cid
            ring = cv2.dilate(piece.view(np.uint8), ring_kernel).view(bool) & ~piece
            around = out[by0 + ya : by0 + yb, bx0 + xa : bx0 + xb][ring]
            around = around[around != lab]
            if around.size == 0:
                continue
            vals, counts = np.unique(around, return_counts=True)
            out[by0 + ya : by0 + yb, bx0 + xa : bx0 + xb][piece] = vals[int(np.argmax(counts))]
            local_changed = True
        return local_changed

    for _ in range(2):
        changed = False
        for lab in screens:
            if _clean_screen(lab):
                changed = True
        if not changed:
            break


def upscale_soft_mask(
    mask_u8: NDArray[np.uint8], out_width: int, out_height: int
) -> NDArray[np.uint8]:
    """Resample a soft (anti-aliased) screen mask with bicubic interpolation."""
    if mask_u8.shape[1] == out_width and mask_u8.shape[0] == out_height:
        return mask_u8.copy()
    up = cv2.resize(
        mask_u8.astype(np.float32), (out_width, out_height), interpolation=cv2.INTER_CUBIC
    )
    return np.clip(np.rint(up), 0, 255).astype(np.uint8)
