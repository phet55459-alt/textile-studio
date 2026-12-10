"""Pure deterministic separation mask editor, region analyzer, and snapshot replay engine."""

import hashlib
import io
import json
import math
import zipfile
from dataclasses import dataclass, replace
from typing import Any, Literal

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from numpy.typing import NDArray

from engines.separation.engine import (
    SeparationEngineError,
    _decode_mask_png_array,
    decode_plate_mask_alpha_png,
)

DEFAULT_MAX_BRUSH_SIZE_PX = 128
DEFAULT_MAX_MORPH_RADIUS_PX = 5
MAX_STROKE_POINTS = 4096
MIN_SMOOTH_STRENGTH = 0.3
MAX_SMOOTH_STRENGTH = 12.0  # Strong (2.5 artwork px) on screens rebuilt at 4x
_SMOOTH_TILE = 1024

FillMode = Literal["add", "erase"]
SplitMode = Literal["region", "stray_islands"]
MorphologyOperation = Literal["dilate", "erode", "open", "close"]


@dataclass(frozen=True)
class EditablePlateState:
    """In-memory representation of one plate and its aligned binary mask asset."""

    plate_id: str
    palette_entry_id: str | None
    name: str
    colour_hex: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    is_visible: bool
    sort_order: int
    swatch_metadata_json: dict[str, Any]
    mask_png_bytes: bytes


@dataclass(frozen=True)
class ConnectedRegionInfo:
    """Result of connected-component inspection on an aligned binary plate mask."""

    matched: bool
    seed_x: int
    seed_y: int
    connectivity: Literal[4, 8]
    pixel_count: int
    bbox_x: int
    bbox_y: int
    bbox_width: int
    bbox_height: int
    overlay_png_bytes: bytes | None
    reason: str | None = None


def _encode_alpha_mask_png(mask_u8: NDArray[np.uint8]) -> tuple[bytes, int, float, str]:
    """Encode an `'L'` (`0..255`) uint8 alpha mask PNG cleanly while preserving soft edges."""
    h, w = int(mask_u8.shape[0]), int(mask_u8.shape[1])
    vimg = pyvips.Image.new_from_memory(mask_u8.tobytes(), w, h, 1, "uchar")
    png_bytes = bytes(vimg.write_to_buffer(".png", compression=6))
    pixel_count = int(np.count_nonzero(mask_u8 > 0))
    total = max(1, w * h)
    coverage = round((pixel_count / total) * 100.0, 4)
    checksum = hashlib.sha256(png_bytes).hexdigest()
    return png_bytes, pixel_count, coverage, checksum


def _encode_binary_mask_png(mask: NDArray[np.bool_]) -> tuple[bytes, int, float, str]:
    """Encode a boolean plate array to a crisp binary `'L'` (`0`/`255`) PNG cleanly."""
    u8 = np.where(mask, np.uint8(255), np.uint8(0))
    return _encode_alpha_mask_png(u8)


def _validate_point_in_bounds(
    x: float,
    y: float,
    *,
    canvas_width: int,
    canvas_height: int,
    allow_margin: int = 0,
) -> tuple[int, int]:
    """Validate finite image-space coordinates and clamp within canvas boundaries."""
    fx, fy = float(x), float(y)
    if not (math.isfinite(fx) and math.isfinite(fy)):
        raise SeparationEngineError(
            code="INVALID_COORDINATES",
            message="Canvas coordinates must be finite numbers.",
        )
    if (
        fx < -allow_margin
        or fy < -allow_margin
        or fx >= (canvas_width + allow_margin)
        or fy >= (canvas_height + allow_margin)
    ):
        raise SeparationEngineError(
            code="COORDINATES_OUT_OF_BOUNDS",
            message=(
                f"Coordinates ({fx:.1f}, {fy:.1f}) lie outside the "
                f"{canvas_width}x{canvas_height} canvas."
            ),
        )
    ix = min(canvas_width - 1, max(0, round(fx)))
    iy = min(canvas_height - 1, max(0, round(fy)))
    return ix, iy


def parse_hex_to_rgb(hex_value: str) -> tuple[str, int, int, int]:
    """Normalize `#RRGGBB` string into uppercase hex plus integer RGB channels."""
    cleaned = hex_value.strip().upper()
    if len(cleaned) != 7 or not cleaned.startswith("#"):
        raise SeparationEngineError(
            code="INVALID_HEX_COLOUR",
            message=f"Invalid hex colour '{hex_value}'. Expected #RRGGBB.",
        )
    try:
        r = int(cleaned[1:3], 16)
        g = int(cleaned[3:5], 16)
        b = int(cleaned[5:7], 16)
    except ValueError as exc:
        raise SeparationEngineError(
            code="INVALID_HEX_COLOUR",
            message=f"Invalid hex colour '{hex_value}'. Expected #RRGGBB.",
        ) from exc
    return cleaned, r, g, b


def _parse_connectivity(connectivity: int) -> Literal[4, 8]:
    if connectivity not in (4, 8):
        raise SeparationEngineError(
            code="INVALID_CONNECTIVITY",
            message="Region connectivity must be 4 or 8.",
        )
    return 4 if connectivity == 4 else 8


