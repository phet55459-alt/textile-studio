"""
Rotary-screen production helpers: trapping, 1-bit screen encoding and repeat checks.

These are pure functions over aligned plate masks (`uint8`, 255 = ink). They are used by the
export adapters (1-bit TIFF screens, trapped plates) and by preflight (repeat seams, screen
circumference fit). Nothing here changes the saved separation: trapping is applied to the
deliverables only, so the knock-out separation stays editable.
"""

from __future__ import annotations

import gc
import io
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray
from PIL import Image

TiffCompression = Literal["group4", "lzw", "none"]
TiffPolarity = Literal["ink_black", "ink_white"]
RepeatMode = Literal["straight", "half_drop", "none"]

# Standard rotary nickel-screen circumferences (mm) offered by the main screen suppliers.
STANDARD_SCREEN_CIRCUMFERENCES_MM: tuple[float, ...] = (
    640.0,
    725.0,
    819.0,
    914.0,
    1018.0,
    1222.0,
)

_PIL_TIFF_COMPRESSION: dict[str, str | None] = {
    "group4": "group4",
    "lzw": "tiff_lzw",
    "none": None,
}
_VIPS_TIFF_COMPRESSION: dict[str, str] = {
    "group4": "ccittfax4",
    "lzw": "lzw",
    "none": "none",
}


