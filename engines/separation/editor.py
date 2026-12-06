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
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
        u8, connectivity=connectivity
    )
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

    vout = pyvips.Image.new_from_memory(
        rgba.tobytes(), canvas_width, canvas_height, 4, "uchar"
    )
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
        for idx, plate in enumerate(
            sorted(plates, key=lambda p: (p.sort_order, p.plate_id))
        ):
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
                        swatch_metadata_json=dict(
                            row.get("swatch_metadata_json") or {}
                        ),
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
        action_word = (
            "Cleared connected region" if fill_mode == "erase" else "Filled region"
        )
        return next_states, {
            "changed_pixels": changed,
            "summary": f"{action_word} on {plate.name}",
            "affected_plate_ids": [plate.plate_id],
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
        split_mode: SplitMode = (
            "stray_islands" if split_mode_raw == "stray_islands" else "region"
        )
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
            num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
                u8, connectivity=conn
            )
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
        new_name = str(parameters.get("new_plate_name") or f"{src_plate.name} (Split)")[
            :128
        ]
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