def apply_brush_stroke_on_mask(
    mask_png_bytes: bytes,
    *,
    canvas_width: int,
    canvas_height: int,
    points: list[list[float]] | list[tuple[float, float]],
    size_px: int,
    paint_value: Literal[0, 255],
    max_brush_size_px: int = DEFAULT_MAX_BRUSH_SIZE_PX,
) -> tuple[bytes, int, float, str, int]:
    """
    Paint or erase a binary polyline stroke onto a single aligned mask PNG.

    Uses crisp non-anti-aliased `LINE_8` rasterization so mask output stays strictly `0` or `255`.
    """
    if size_px < 1 or size_px > max_brush_size_px:
        raise SeparationEngineError(
            code="INVALID_BRUSH_SIZE",
            message=f"Brush size must be between 1 and {max_brush_size_px} px.",
        )
    if not points:
        raise SeparationEngineError(
            code="EMPTY_STROKE",
            message="Stroke must include at least one coordinate point.",
        )
    if len(points) > MAX_STROKE_POINTS:
        raise SeparationEngineError(
            code="STROKE_TOO_LONG",
            message=f"Single stroke exceeds maximum {MAX_STROKE_POINTS} vertices.",
        )

    orig_u8 = decode_plate_mask_alpha_png(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    validated_pts = [
        _validate_point_in_bounds(
            pt[0],
            pt[1],
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            allow_margin=size_px,
        )
        for pt in points
        if len(pt) >= 2
    ]
    if len(validated_pts) != len(points):
        raise SeparationEngineError(
            code="INVALID_COORDINATES",
            message="Each stroke vertex must provide [x, y] coordinates.",
        )

    canvas_u8 = orig_u8.copy()
    draw_val = int(paint_value)
    if size_px == 1:
        for i, (x0, y0) in enumerate(validated_pts):
            if i == 0:
                canvas_u8[y0, x0] = np.uint8(draw_val)
            else:
                px, py = validated_pts[i - 1]
                cv2.line(
                    canvas_u8,
                    (px, py),
                    (x0, y0),
                    color=draw_val,
                    thickness=1,
                    lineType=cv2.LINE_8,
                )
    else:
        radius = max(1, size_px // 2)
        for i, (x0, y0) in enumerate(validated_pts):
            cv2.circle(
                canvas_u8,
                (x0, y0),
                radius=radius,
                color=draw_val,
                thickness=-1,
                lineType=cv2.LINE_8,
            )
            if i > 0:
                px, py = validated_pts[i - 1]
                cv2.line(
                    canvas_u8,
                    (px, py),
                    (x0, y0),
                    color=draw_val,
                    thickness=max(1, radius * 2),
                    lineType=cv2.LINE_8,
                )

    changed = int(np.count_nonzero(canvas_u8 != orig_u8))
    png_bytes, count, coverage, checksum = _encode_alpha_mask_png(canvas_u8)
    return png_bytes, count, coverage, checksum, changed


MAX_CLEANUP_AREA_PX = 10_000


def _validated_vertices(
    points: list[list[float]] | list[tuple[float, float]],
    *,
    canvas_width: int,
    canvas_height: int,
    allow_margin: int,
    min_points: int,
    what: str,
) -> list[tuple[int, int]]:
    if len(points) < min_points:
        raise SeparationEngineError(
            code="EMPTY_STROKE" if min_points <= 1 else "POLYGON_TOO_SMALL",
            message=(
                "Stroke must include at least one coordinate point."
                if min_points <= 1
                else f"A {what} needs at least {min_points} points."
            ),
        )
    if len(points) > MAX_STROKE_POINTS:
        raise SeparationEngineError(
            code="STROKE_TOO_LONG",
            message=f"Single {what} exceeds maximum {MAX_STROKE_POINTS} vertices.",
        )
    out = [
        _validate_point_in_bounds(
            pt[0],
            pt[1],
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            allow_margin=allow_margin,
        )
        for pt in points
        if isinstance(pt, (list, tuple)) and len(pt) >= 2
    ]
    if len(out) != len(points):
        raise SeparationEngineError(
            code="INVALID_COORDINATES",
            message=f"Each {what} vertex must provide [x, y] coordinates.",
        )
    return out


def rasterize_stroke(
    points: list[list[float]] | list[tuple[float, float]],
    *,
    size_px: int,
    canvas_width: int,
    canvas_height: int,
    max_brush_size_px: int = DEFAULT_MAX_BRUSH_SIZE_PX,
) -> NDArray[np.bool_]:
    """Footprint of a round brush stroke (crisp `LINE_8`, no anti-aliasing)."""
    if size_px < 1 or size_px > max_brush_size_px:
        raise SeparationEngineError(
            code="INVALID_BRUSH_SIZE",
            message=f"Brush size must be between 1 and {max_brush_size_px} px.",
        )
    pts = _validated_vertices(
        points,
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        allow_margin=size_px,
        min_points=1,
        what="stroke",
    )
    canvas = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    if size_px == 1:
        for i, (x0, y0) in enumerate(pts):
            if i == 0:
                canvas[y0, x0] = 1
            else:
                cv2.line(canvas, pts[i - 1], (x0, y0), color=1, thickness=1, lineType=cv2.LINE_8)
    else:
        radius = max(1, size_px // 2)
        for i, (x0, y0) in enumerate(pts):
            cv2.circle(canvas, (x0, y0), radius=radius, color=1, thickness=-1, lineType=cv2.LINE_8)
            if i > 0:
                cv2.line(
                    canvas,
                    pts[i - 1],
                    (x0, y0),
                    color=1,
                    thickness=max(1, radius * 2),
                    lineType=cv2.LINE_8,
                )
    return canvas > 0


def rasterize_polygon(
    points: list[list[float]] | list[tuple[float, float]],
    *,
    canvas_width: int,
    canvas_height: int,
) -> NDArray[np.bool_]:
    """Filled (lasso / polygon) area, edges included, crisp `LINE_8`."""
    pts = _validated_vertices(
        points,
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        allow_margin=4,
        min_points=3,
        what="lasso",
    )
    canvas = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    poly = np.asarray(pts, dtype=np.int32).reshape(-1, 1, 2)
    cv2.fillPoly(canvas, [poly], color=1, lineType=cv2.LINE_8)
    cv2.polylines(canvas, [poly], isClosed=True, color=1, thickness=1, lineType=cv2.LINE_8)
    return canvas > 0


def _is_locked(plate: EditablePlateState) -> bool:
    return bool((plate.swatch_metadata_json or {}).get("locked", False))


def _decode(plate: EditablePlateState, w: int, h: int) -> NDArray[np.uint8]:
    return decode_plate_mask_alpha_png(plate.mask_png_bytes, expected_width=w, expected_height=h)


def _store_mask(plate: EditablePlateState, mask_u8: NDArray[np.uint8]) -> EditablePlateState:
    png, cnt, cov, sha = _encode_alpha_mask_png(np.ascontiguousarray(mask_u8))
    return _with_updated_stats(
        plate, mask_png_bytes=png, pixel_count=cnt, coverage_percent=cov, checksum=sha
    )


def apply_exclusive_footprint(
    states: list[EditablePlateState],
    target_idx: int,
    footprint: NDArray[np.bool_],
    *,
    canvas_width: int,
    canvas_height: int,
    add: bool,
    only_over: int | None = None,
) -> tuple[list[EditablePlateState], int, list[str]]:
    """
    Paint (`add`) or clear a footprint on one screen, rotary style.

    Painting gives the footprint to the target screen *and* clears it from every other
    screen, so no pixel is ever engraved twice. Pixels owned by a locked screen are left
    alone. Clearing only removes the target screen's ink (the pixel becomes bare ground).
    `only_over` (painting only) limits the footprint to pixels of one screen (its index) or
    to bare ground (-1), so a fix never touches any other ink.
    Untouched screens keep their exact PNG bytes. Returns (states, changed px, affected ids).
    """
    w, h = canvas_width, canvas_height
    out = list(states)
    target = out[target_idx]
    if _is_locked(target):
        raise SeparationEngineError(
            code="PLATE_LOCKED",
            message=f"'{target.name}' is locked. Unlock it to edit its pixels.",
        )
    ys, xs = np.nonzero(footprint)
    if ys.size == 0:
        return out, 0, []
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    fp = footprint[y0:y1, x0:x1]
    decoded: dict[int, NDArray[np.uint8]] = {}
    if add:
        protected = np.zeros_like(fp)
        for i, plate in enumerate(out):
            if i == target_idx or not _is_locked(plate):
                continue
            m = _decode(plate, w, h)
            protected |= m[y0:y1, x0:x1] > 0
        eff = fp & ~protected
        if only_over is not None:
            eff &= _owned_by(out, only_over, (y0, y1, x0, x1), w, h)
    else:
        eff = fp
    affected: list[str] = []
    changed_px = np.zeros_like(fp)
    t_mask = _decode(target, w, h)
    t_crop = t_mask[y0:y1, x0:x1]
    new_val = np.uint8(255 if add else 0)
    t_changed = eff & (t_crop != new_val)
    if np.any(t_changed):
        t_crop[eff] = new_val
        decoded[target_idx] = t_mask
        changed_px |= t_changed
    if add:
        for i, plate in enumerate(out):
            if i == target_idx or _is_locked(plate):
                continue
            m = _decode(plate, w, h)
            crop = m[y0:y1, x0:x1]
            hit = eff & (crop > 0)
            if np.any(hit):
                crop[hit] = 0
                decoded[i] = m
                changed_px |= hit
    for i, m in decoded.items():
        out[i] = _store_mask(out[i], m)
        affected.append(out[i].plate_id)
    return out, int(np.count_nonzero(changed_px)), affected


def _owned_by(
    states: list[EditablePlateState],
    owner: int,
    box: tuple[int, int, int, int],
    w: int,
    h: int,
) -> NDArray[np.bool_]:
    """Pixels of `box` printed by screen `owner`, or by no screen at all when `owner` is -1."""
    y0, y1, x0, x1 = box
    if owner >= 0:
        return _decode(states[owner], w, h)[y0:y1, x0:x1] > 0
    inked = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    for plate in states:
        inked |= _decode(plate, w, h)[y0:y1, x0:x1] > 0
    return ~inked


def resolve_only_over(
    states: list[EditablePlateState], parameters: dict[str, Any], target_idx: int
) -> int | None:
    """`only_over_plate_id` -> screen index, -1 for bare ground ("ground"), None for any."""
    raw = parameters.get("only_over_plate_id")
    if raw in (None, "", "any"):
        return None
    if raw == "ground":
        return -1
    idx, _plate = _find_plate(states, str(raw))
    if idx == target_idx:
        raise SeparationEngineError(
            code="ONLY_OVER_IS_TARGET",
            message="Choose a different screen to paint over than the one you are painting.",
        )
    return idx


def apply_exclusive_line_weight(
    states: list[EditablePlateState],
    target_idx: int,
    amount_px: int,
    *,
    canvas_width: int,
    canvas_height: int,
    only_over: int | None = None,
    max_radius_px: int = DEFAULT_MAX_MORPH_RADIUS_PX,
) -> tuple[list[EditablePlateState], int, list[str]]:
    """
    Thicken (`amount_px` > 0) or thin (< 0) one screen by whole pixels, rotary style.

    - Thicken: the screen grows into its neighbours (a round, Euclidean spread), which
      lose those pixels, so screens never overlap.
    - Thin: the screen's edge goes to the nearest neighbouring ink (or bare ground where
      that is what borders it), so no gap opens between screens. The centre line of every
      stroke stays, so thinning never cuts a line in two or wipes out a fine detail.
    - `only_over` limits the change to the border with one screen (index) or bare ground
      (-1). Locked screens never gain or lose a pixel.
    """
    radius = abs(int(amount_px))
    if radius < 1 or radius > max_radius_px:
        raise SeparationEngineError(
            code="INVALID_LINE_WEIGHT",
            message=f"Thicken or thin by 1 to {max_radius_px} px.",
        )
    target = states[target_idx]
    if _is_locked(target):
        raise SeparationEngineError(
            code="PLATE_LOCKED",
            message=f"'{target.name}' is locked. Unlock it to edit its pixels.",
        )
    old = build_label_map(states, canvas_width=canvas_width, canvas_height=canvas_height)
    locked = np.zeros(old.shape, dtype=bool)
    for i, plate in enumerate(states):
        if i != target_idx and _is_locked(plate):
            locked |= old == i
    on_target = old == target_idx
    partner = ~on_target & ~locked
    if only_over is not None:
        partner &= old == only_over
    new = old.copy()
    if amount_px > 0:
        # Distance of every other pixel to the screen; grow over partners within the radius.
        dist = cv2.distanceTransform(
            (~on_target).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )
        new[partner & (dist <= radius)] = target_idx
    else:
        # Distance of every screen pixel to the nearest partner; hand the edge to it.
        src = (~partner).astype(np.uint8)
        dist = cv2.distanceTransform(src, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        shed = on_target & (dist <= radius)
        # Keep the ridge of the screen's own distance map (its centre lines): a line no
        # wider than twice the amount keeps its spine instead of breaking or vanishing.
        inner = cv2.distanceTransform(
            on_target.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )
        ridge = inner >= cv2.dilate(inner, np.ones((3, 3), np.uint8))
        shed &= ~ridge
        if np.any(shed):
            _d, nearest = cv2.distanceTransformWithLabels(
                src, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
            )
            owners = old.ravel()[np.flatnonzero(src.ravel() == 0)]
            new[shed] = owners[nearest[shed] - 1]
    return _apply_label_changes(
        states, old, new, canvas_width=canvas_width, canvas_height=canvas_height
    )


def build_label_map(
    states: list[EditablePlateState], *, canvas_width: int, canvas_height: int
) -> NDArray[np.int16]:
    """Owner screen index per pixel (strongest mask wins), -1 where no screen prints."""
    labels = np.full((canvas_height, canvas_width), -1, dtype=np.int16)
    best = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    for i, plate in enumerate(states):
        m = _decode(plate, canvas_width, canvas_height)
        upd = m > best
        labels[upd] = i
        np.maximum(best, m, out=best)
    return labels


def clean_small_regions(
    labels: NDArray[np.int16],
    *,
    scope: list[int],
    min_area_px: int,
    fill_holes: bool,
    locked: set[int] | None = None,
) -> tuple[NDArray[np.int16], int, int]:
    """
    Remove specks and fill pinholes smaller than `min_area_px` on the `scope` screens.

    A speck (8-connected island of a scoped screen) goes to the screen that surrounds it
    most; a pinhole (4-connected gap inside a scoped screen, not touching the border) is
    filled by that screen. Locked screens neither lose nor gain pixels. Returns
    (new labels, specks removed, pinholes filled).
    """
    out = labels.copy()
    locked = locked or set()
    h, w = out.shape
    n_lab = max(int(out.max()), max(scope, default=0)) + 2  # +1 for "-1" (bare ground)
    specks = holes = 0
    for k in scope:
        if k in locked:
            continue
        mk = (out == k).astype(np.uint8)
        if not mk.any():
            continue
        n, cc, stats, _ = cv2.connectedComponentsWithStats(mk, connectivity=8)
        small = np.nonzero(stats[1:, cv2.CC_STAT_AREA] < min_area_px)[0] + 1
        if small.size:
            is_small = np.zeros(n, dtype=bool)
            is_small[small] = True
            sm = is_small[cc]
            sy, sx = np.nonzero(sm)
            comp = cc[sy, sx]
            votes = np.zeros((n, n_lab), dtype=np.int32)
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
                ny, nx = sy + dy, sx + dx
                ok = (ny >= 0) & (ny < h) & (nx >= 0) & (nx < w)
                nb = out[ny[ok], nx[ok]]
                other = nb != k
                np.add.at(votes, (comp[ok][other], nb[other].astype(np.int64) + 1), 1)
            for j in locked:
                if 0 <= j + 1 < n_lab:
                    votes[:, j + 1] = 0  # a locked screen never grows either
            winner = np.argmax(votes, axis=1) - 1
            has_vote = votes.sum(axis=1) > 0
            move = has_vote[comp]
            out[sy[move], sx[move]] = winner[comp[move]].astype(np.int16)
            specks += int(np.count_nonzero(has_vote[small]))
        if fill_holes:
            inv = (out != k).astype(np.uint8)
            n2, cc2, stats2, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
            area = stats2[:, cv2.CC_STAT_AREA]
            x_, y_ = stats2[:, cv2.CC_STAT_LEFT], stats2[:, cv2.CC_STAT_TOP]
            bw, bh = stats2[:, cv2.CC_STAT_WIDTH], stats2[:, cv2.CC_STAT_HEIGHT]
            inner = (x_ > 0) & (y_ > 0) & (x_ + bw < w) & (y_ + bh < h)
            cand = np.nonzero((area < min_area_px) & inner)[0]
            cand = cand[cand > 0]
            if cand.size:
                fill = np.zeros(n2, dtype=bool)
                fill[cand] = True
                hm = fill[cc2]
                if locked:
                    lk = np.isin(out, np.fromiter(locked, dtype=np.int16))
                    # a gap that contains locked ink is a design element, not a pinhole
                    bad = np.unique(cc2[hm & lk])
                    fill[bad] = False
                    hm = fill[cc2]
                out[hm] = k
                holes += int(np.count_nonzero(fill))
    return out, specks, holes


def _apply_label_changes(
    states: list[EditablePlateState],
    old: NDArray[np.int16],
    new: NDArray[np.int16],
    *,
    canvas_width: int,
    canvas_height: int,
) -> tuple[list[EditablePlateState], int, list[str]]:
    """Write label-map changes back into the affected screen masks (others untouched)."""
    diff = old != new
    out = list(states)
    affected: list[str] = []
    if not np.any(diff):
        return out, 0, affected
    for i, plate in enumerate(out):
        gained = diff & (new == i)
        lost = diff & (old == i)
        if not (np.any(gained) or np.any(lost)):
            continue
        m = _decode(plate, canvas_width, canvas_height)
        m[gained] = 255
        m[lost] = 0
        out[i] = _store_mask(plate, m)
        affected.append(plate.plate_id)
    return out, int(np.count_nonzero(diff)), affected


def _covered_by_square(mask: NDArray[np.bool_], k: int) -> NDArray[np.bool_]:
    """Pixels of `mask` inside some k x k square that lies wholly in `mask` (a k-square opening)."""
    h, w = mask.shape
    if k <= 1:
        return mask.copy()
    if h < k or w < k:
        return np.zeros_like(mask)
    s = cv2.integral(mask.astype(np.uint8))
    fit = (s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]) == k * k  # square's top-left corner
    padded = np.zeros((h + k - 1, w + k - 1), dtype=np.uint8)
    padded[k - 1 : k - 1 + fit.shape[0], k - 1 : k - 1 + fit.shape[1]] = fit
    s2 = cv2.integral(padded)
    cov = (s2[k : k + h, k : k + w] - s2[:h, k : k + w] - s2[k : k + h, :w] + s2[:h, :w]) > 0
    return cov & mask


def _fine_detail(mask: NDArray[np.bool_], k: int) -> NDArray[np.bool_]:
    """
    Narrow parts of `mask` (no k x k square of it covers them) that are real design detail:
    a piece standing on its own (a dot, a free hairline) or one long enough to be a line
    (3k px or more). Short bumps and notches stuck to a thick shape (stair-step jitter) are
    not detail; smoothing exists to remove them.
    """
    cov = _covered_by_square(mask, k)
    narrow = mask & ~cov
    if not narrow.any():
        return narrow
    n, cc, stats, _ = cv2.connectedComponentsWithStats(narrow.astype(np.uint8), connectivity=8)
    comp = np.asarray(cc, dtype=np.int64)
    near_body = cv2.dilate(cov.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    touches = np.bincount(comp[narrow & near_body], minlength=n) > 0
    keep = ~touches | (stats[:, cv2.CC_STAT_AREA] >= 3 * k)
    keep[0] = False
    detail: NDArray[np.bool_] = keep[comp] & narrow
    return detail


def smooth_label_edges(
    labels: NDArray[np.int16],
    *,
    strength: float,
    target: int | None = None,
    region: NDArray[np.bool_] | None = None,
    locked: set[int] | None = None,
    keep_fine_detail: bool = True,
) -> NDArray[np.int16]:
    """
    Smooth jagged screen outlines while keeping one screen per pixel.

    Every screen's shape (and bare ground's) is blurred with a Gaussian of `strength` px and each
    pixel goes to the strongest one: stair steps and one-pixel jitter melt into the curve they
    approximate, while straight edges stay where they are. With `target`, only that screen's
    outline moves (a pixel changes only to or from it). `region` limits the change to a brush
    footprint. Locked screens neither lose nor gain pixels. `keep_fine_detail` leaves untouched
    the design detail narrower than about twice the strength (hairlines, dots, fine rules),
    which a blur of that size would thin or erase; short jitter bumps are still smoothed.
    """
    if not (MIN_SMOOTH_STRENGTH <= strength <= MAX_SMOOTH_STRENGTH):
        raise SeparationEngineError(
            code="INVALID_SMOOTH_STRENGTH",
            message=(
                f"Smoothing strength must be between {MIN_SMOOTH_STRENGTH:g} and "
                f"{MAX_SMOOTH_STRENGTH:g} px."
            ),
        )
    out = labels.copy()
    h, w = labels.shape
    locked = locked or set()
    if region is not None:
        ys, xs = np.nonzero(region)
        if ys.size == 0:
            return out
        ry0, ry1, rx0, rx1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    else:
        ry0, ry1, rx0, rx1 = 0, h, 0, w
    k = max(2, math.ceil(2.0 * strength))
    pad = math.ceil(3.0 * strength) + k + 2
    locked_arr = np.fromiter(locked, dtype=np.int16) if locked else None
    for ty0 in range(ry0, ry1, _SMOOTH_TILE):
        ty1 = min(ry1, ty0 + _SMOOTH_TILE)
        for tx0 in range(rx0, rx1, _SMOOTH_TILE):
            tx1 = min(rx1, tx0 + _SMOOTH_TILE)
            cy0, cy1 = max(0, ty0 - pad), min(h, ty1 + pad)
            cx0, cx1 = max(0, tx0 - pad), min(w, tx1 + pad)
            win = labels[cy0:cy1, cx0:cx1]
            iy0, iy1, ix0, ix1 = ty0 - cy0, ty1 - cy0, tx0 - cx0, tx1 - cx0
            old = win[iy0:iy1, ix0:ix1]
            best = np.full(old.shape, -np.inf, dtype=np.float32)
            arg = old.copy()
            fine = np.zeros(old.shape, dtype=bool)
            for lab in np.unique(win):
                m = win == lab
                if keep_fine_detail:
                    fine |= _fine_detail(m, k)[iy0:iy1, ix0:ix1]
                if int(lab) in locked:
                    continue  # a locked screen never grows
                sm = cv2.GaussianBlur(
                    m.astype(np.float32), (0, 0), strength, borderType=cv2.BORDER_REPLICATE
                )[iy0:iy1, ix0:ix1]
                better = sm > best
                best[better] = sm[better]
                arg[better] = lab
            change = arg != old
            if region is not None:
                change &= region[ty0:ty1, tx0:tx1]
            if target is not None:
                change &= (old == target) | (arg == target)
            if locked_arr is not None:
                change &= ~np.isin(old, locked_arr)
            change &= ~fine
            tile = out[ty0:ty1, tx0:tx1]
            tile[change] = arg[change]
    return out


def apply_flood_fill_on_mask(
    mask_png_bytes: bytes,
    *,
    canvas_width: int,
    canvas_height: int,
    seed_x: int,
    seed_y: int,
    fill_mode: FillMode = "add",
    connectivity: int = 4,
) -> tuple[bytes, int, float, str, int]:
    """
    Flood-fill a contiguous region starting at `(seed_x, seed_y)`.

    - `fill_mode="add"`: fills contiguous `0` pixels containing the seed with `255`.
    - `fill_mode="erase"`: clears contiguous `255` pixels containing the seed to `0`.
    """
    conn = _parse_connectivity(connectivity)
    sx, sy = _validate_point_in_bounds(
        seed_x, seed_y, canvas_width=canvas_width, canvas_height=canvas_height
    )
    orig_u8 = decode_plate_mask_alpha_png(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    orig_bool = orig_u8 > 0
    seed_is_on = bool(orig_bool[sy, sx])
    if fill_mode == "add" and seed_is_on:
        raise SeparationEngineError(
            code="FILL_PIXEL_ALREADY_FILLED",
            message="Clicked pixel already belongs to the active plate mask.",
        )
    if fill_mode == "erase" and not seed_is_on:
        raise SeparationEngineError(
            code="FILL_PIXEL_ALREADY_EMPTY",
            message="Clicked pixel is empty on the active plate.",
        )

    u8 = np.where(orig_bool, np.uint8(255), np.uint8(0))
    ff_mask = np.zeros((canvas_height + 2, canvas_width + 2), dtype=np.uint8)
    flags = conn | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
    cv2.floodFill(u8, ff_mask, (sx, sy), newVal=128, loDiff=0, upDiff=0, flags=flags)
    filled_region = ff_mask[1:-1, 1:-1] > 0

    out_u8 = (
        np.where(filled_region, np.uint8(255), orig_u8)
        if fill_mode == "add"
        else np.where(filled_region, np.uint8(0), orig_u8)
    )
    changed = int(np.count_nonzero(out_u8 != orig_u8))
    png_bytes, count, coverage, checksum = _encode_alpha_mask_png(out_u8)
    return png_bytes, count, coverage, checksum, changed


def _component_at_seed(
    mask_bool: NDArray[np.bool_],
    *,
    seed_x: int,
    seed_y: int,
    connectivity: Literal[4, 8],
) -> tuple[int, NDArray[np.bool_], tuple[int, int, int, int], int]:
    """Return `(label_id, component_mask, (bx, by, bw, bh), area)` for foreground pixel at seed."""
    u8 = np.where(mask_bool, np.uint8(255), np.uint8(0))
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(u8, connectivity=connectivity)
    label_id = int(labels[seed_y, seed_x])
    if label_id <= 0 or label_id >= num_labels:
        return 0, np.zeros_like(mask_bool, dtype=np.bool_), (0, 0, 0, 0), 0
    comp = labels == label_id
    bx = int(stats[label_id, cv2.CC_STAT_LEFT])
    by = int(stats[label_id, cv2.CC_STAT_TOP])
    bw = int(stats[label_id, cv2.CC_STAT_WIDTH])
    bh = int(stats[label_id, cv2.CC_STAT_HEIGHT])
    area = int(stats[label_id, cv2.CC_STAT_AREA])
    return label_id, comp, (bx, by, bw, bh), area


def inspect_connected_region_on_mask(
    mask_png_bytes: bytes,
    *,
    canvas_width: int,
    canvas_height: int,
    seed_x: int,
    seed_y: int,
    connectivity: int = 8,
) -> ConnectedRegionInfo:
    """Identify the connected region containing `(seed_x, seed_y)` and render an overlay."""
    conn = _parse_connectivity(connectivity)
    sx, sy = _validate_point_in_bounds(
        seed_x, seed_y, canvas_width=canvas_width, canvas_height=canvas_height
    )
    mask_bool = _decode_mask_png_array(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    label_id, comp, (bx, by, bw, bh), area = _component_at_seed(
        mask_bool, seed_x=sx, seed_y=sy, connectivity=conn
    )
    if label_id == 0:
        return ConnectedRegionInfo(
            matched=False,
            seed_x=sx,
            seed_y=sy,
            connectivity=conn,
            pixel_count=0,
            bbox_x=0,
            bbox_y=0,
            bbox_width=0,
            bbox_height=0,
            overlay_png_bytes=None,
            reason="No foreground pixels on the active plate at the clicked location.",
        )

    # Render crisp cyan selection body + bright border at identical (W x H) origin (0, 0).
    rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    rgba[comp] = [14, 165, 233, 130]
    comp_u8 = np.where(comp, np.uint8(255), np.uint8(0))
    eroded = cv2.erode(comp_u8, np.ones((3, 3), dtype=np.uint8)) > 0
    outline = comp & ~eroded
    rgba[outline] = [250, 204, 21, 255]

    vout = pyvips.Image.new_from_memory(rgba.tobytes(), canvas_width, canvas_height, 4, "uchar")
    overlay_png = bytes(vout.write_to_buffer(".png", compression=6))
    return ConnectedRegionInfo(
        matched=True,
        seed_x=sx,
        seed_y=sy,
        connectivity=conn,
        pixel_count=area,
        bbox_x=bx,
        bbox_y=by,
        bbox_width=bw,
        bbox_height=bh,
        overlay_png_bytes=overlay_png,
        reason=None,
    )


def apply_morphology_on_mask(
    mask_png_bytes: bytes,
    *,
    canvas_width: int,
    canvas_height: int,
    operation: MorphologyOperation,
    radius_px: int,
    max_morph_radius_px: int = DEFAULT_MAX_MORPH_RADIUS_PX,
) -> tuple[bytes, int, float, str, int]:
    """
    Execute an explicit geometry-altering morphological operation (`dilate|erode|open|close`).
    """
    if operation not in ("dilate", "erode", "open", "close"):
        raise SeparationEngineError(
            code="INVALID_MORPHOLOGY_OP",
            message=f"Unsupported morphological operation '{operation}'.",
        )
    if radius_px < 1 or radius_px > max_morph_radius_px:
        raise SeparationEngineError(
            code="INVALID_MORPHOLOGY_RADIUS",
            message=f"Morphology radius must be between 1 and {max_morph_radius_px} px.",
        )

    orig_u8 = decode_plate_mask_alpha_png(
        mask_png_bytes,
        expected_width=canvas_width,
        expected_height=canvas_height,
    )
    ksize = (2 * radius_px) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))

    if operation == "dilate":
        out_raw = cv2.dilate(orig_u8, kernel)
    elif operation == "erode":
        out_raw = cv2.erode(orig_u8, kernel)
    elif operation == "open":
        out_raw = cv2.morphologyEx(orig_u8, cv2.MORPH_OPEN, kernel)
    else:
        out_raw = cv2.morphologyEx(orig_u8, cv2.MORPH_CLOSE, kernel)

    out_u8 = np.asarray(out_raw, dtype=np.uint8)
    changed = int(np.count_nonzero(out_u8 != orig_u8))
    png_bytes, count, coverage, checksum = _encode_alpha_mask_png(out_u8)
    return png_bytes, count, coverage, checksum, changed


def bundle_separation_snapshot(
    plates: list[EditablePlateState],
    *,
    canvas_width: int,
    canvas_height: int,
) -> bytes:
    """Create a compressed deterministic ZIP snapshot capturing all current plates and masks."""
    buf = io.BytesIO()
    manifest_plates: list[dict[str, Any]] = []
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, plate in enumerate(sorted(plates, key=lambda p: (p.sort_order, p.plate_id))):
            entry_name = f"plates/{idx:03d}_{plate.plate_id}.png"
            zinfo = zipfile.ZipInfo(entry_name, date_time=(2026, 1, 1, 0, 0, 0))
            zf.writestr(zinfo, plate.mask_png_bytes)
            manifest_plates.append(
                {
                    "plate_id": plate.plate_id,
                    "palette_entry_id": plate.palette_entry_id,
                    "name": plate.name,
                    "colour_hex": plate.colour_hex,
                    "rgb_r": plate.rgb_r,
                    "rgb_g": plate.rgb_g,
                    "rgb_b": plate.rgb_b,
                    "is_visible": plate.is_visible,
                    "sort_order": plate.sort_order,
                    "swatch_metadata_json": plate.swatch_metadata_json,
                    "mask_file": entry_name,
                }
            )
        manifest = {
            "canvas_width": canvas_width,
            "canvas_height": canvas_height,
            "plates": manifest_plates,
        }
        minfo = zipfile.ZipInfo("manifest.json", date_time=(2026, 1, 1, 0, 0, 0))
        zf.writestr(minfo, json.dumps(manifest, separators=(",", ":"), sort_keys=True))
    return buf.getvalue()


def restore_separation_snapshot(
    snapshot_bytes: bytes,
) -> tuple[int, int, list[EditablePlateState]]:
    """Restore full ordered plate states cleanly from a stored ZIP snapshot asset."""
    try:
        with zipfile.ZipFile(io.BytesIO(snapshot_bytes), mode="r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            w = int(manifest["canvas_width"])
            h = int(manifest["canvas_height"])
            plates: list[EditablePlateState] = []
            for row in manifest["plates"]:
                mask_bytes = zf.read(str(row["mask_file"]))
                _decode_mask_png_array(mask_bytes, expected_width=w, expected_height=h)
                plates.append(
                    EditablePlateState(
                        plate_id=str(row["plate_id"]),
                        palette_entry_id=(
                            str(row["palette_entry_id"])
                            if row.get("palette_entry_id") is not None
                            else None
                        ),
                        name=str(row["name"]),
                        colour_hex=str(row["colour_hex"]),
                        rgb_r=int(row["rgb_r"]),
                        rgb_g=int(row["rgb_g"]),
                        rgb_b=int(row["rgb_b"]),
                        is_visible=bool(row["is_visible"]),
                        sort_order=int(row["sort_order"]),
                        swatch_metadata_json=dict(row.get("swatch_metadata_json") or {}),
                        mask_png_bytes=mask_bytes,
                    )
                )
            return w, h, plates
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise SeparationEngineError(
            code="CORRUPT_EDIT_SNAPSHOT",
            message="Stored edit snapshot archive could not be restored cleanly.",
        ) from exc


def _find_plate(
    states: list[EditablePlateState], plate_id: str | None
) -> tuple[int, EditablePlateState]:
    if not plate_id:
        raise SeparationEngineError(
            code="MISSING_PLATE_ID",
            message="Target plate_id is required for this edit operation.",
        )
    for idx, plate in enumerate(states):
        if plate.plate_id == plate_id:
            return idx, plate
    raise SeparationEngineError(
        code="PLATE_NOT_FOUND",
        message=f"Plate '{plate_id}' does not exist in the current separation revision.",
    )


def _with_updated_stats(
    plate: EditablePlateState,
    *,
    mask_png_bytes: bytes,
    pixel_count: int,
    coverage_percent: float,
    checksum: str,
) -> EditablePlateState:
    meta = dict(plate.swatch_metadata_json or {})
    meta["pixel_count"] = pixel_count
    meta["coverage_percent"] = coverage_percent
    meta["mask_checksum_sha256"] = checksum
    return replace(plate, mask_png_bytes=mask_png_bytes, swatch_metadata_json=meta)


def _only_over_note(
    states: list[EditablePlateState], only_over: int | None, *, joiner: str = " over "
) -> str:
    if only_over is None:
        return ""
    if only_over < 0:
        return f"{joiner}bare fabric only"
    return f"{joiner}{states[only_over].name} only"


def apply_operation_to_plate_states(
    states: list[EditablePlateState],
    *,
    canvas_width: int,
    canvas_height: int,
    operation_type: str,
    target_plate_id: str | None,
    parameters: dict[str, Any],
    max_brush_size_px: int = DEFAULT_MAX_BRUSH_SIZE_PX,
    max_morph_radius_px: int = DEFAULT_MAX_MORPH_RADIUS_PX,
) -> tuple[list[EditablePlateState], dict[str, Any]]:
    """
    Deterministically apply a single authoritative edit operation onto an ordered list of
    `EditablePlateState` instances.

    Used symmetrically for both live edits and Undo/Redo history replay from checkpoints.
    """
    next_states = list(states)

    if operation_type in ("brush", "erase") and bool(parameters.get("exclusive", False)):
        idx, plate = _find_plate(next_states, target_plate_id)
        size_px = int(parameters.get("size", 8))
        footprint = rasterize_stroke(
            list(parameters.get("points") or []),
            size_px=size_px,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            max_brush_size_px=max_brush_size_px,
        )
        only_over = (
            resolve_only_over(next_states, parameters, idx) if operation_type == "brush" else None
        )
        next_states, changed, affected = apply_exclusive_footprint(
            next_states,
            idx,
            footprint,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            add=operation_type == "brush",
            only_over=only_over,
        )
        verb = "Painted" if operation_type == "brush" else "Erased"
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{verb} {changed} px ({size_px}px brush) on {plate.name}"
            + _only_over_note(next_states, only_over),
            "affected_plate_ids": affected or [plate.plate_id],
        }

    if operation_type == "lasso":
        idx, plate = _find_plate(next_states, target_plate_id)
        mode = str(parameters.get("mode", "add"))
        if mode not in ("add", "erase"):
            raise SeparationEngineError(
                code="INVALID_LASSO_MODE", message="Lasso mode must be 'add' or 'erase'."
            )
        footprint = rasterize_polygon(
            list(parameters.get("points") or []),
            canvas_width=canvas_width,
            canvas_height=canvas_height,
        )
        only_over = resolve_only_over(next_states, parameters, idx) if mode == "add" else None
        next_states, changed, affected = apply_exclusive_footprint(
            next_states,
            idx,
            footprint,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            add=mode == "add",
            only_over=only_over,
        )
        verb = "Lasso fill" if mode == "add" else "Lasso clear"
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{verb}: {changed} px on {plate.name}"
            + _only_over_note(next_states, only_over),
            "affected_plate_ids": affected or [plate.plate_id],
        }

    if operation_type == "cleanup":
        min_area = int(parameters.get("min_area_px", 8))
        if min_area < 2 or min_area > MAX_CLEANUP_AREA_PX:
            raise SeparationEngineError(
                code="INVALID_CLEANUP_AREA",
                message=f"Cleanup size must be between 2 and {MAX_CLEANUP_AREA_PX} px.",
            )
        scope_raw = str(parameters.get("scope", "plate"))
        if scope_raw == "all":
            scope = list(range(len(next_states)))
            where = "all screens"
        else:
            idx, plate = _find_plate(next_states, target_plate_id)
            scope = [idx]
            where = plate.name
        locked = {i for i, p in enumerate(next_states) if _is_locked(p)}
        old = build_label_map(next_states, canvas_width=canvas_width, canvas_height=canvas_height)
        new, specks, holes = clean_small_regions(
            old,
            scope=scope,
            min_area_px=min_area,
            fill_holes=bool(parameters.get("fill_holes", True)),
            locked=locked,
        )
        next_states, changed, affected = _apply_label_changes(
            next_states, old, new, canvas_width=canvas_width, canvas_height=canvas_height
        )
        return next_states, {
            "changed_pixels": changed,
            "summary": (f"Cleaned {where}: {specks} specks, {holes} pinholes under {min_area} px"),
            "affected_plate_ids": affected,
        }

    if operation_type == "smooth":
        raw_strength = parameters.get("strength", 1.0)
        if isinstance(raw_strength, bool) or not isinstance(raw_strength, (int, float)):
            raise SeparationEngineError(
                code="INVALID_SMOOTH_STRENGTH", message="Smoothing strength must be a number."
            )
        strength = float(raw_strength)
        if not math.isfinite(strength):
            raise SeparationEngineError(
                code="INVALID_SMOOTH_STRENGTH", message="Smoothing strength must be a number."
            )
        locked = {i for i, p in enumerate(next_states) if _is_locked(p)}
        target: int | None
        if str(parameters.get("scope", "plate")) == "all":
            target = None
            where = "all screens"
        else:
            target, plate = _find_plate(next_states, target_plate_id)
            if target in locked:
                raise SeparationEngineError(
                    code="PLATE_LOCKED",
                    message=f"'{plate.name}' is locked. Unlock it to edit its pixels.",
                )
            where = plate.name
        region: NDArray[np.bool_] | None = None
        if parameters.get("points"):
            region = rasterize_stroke(
                list(parameters.get("points") or []),
                size_px=int(parameters.get("size", 32)),
                canvas_width=canvas_width,
                canvas_height=canvas_height,
                max_brush_size_px=max_brush_size_px,
            )
        old = build_label_map(next_states, canvas_width=canvas_width, canvas_height=canvas_height)
        new = smooth_label_edges(
            old,
            strength=strength,
            target=target,
            region=region,
            locked=locked,
            keep_fine_detail=bool(parameters.get("keep_fine_detail", True)),
        )
        next_states, changed, affected = _apply_label_changes(
            next_states, old, new, canvas_width=canvas_width, canvas_height=canvas_height
        )
        extent = " under the brush" if region is not None else ""
        return next_states, {
            "changed_pixels": changed,
            "summary": (
                f"Smoothed edges of {where}{extent}: {changed} px (strength {strength:g} px)"
            ),
            "affected_plate_ids": affected,
        }

    if operation_type in ("brush", "erase"):
        idx, plate = _find_plate(next_states, target_plate_id)
        size_px = int(parameters.get("size", 8))
        points = list(parameters.get("points") or [])
        paint_val: Literal[0, 255] = 255 if operation_type == "brush" else 0
        new_png, count, cov, checksum, changed = apply_brush_stroke_on_mask(
            plate.mask_png_bytes,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            points=points,
            size_px=size_px,
            paint_value=paint_val,
            max_brush_size_px=max_brush_size_px,
        )
        next_states[idx] = _with_updated_stats(
            plate,
            mask_png_bytes=new_png,
            pixel_count=count,
            coverage_percent=cov,
            checksum=checksum,
        )
        verb = "Brush" if operation_type == "brush" else "Eraser"
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{verb} ({size_px}px) on {plate.name}",
            "affected_plate_ids": [plate.plate_id],
        }

    if operation_type == "fill":
        idx, plate = _find_plate(next_states, target_plate_id)
        fill_mode_raw = str(parameters.get("fill_mode", "add"))
        fill_mode: FillMode = "erase" if fill_mode_raw == "erase" else "add"
        conn = int(parameters.get("connectivity", 4))
        new_png, count, cov, checksum, changed = apply_flood_fill_on_mask(
            plate.mask_png_bytes,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            seed_x=int(parameters["seed_x"]),
            seed_y=int(parameters["seed_y"]),
            fill_mode=fill_mode,
            connectivity=conn,
        )
        next_states[idx] = _with_updated_stats(
            plate,
            mask_png_bytes=new_png,
            pixel_count=count,
            coverage_percent=cov,
            checksum=checksum,
        )
        action_word = "Cleared connected region" if fill_mode == "erase" else "Filled region"
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{action_word} on {plate.name}",
            "affected_plate_ids": [plate.plate_id],
        }

    if operation_type == "recolour_region" and not (
        parameters.get("source_plate_id") and parameters.get("target_plate_id")
    ):
        # Bucket tool: move the connected region under the click -- whichever screen owns
        # it, or bare ground -- onto the target screen.
        dst_id = str(parameters.get("target_plate_id") or target_plate_id or "")
        dst_idx, dst_plate = _find_plate(next_states, dst_id)
        if _is_locked(dst_plate):
            raise SeparationEngineError(
                code="PLATE_LOCKED",
                message=f"'{dst_plate.name}' is locked. Unlock it to edit its pixels.",
            )
        conn = _parse_connectivity(int(parameters.get("connectivity", 4)))
        sx, sy = _validate_point_in_bounds(
            int(parameters["seed_x"]),
            int(parameters["seed_y"]),
            canvas_width=canvas_width,
            canvas_height=canvas_height,
        )
        old = build_label_map(next_states, canvas_width=canvas_width, canvas_height=canvas_height)
        owner = int(old[sy, sx])
        if owner == dst_idx:
            raise SeparationEngineError(
                code="FILL_PIXEL_ALREADY_FILLED",
                message=f"That area already prints with {dst_plate.name}.",
            )
        if owner >= 0 and _is_locked(next_states[owner]):
            raise SeparationEngineError(
                code="PLATE_LOCKED",
                message=f"'{next_states[owner].name}' is locked. Unlock it to edit its pixels.",
            )
        _, comp, _, area = _component_at_seed(old == owner, seed_x=sx, seed_y=sy, connectivity=conn)
        new = old.copy()
        new[comp] = dst_idx
        src_name = next_states[owner].name if owner >= 0 else "bare ground"
        next_states, changed, affected = _apply_label_changes(
            next_states, old, new, canvas_width=canvas_width, canvas_height=canvas_height
        )
        return next_states, {
            "changed_pixels": changed,
            "summary": f"Filled {area} px of {src_name} with {dst_plate.name}",
            "affected_plate_ids": affected,
        }

    if operation_type == "recolour_region":
        src_id = str(parameters.get("source_plate_id") or target_plate_id or "")
        dst_id = str(parameters.get("target_plate_id") or "")
        if src_id == dst_id:
            raise SeparationEngineError(
                code="SAME_SOURCE_AND_TARGET_PLATE",
                message="Source and target plates must be different when reassigning a region.",
            )
        src_idx, src_plate = _find_plate(next_states, src_id)
        dst_idx, dst_plate = _find_plate(next_states, dst_id)
        conn = _parse_connectivity(int(parameters.get("connectivity", 8)))
        sx, sy = _validate_point_in_bounds(
            int(parameters["seed_x"]),
            int(parameters["seed_y"]),
            canvas_width=canvas_width,
            canvas_height=canvas_height,
        )
        src_u8 = decode_plate_mask_alpha_png(
            src_plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        dst_u8 = decode_plate_mask_alpha_png(
            dst_plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        label_id, comp, _, area = _component_at_seed(
            src_u8 > 0, seed_x=sx, seed_y=sy, connectivity=conn
        )
        if label_id == 0:
            raise SeparationEngineError(
                code="NO_REGION_AT_SEED",
                message=(
                    "No foreground region exists at the clicked coordinate on the source plate."
                ),
            )
        new_src_u8 = np.where(comp, np.uint8(0), src_u8)
        new_dst_u8 = np.where(comp, np.maximum(dst_u8, src_u8), dst_u8)
        src_png, src_cnt, src_cov, src_sha = _encode_alpha_mask_png(new_src_u8)
        dst_png, dst_cnt, dst_cov, dst_sha = _encode_alpha_mask_png(new_dst_u8)
        next_states[src_idx] = _with_updated_stats(
            src_plate,
            mask_png_bytes=src_png,
            pixel_count=src_cnt,
            coverage_percent=src_cov,
            checksum=src_sha,
        )
        next_states[dst_idx] = _with_updated_stats(
            dst_plate,
            mask_png_bytes=dst_png,
            pixel_count=dst_cnt,
            coverage_percent=dst_cov,
            checksum=dst_sha,
        )
        return next_states, {
            "changed_pixels": area,
            "summary": f"Reassigned {area} px from {src_plate.name} to {dst_plate.name}",
            "affected_plate_ids": [src_plate.plate_id, dst_plate.plate_id],
        }

    if operation_type == "merge_plates":
        src_id = str(parameters.get("source_plate_id") or "")
        dst_id = str(parameters.get("target_plate_id") or target_plate_id or "")
        if src_id == dst_id:
            raise SeparationEngineError(
                code="SAME_SOURCE_AND_TARGET_PLATE",
                message="Choose two distinct plates to merge.",
            )
        src_idx, src_plate = _find_plate(next_states, src_id)
        dst_idx, dst_plate = _find_plate(next_states, dst_id)
        src_u8 = decode_plate_mask_alpha_png(
            src_plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        dst_u8 = decode_plate_mask_alpha_png(
            dst_plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        merged_u8 = np.maximum(dst_u8, src_u8)
        added_pixels = int(np.count_nonzero((src_u8 > 0) & (dst_u8 == 0)))
        dst_png, dst_cnt, dst_cov, dst_sha = _encode_alpha_mask_png(merged_u8)
        next_states[dst_idx] = _with_updated_stats(
            dst_plate,
            mask_png_bytes=dst_png,
            pixel_count=dst_cnt,
            coverage_percent=dst_cov,
            checksum=dst_sha,
        )
        next_states.pop(src_idx)
        for order_i, item in enumerate(next_states):
            next_states[order_i] = replace(item, sort_order=order_i)
        return next_states, {
            "changed_pixels": added_pixels,
            "summary": f"Merged {src_plate.name} into {dst_plate.name}",
            "affected_plate_ids": [dst_plate.plate_id],
            "removed_plate_id": src_plate.plate_id,
        }

    if operation_type == "split_plate":
        src_idx, src_plate = _find_plate(next_states, target_plate_id)
        split_mode_raw = str(parameters.get("split_mode", "region"))
        split_mode: SplitMode = "stray_islands" if split_mode_raw == "stray_islands" else "region"
        src_u8 = decode_plate_mask_alpha_png(
            src_plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        src_bool = src_u8 > 0
        conn = _parse_connectivity(int(parameters.get("connectivity", 8)))
        if split_mode == "region":
            if parameters.get("seed_x") is None or parameters.get("seed_y") is None:
                raise SeparationEngineError(
                    code="MISSING_SPLIT_SEED",
                    message="Select a connected region before splitting by region.",
                )
            sx, sy = _validate_point_in_bounds(
                int(parameters["seed_x"]),
                int(parameters["seed_y"]),
                canvas_width=canvas_width,
                canvas_height=canvas_height,
            )
            label_id, moved_mask, _, moved_area = _component_at_seed(
                src_bool, seed_x=sx, seed_y=sy, connectivity=conn
            )
            if label_id == 0:
                raise SeparationEngineError(
                    code="NO_REGION_AT_SEED",
                    message="Clicked coordinate has no pixels to split from the active plate.",
                )
        else:
            u8 = np.where(src_bool, np.uint8(255), np.uint8(0))
            num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(u8, connectivity=conn)
            if num_labels <= 2:
                raise SeparationEngineError(
                    code="NO_SEPARATE_ISLANDS",
                    message="Plate has only one connected shape; no separate islands to extract.",
                )
            areas = stats[1:, cv2.CC_STAT_AREA]
            primary_label = int(np.argmax(areas)) + 1
            moved_mask = (labels > 0) & (labels != primary_label)
            moved_area = int(np.count_nonzero(moved_mask))

        remaining_mask = src_bool & ~moved_mask
        if not np.any(remaining_mask):
            raise SeparationEngineError(
                code="SPLIT_WOULD_EMPTY_SOURCE",
                message="Split would move all pixels out of the active plate.",
            )

        remaining_u8 = np.where(moved_mask, np.uint8(0), src_u8)
        moved_u8 = np.where(moved_mask, src_u8, np.uint8(0))
        src_png, src_cnt, src_cov, src_sha = _encode_alpha_mask_png(remaining_u8)
        new_png, new_cnt, new_cov, new_sha = _encode_alpha_mask_png(moved_u8)

        new_plate_id = str(parameters["new_plate_id"])
        new_name = str(parameters.get("new_plate_name") or f"{src_plate.name} (Split)")[:128]
        hex_norm, r, g, b = parse_hex_to_rgb(
            str(parameters.get("new_colour_hex") or src_plate.colour_hex)
        )
        next_states[src_idx] = _with_updated_stats(
            src_plate,
            mask_png_bytes=src_png,
            pixel_count=src_cnt,
            coverage_percent=src_cov,
            checksum=src_sha,
        )
        new_plate = EditablePlateState(
            plate_id=new_plate_id,
            palette_entry_id=None,
            name=new_name,
            colour_hex=hex_norm,
            rgb_r=r,
            rgb_g=g,
            rgb_b=b,
            is_visible=True,
            sort_order=src_idx + 1,
            swatch_metadata_json={
                "plate_id": new_plate_id,
                "pixel_count": new_cnt,
                "coverage_percent": new_cov,
                "mask_checksum_sha256": new_sha,
                "split_from_plate_id": src_plate.plate_id,
            },
            mask_png_bytes=new_png,
        )
        next_states.insert(src_idx + 1, new_plate)
        for order_i, item in enumerate(next_states):
            next_states[order_i] = replace(item, sort_order=order_i)
        return next_states, {
            "changed_pixels": moved_area,
            "summary": f"Split {moved_area} px from {src_plate.name} to {new_name}",
            "affected_plate_ids": [src_plate.plate_id, new_plate_id],
            "created_plate_id": new_plate_id,
        }

    if operation_type == "rename_plate":
        idx, plate = _find_plate(next_states, target_plate_id)
        new_name = str(parameters.get("name") or "").strip()[:128]
        if not new_name:
            raise SeparationEngineError(
                code="INVALID_PLATE_NAME",
                message="Plate name cannot be blank.",
            )
        old_name = plate.name
        next_states[idx] = replace(plate, name=new_name)
        return next_states, {
            "changed_pixels": 0,
            "summary": f"Renamed plate '{old_name}' to '{new_name}'",
            "affected_plate_ids": [plate.plate_id],
        }

    if operation_type == "update_swatch":
        idx, plate = _find_plate(next_states, target_plate_id)
        updated_name = (
            str(parameters["name"]).strip()[:128]
            if parameters.get("name") is not None
            else plate.name
        )
        if not updated_name:
            raise SeparationEngineError(
                code="INVALID_PLATE_NAME",
                message="Plate name cannot be blank.",
            )
        if parameters.get("colour_hex") is not None:
            hex_norm, r, g, b = parse_hex_to_rgb(str(parameters["colour_hex"]))
        else:
            hex_norm, r, g, b = plate.colour_hex, plate.rgb_r, plate.rgb_g, plate.rgb_b
        meta = dict(plate.swatch_metadata_json or {})
        if "swatch_code" in parameters:
            code_val = str(parameters["swatch_code"] or "").strip()[:64]
            if code_val:
                meta["swatch_code"] = code_val
            else:
                meta.pop("swatch_code", None)
        if "locked" in parameters:
            if bool(parameters["locked"]):
                meta["locked"] = True
            else:
                meta.pop("locked", None)
        if "notes" in parameters:
            notes_val = str(parameters["notes"] or "").strip()[:300]
            if notes_val:
                meta["notes"] = notes_val
            else:
                meta.pop("notes", None)
        next_states[idx] = replace(
            plate,
            name=updated_name,
            colour_hex=hex_norm,
            rgb_r=r,
            rgb_g=g,
            rgb_b=b,
            swatch_metadata_json=meta,
        )
        return next_states, {
            "changed_pixels": 0,
            "summary": f"Updated swatch {updated_name} ({hex_norm})",
            "affected_plate_ids": [plate.plate_id],
        }

    if operation_type == "morphology" and bool(parameters.get("exclusive", False)):
        idx, plate = _find_plate(next_states, target_plate_id)
        amount = int(parameters.get("amount_px", 0))
        only_over = resolve_only_over(next_states, parameters, idx)
        next_states, changed, affected = apply_exclusive_line_weight(
            next_states,
            idx,
            amount,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            only_over=only_over,
            max_radius_px=max_morph_radius_px,
        )
        verb = "Thickened" if amount > 0 else "Thinned"
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{verb} {plate.name} by {abs(amount)} px ({changed} px changed)"
            + _only_over_note(next_states, only_over, joiner=" against "),
            "affected_plate_ids": affected or [plate.plate_id],
        }

    if operation_type == "morphology":
        idx, plate = _find_plate(next_states, target_plate_id)
        morph_raw = str(parameters.get("operation", "dilate"))
        morph_op: MorphologyOperation = (
            morph_raw if morph_raw in ("dilate", "erode", "open", "close") else "dilate"  # type: ignore[assignment]
        )
        if morph_raw not in ("dilate", "erode", "open", "close"):
            raise SeparationEngineError(
                code="INVALID_MORPHOLOGY_OP",
                message=f"Unsupported morphological operation '{morph_raw}'.",
            )
        radius = int(parameters.get("radius_px", 1))
        new_png, count, cov, checksum, changed = apply_morphology_on_mask(
            plate.mask_png_bytes,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            operation=morph_op,
            radius_px=radius,
            max_morph_radius_px=max_morph_radius_px,
        )
        next_states[idx] = _with_updated_stats(
            plate,
            mask_png_bytes=new_png,
            pixel_count=count,
            coverage_percent=cov,
            checksum=checksum,
        )
        return next_states, {
            "changed_pixels": changed,
            "summary": f"Morphology {morph_op} ({radius}px) on {plate.name}",
            "affected_plate_ids": [plate.plate_id],
        }

    raise SeparationEngineError(
        code="UNSUPPORTED_EDIT_OPERATION",
        message=f"Edit operation type '{operation_type}' is not supported.",
    )