def encode_1bit_tiff_to_file(
    mask_u8: NDArray[np.uint8] | np.memmap[Any, np.dtype[np.uint8]],
    out_path: Path,
    *,
    dpi_x: float | None,
    dpi_y: float | None,
    compression: TiffCompression = "group4",
    polarity: TiffPolarity = "ink_black",
    threshold: int = 128,
    bigtiff: bool | None = None,
) -> Path:
    """
    Stream a 1-bit rotary engraving TIFF directly to disk via libvips (supports BigTIFF).

    Uses strip-wise binarization into a temporary raw buffer when the canvas exceeds 16 MP so
    600 / 1200 dpi screens remain well under 250 MB working RAM.
    """
    arr = np.asarray(mask_u8) if mask_u8.size <= 16_000_000 else mask_u8
    h, w = int(arr.shape[0]), int(arr.shape[1])
    use_bigtiff = (w * h > 200_000_000) if bigtiff is None else bool(bigtiff)
    save_kwargs: dict[str, object] = {
        "compression": _VIPS_TIFF_COMPRESSION[compression],
        "bitdepth": 1,
        "bigtiff": use_bigtiff,
    }
    if dpi_x is not None and dpi_y is not None and dpi_x > 0 and dpi_y > 0:
        save_kwargs["resunit"] = "inch"
        save_kwargs["xres"] = float(dpi_x) / 25.4
        save_kwargs["yres"] = float(dpi_y) / 25.4

    if h * w <= 16_000_000:
        ink = arr >= threshold
        paper_white = (~ink if polarity == "ink_black" else ink).astype(np.uint8) * np.uint8(255)
        contig = np.ascontiguousarray(paper_white)
        vimg = pyvips.Image.new_from_memory(contig.data, w, h, 1, "uchar")
        vimg.tiffsave(str(out_path), **save_kwargs)
        del vimg, contig, paper_white, ink
        return out_path

    fd, raw_name = tempfile.mkstemp(prefix="ts_tif1_", suffix=".raw")
    os.close(fd)
    raw_path = Path(raw_name)
    try:
        strip_h = max(64, min(512, 4_000_000 // max(1, w)))
        with raw_path.open("wb") as fh:
            for y0 in range(0, h, strip_h):
                y1 = min(h, y0 + strip_h)
                ink = arr[y0:y1] >= threshold
                bw = (~ink if polarity == "ink_black" else ink).astype(np.uint8) * np.uint8(255)
                fh.write(bw.tobytes())
        prev_cache = pyvips.cache_get_max()
        pyvips.cache_set_max(0)
        try:
            vimg = pyvips.Image.rawload(str(raw_path), w, h, 1, access="sequential")
            try:
                vimg.tiffsave(str(out_path), **save_kwargs)
            finally:
                vimg.invalidate()
                del vimg
                gc.collect()
        finally:
            pyvips.cache_set_max(prev_cache)
        return out_path
    finally:
        raw_path.unlink(missing_ok=True)


def _lightness(rgb: tuple[int, int, int]) -> float:
    """CIE L* of an sRGB colour (D65)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    y = float(0.2126729 * lin[0] + 0.7151522 * lin[1] + 0.0721750 * lin[2])
    return 116.0 * y ** (1.0 / 3.0) - 16.0 if y > 216.0 / 24389.0 else y * 24389.0 / 27.0


def trap_order(rgbs: Sequence[tuple[int, int, int]]) -> list[int]:
    """Indices of screens from darkest to lightest (ties keep palette order)."""
    lum = [_lightness(c) for c in rgbs]
    return sorted(range(len(rgbs)), key=lambda i: (lum[i], i))


def apply_trapping(
    masks: Sequence[NDArray[np.uint8]] | None,
    rgbs: Sequence[tuple[int, int, int]],
    trap_px: int,
    *,
    load_mask: Callable[[int], NDArray[np.uint8]] | None = None,
    store_mask: Callable[[int, NDArray[np.uint8]], None] | None = None,
    min_lightness_gap: float = 2.0,
) -> list[NDArray[np.uint8]] | None:
    """
    Spread every lighter ink `trap_px` pixels under its darker neighbours.

    Rotary screens never register perfectly; without overlap a hairline of bare fabric
    shows wherever two colours meet. The industry convention is that the lighter colour
    spreads under the darker one (the darker ink hides the overlap), while the darker
    screen keeps its exact shape. Inks closer than `min_lightness_gap` L* do not trap into
    each other (neither hides the other). Background / unprinted areas never grow.

    Works either on in-memory masks, or streaming via `load_mask`/`store_mask` so only
    two full-size arrays are alive at a time (large repeats at engraving resolution).
    """
    k = len(rgbs)
    if k == 0:
        return [] if masks is not None else None
    if masks is None and (load_mask is None or store_mask is None):
        raise ValueError("apply_trapping needs either masks or load_mask + store_mask.")

    def _get(i: int) -> NDArray[np.uint8]:
        if masks is not None:
            return masks[i]
        assert load_mask is not None
        return load_mask(i)

    out: list[NDArray[np.uint8]] = [m.copy() for m in masks] if masks is not None else []
    if trap_px <= 0 or k < 2:
        return out if masks is not None else None

    r = int(trap_px)
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    lum = [_lightness(c) for c in rgbs]
    order = trap_order(rgbs)

    darker_union: NDArray[np.bool_] | None = None
    # Screens not yet dark enough (relative to the current one) to be trap targets.
    pending: list[tuple[float, NDArray[np.bool_]]] = []
    for idx in order:
        li = lum[idx]
        still: list[tuple[float, NDArray[np.bool_]]] = []
        for lj, mj in pending:
            if lj <= li - min_lightness_gap:
                darker_union = mj if darker_union is None else (darker_union | mj)
            else:
                still.append((lj, mj))
        pending = still
        cur = _get(idx)
        ink = cur > 127
        if darker_union is not None and np.any(ink):
            grow = (cv2.dilate(ink.astype(np.uint8), kern) > 0) & darker_union & ~ink
            if np.any(grow):
                cur = cur.copy()
                cur[grow] = 255
        if masks is not None:
            out[idx] = cur
        else:
            assert store_mask is not None
            store_mask(idx, cur)
        pending.append((li, ink))
    return out if masks is not None else None


def encode_1bit_tiff(
    mask_u8: NDArray[np.uint8],
    *,
    dpi_x: float | None,
    dpi_y: float | None,
    compression: TiffCompression = "group4",
    polarity: TiffPolarity = "ink_black",
    threshold: int = 128,
) -> bytes:
    """
    Encode one screen as a 1-bit TIFF (the input format of laser / wax / inkjet engravers).

    `ink_black` writes printing areas black on white (positive film convention);
    `ink_white` writes the inverse for engravers that expect it.
    """
    ink = np.asarray(mask_u8) >= threshold
    paper_white = ~ink if polarity == "ink_black" else ink
    img = Image.fromarray(paper_white.astype(np.uint8) * np.uint8(255)).convert("1")
    buf = io.BytesIO()
    kwargs: dict[str, object] = {}
    if dpi_x is not None and dpi_y is not None and dpi_x > 0 and dpi_y > 0:
        kwargs["dpi"] = (float(dpi_x), float(dpi_y))
    comp = _PIL_TIFF_COMPRESSION[compression]
    if comp is not None:
        kwargs["compression"] = comp
    try:
        img.save(buf, format="TIFF", **kwargs)
    finally:
        img.close()
    return buf.getvalue()


# ----------------------------------------------------------------------------------------
# Repeat seam analysis
# ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RepeatSeamReport:
    """How well the artwork tiles with itself as a repeat."""

    detected_mode: RepeatMode
    horizontal_mismatch: float  # fraction of left/right edge pixels on different screens
    half_drop_mismatch: float  # same, with the right neighbour dropped by half the height
    vertical_mismatch: float  # fraction of top/bottom edge pixels on different screens
    baseline_mismatch: float  # typical neighbour disagreement inside the artwork
    tolerance: float


def labels_from_plate_masks(masks: Sequence[NDArray[np.uint8]]) -> NDArray[np.int16]:
    """Screen index per pixel (-1 = unprinted); later screens win where masks overlap."""
    if not masks:
        return np.zeros((0, 0), dtype=np.int16)
    h, w = masks[0].shape[:2]
    lbl = np.full((h, w), -1, dtype=np.int16)
    for i, m in enumerate(masks):
        lbl[np.asarray(m) > 127] = i
    return lbl


def analyze_repeat_seams(labels: NDArray[np.int16]) -> RepeatSeamReport:
    """
    Compare the artwork's opposite edges as they would meet when tiled.

    A pixel on the left edge of a straight repeat sits next to the right edge of the same
    row; in a half-drop the right-hand tile is shifted down by half the height. A seam is
    accepted when edge disagreement is close to the disagreement between any two adjacent
    columns/rows inside the design (so busy designs are not penalised).
    """
    h, w = labels.shape[:2]
    if h < 8 or w < 8:
        return RepeatSeamReport("none", 1.0, 1.0, 1.0, 0.0, 0.0)
    left = labels[:, 0]
    right = labels[:, -1]
    top = labels[0, :]
    bottom = labels[-1, :]
    horiz = float(np.mean(left != right))
    half = float(np.mean(right != np.roll(left, h // 2)))
    vert = float(np.mean(top != bottom))
    base_h = float(np.mean(labels[:, 1:] != labels[:, :-1]))
    base_v = float(np.mean(labels[1:, :] != labels[:-1, :]))
    baseline = max(base_h, base_v)
    tol = max(0.03, 2.5 * baseline + 0.01)
    v_ok = vert <= tol
    if v_ok and horiz <= tol and horiz <= half:
        mode: RepeatMode = "straight"
    elif v_ok and half <= tol:
        mode = "half_drop"
    else:
        mode = "none"
    return RepeatSeamReport(
        detected_mode=mode,
        horizontal_mismatch=round(horiz, 4),
        half_drop_mismatch=round(half, 4),
        vertical_mismatch=round(vert, 4),
        baseline_mismatch=round(baseline, 4),
        tolerance=round(tol, 4),
    )


@dataclass(frozen=True)
class CircumferenceFit:
    repeat_height_mm: float
    circumference_mm: float
    repeats_per_screen: int
    error_mm: float  # accumulated mismatch over one screen revolution
    fits: bool


def screen_circumference_fit(
    height_px: int,
    dpi_y: float,
    circumference_mm: float,
    *,
    tolerance_mm: float = 0.5,
) -> CircumferenceFit:
    """
    Does the vertical repeat divide the screen circumference into whole repeats?

    A rotary screen prints its circumference once per revolution, so the design's vertical
    repeat must be circumference / n. Any remainder appears as a visible seam every
    revolution.
    """
    rep_mm = float(height_px) / float(dpi_y) * 25.4
    n = max(1, round(circumference_mm / rep_mm)) if rep_mm > 0 else 1
    err = abs(circumference_mm - n * rep_mm)
    return CircumferenceFit(
        repeat_height_mm=round(rep_mm, 3),
        circumference_mm=float(circumference_mm),
        repeats_per_screen=int(n),
        error_mm=round(err, 3),
        fits=err <= tolerance_mm and rep_mm <= circumference_mm + tolerance_mm,
    )
