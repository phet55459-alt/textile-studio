"""Adobe Photoshop-compatible 8-bit PSD (`8BPS`) builders and inspectors.

Supports two strictly separated export modes (`FR-EXP-012` / `TAD §10.4` / `TS-111`):
- Layered RGB PSD (`psd_layered`, ColorMode=3): transparent pixel-registered RGBA layers.
- Multichannel Spot-Channel PSD (`psd_multichannel`, ColorMode=7 default or ColorMode=3 + spot):
  named Photoshop Spot Ink Channels in Image Data with inverted ink density (`0 = 100% ink`).
"""

from __future__ import annotations

import gc
import io
import os
import struct
import tempfile
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal
from xml.sax.saxutils import escape as _xml_escape

import cv2
import numpy as np
import pyvips  # type: ignore[import-untyped]
from PIL import Image

from engines.separation.engine import (
    SeparationEngineError,
    decode_plate_mask_alpha_png,
)

PSD_SIGNATURE = b"8BPS"
PSD_VERSION = 1
PSD_COLOR_MODE_RGB = 3
PSD_COLOR_MODE_MULTICHANNEL = 7
PSD_MAX_CHANNELS = 56
PSD_RESOURCE_SIG = b"8BIM"
PSD_RESOURCE_RESOLUTION_INFO = 0x03ED
PSD_RESOURCE_ALPHA_NAMES_PASCAL = 0x03EE
PSD_RESOURCE_DISPLAY_INFO_LEGACY = 0x03EF
PSD_RESOURCE_ALPHA_NAMES_UNICODE = 0x0415
PSD_RESOURCE_ALPHA_IDENTIFIERS = 0x041D
PSD_RESOURCE_DISPLAY_INFO = 0x0435
PSD_ALPHA_KIND_SPOT = 2
PSD_MAX_DIMENSION_PX = 30_000
PSD_MAX_CLASSIC_BYTES = 2_000_000_000
PSD_MIME_TYPE = "image/vnd.adobe.photoshop"
_MEMMAP_PIXEL_THRESHOLD = 16_000_000

SpotChannelMode = Literal["multichannel", "rgb_plus_spot"]


@dataclass(frozen=True)
class PsdLayerSpec:
    """Normalized plate input converted into a single Photoshop RGB layer."""

    name: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    is_visible: bool
    sort_order: int
    mask_png_bytes: bytes
    colour_hex: str = ""


@dataclass(frozen=True)
class PsdInspectionSummary:
    """Verified structural metadata parsed back from a generated PSD binary."""

    width: int
    height: int
    channels: int
    depth: int
    color_mode: int
    layer_count: int
    has_merged_transparency_flag: bool
    dpi_x: float | None
    dpi_y: float | None
    layer_names: tuple[str, ...]
    layer_visible_flags: tuple[bool, ...]
    layer_bboxes: tuple[tuple[int, int, int, int], ...]
    channel_ids_per_layer: tuple[tuple[int, ...], ...]
    spot_channel_count: int = 0
    spot_channel_names: tuple[str, ...] = ()
    spot_channel_colours: tuple[tuple[int, int, int], ...] = ()
    spot_channel_solidities: tuple[int, ...] = ()
    spot_channel_kinds: tuple[int, ...] = ()


def packbits_encode_bytes(data: bytes) -> bytes:
    """Encode one uncompressed 8-bit scanline using Adobe PackBits RLE."""
    n = len(data)
    if n == 0:
        return b""

    out = bytearray()
    i = 0
    while i < n:
        # Look ahead for identical byte run >= 2 (or 3 when breaking a literal run)
        run_val = data[i]
        run_len = 1
        while i + run_len < n and run_len < 128 and data[i + run_len] == run_val:
            run_len += 1

        if run_len >= 2:
            # Store replicate run: header = (257 - run_len) in signed byte (-run_len + 1)
            out.append((257 - run_len) & 0xFF)
            out.append(run_val)
            i += run_len
            continue

        # Collect literal bytes until next replicate run of length >= 3 or 128 bytes reached
        lit_start = i
        lit_len = 0
        while i < n and lit_len < 128:
            val = data[i]
            same = 1
            while i + same < n and same < 3 and data[i + same] == val:
                same += 1
            if same >= 3 and lit_len > 0:
                break
            if same >= 3 and lit_len == 0:
                break
            i += 1
            lit_len += 1

        out.append(lit_len - 1)
        out.extend(data[lit_start : lit_start + lit_len])

    return bytes(out)


def packbits_decode_bytes(data: bytes, expected_len: int) -> bytes:
    """Decode one Adobe PackBits RLE scanline and validate exact uncompressed byte count."""
    out = bytearray()
    idx = 0
    limit = len(data)
    while idx < limit and len(out) < expected_len:
        header = struct.unpack_from(">b", data, idx)[0]
        idx += 1
        if header >= 0:
            count = header + 1
            if idx + count > limit:
                raise ValueError("Truncated PackBits literal run.")
            out.extend(data[idx : idx + count])
            idx += count
        elif header != -128:
            count = 1 - header
            if idx >= limit:
                raise ValueError("Truncated PackBits repeat byte.")
            out.extend(bytes([data[idx]]) * count)
            idx += 1
    if len(out) != expected_len:
        raise ValueError(
            f"Decoded PackBits scanline length {len(out)} does not match expected {expected_len}."
        )
    return bytes(out)


def _packbits_rows_consumed(
    buf: np.ndarray, starts: np.ndarray, ends: np.ndarray, width: int
) -> np.ndarray:
    """
    Walk every PackBits row of a channel at once (NumPy, one packet per row per step) with
    exactly the rules of `packbits_decode_bytes`: each row must decode to `width` bytes and
    never read past its own end. Returns where each row's packets stopped.
    """
    pos = starts.copy()
    out = np.zeros(starts.shape[0], dtype=np.int64)
    active = np.flatnonzero((pos < ends) & (out < width))
    while active.size:
        p = pos[active]
        hdr = buf[p].astype(np.int64)
        lit = hdr >= 0
        noop = hdr == -128
        count = np.where(lit, hdr + 1, np.where(noop, 0, 1 - hdr))
        nxt = p + np.where(lit, 1 + count, np.where(noop, 1, 2))
        if bool(np.any(nxt > ends[active])):
            raise ValueError("Truncated PackBits run.")
        pos[active] = nxt
        out[active] += count
        active = active[(nxt < ends[active]) & (out[active] < width)]
    if bool(np.any(out != width)):
        bad = int(np.flatnonzero(out != width)[0])
        raise ValueError(
            f"Decoded PackBits scanline length {int(out[bad])} does not match expected {width}."
        )
    return pos


def decode_packbits_plane(
    data: bytes | memoryview, start: int, row_lens: Sequence[int], *, height: int, width: int
) -> np.ndarray:
    """
    Strictly decode `height` PackBits scanlines stored back to back from `data[start:]`.

    Every row is checked on its own (see `_packbits_rows_consumed`); the pixels are then
    decoded in one pass by Pillow's C PackBits decoder: the same bytes as decoding row by
    row, about a hundred times faster on print-size files.
    """
    if len(row_lens) != height:
        raise ValueError("PackBits row count does not match the plane height.")
    if height == 0 or width == 0:
        return np.zeros((height, width), dtype=np.uint8)
    lens = np.asarray(row_lens, dtype=np.int64)
    total = int(lens.sum())
    if start < 0 or start + total > len(data):
        raise ValueError("Truncated PackBits scanline.")
    starts = np.concatenate(([0], np.cumsum(lens)[:-1])).astype(np.int64)
    ends = starts + lens
    buf = np.frombuffer(data, dtype=np.int8, count=total, offset=start)
    stops = _packbits_rows_consumed(buf, starts, ends, width)
    if bool(np.all(stops == ends)):
        packed = bytes(data[start : start + total])
    else:  # bytes after a full row are ignored, as the row-by-row decoder does
        packed = b"".join(
            bytes(data[start + int(a) : start + int(b)])
            for a, b in zip(starts, stops, strict=True)
        )
    plane = Image.frombytes("L", (width, height), packed, "packbits", "L")
    return np.array(plane, dtype=np.uint8)


def validate_packbits_plane(
    data: bytes | memoryview, start: int, row_lens: Sequence[int], *, height: int, width: int
) -> None:
    """Check `height` PackBits scanlines like `decode_packbits_plane`, without decoding."""
    if len(row_lens) != height:
        raise ValueError("PackBits row count does not match the plane height.")
    if height == 0 or width == 0:
        return
    lens = np.asarray(row_lens, dtype=np.int64)
    total = int(lens.sum())
    if start < 0 or start + total > len(data):
        raise ValueError("Truncated PackBits scanline.")
    starts = np.concatenate(([0], np.cumsum(lens)[:-1])).astype(np.int64)
    buf = np.frombuffer(data, dtype=np.int8, count=total, offset=start)
    _packbits_rows_consumed(buf, starts, starts + lens, width)


def _encode_constant_packbits_row(value: int, width: int) -> bytes:
    """Fast PackBits encoder for an all-constant scanline of `width` bytes."""
    if width <= 0:
        return b""
    out = bytearray()
    remaining = width
    bval = value & 0xFF
    while remaining > 0:
        chunk = min(128, remaining)
        if chunk == 1:
            out.append(0)
            out.append(bval)
        else:
            out.append((257 - chunk) & 0xFF)
            out.append(bval)
        remaining -= chunk
    return bytes(out)


def _encode_packbits_from_mask_row(mask_row: np.ndarray, *, true_val: int) -> bytes:
    """Encode a boolean mask scanline (`true_val` where True, `0` where False) via NumPy runs."""
    width = int(mask_row.shape[0])
    if width == 0:
        return b""
    true_byte = true_val & 0xFF
    if true_byte == 0:
        return _encode_constant_packbits_row(0, width)
    return _encode_packbits_scanline_uint8(
        np.where(mask_row, np.uint8(true_byte), np.uint8(0)).astype(np.uint8, copy=False)
    )


def _encode_packbits_scanline_uint8(row: np.ndarray) -> bytes:
    """
    Fast NumPy-assisted PackBits encoder for an arbitrary 1D uint8 scanline.

    Runs of 3+ bytes (or 2 with no literal pending) become repeat packets; everything else is
    copied as literal spans straight from the row, never byte by byte.
    """
    width = int(row.shape[0])
    if width == 0:
        return b""
    first_val = int(row[0])
    if bool(np.all(row == first_val)):
        return _encode_constant_packbits_row(first_val, width)

    diffs = np.flatnonzero(row[1:] != row[:-1]) + 1
    starts = np.concatenate((np.zeros(1, dtype=np.int64), diffs)).tolist()
    ends = np.concatenate((diffs, np.full(1, width, dtype=np.int64))).tolist()
    data = np.ascontiguousarray(row, dtype=np.uint8).tobytes()

    out = bytearray()
    lit_start = 0
    lit_len = 0
    for start, end in zip(starts, ends, strict=True):
        run_len = end - start
        if run_len >= 3 or (run_len == 2 and lit_len == 0):
            while lit_len > 0:
                chunk = min(128, lit_len)
                out.append(chunk - 1)
                out += data[lit_start : lit_start + chunk]
                lit_start += chunk
                lit_len -= chunk
            val = data[start]
            full, rest = divmod(run_len, 128)
            if full:
                out += bytes((129, val)) * full
            if rest >= 2:
                out.append(257 - rest)
                out.append(val)
            elif rest == 1:
                lit_start, lit_len = end - 1, 1
        else:
            if lit_len == 0:
                lit_start = start
            lit_len += run_len
    while lit_len > 0:
        chunk = min(128, lit_len)
        out.append(chunk - 1)
        out += data[lit_start : lit_start + chunk]
        lit_start += chunk
        lit_len -= chunk
    return bytes(out)


def _encode_layer_channels_packbits(
    mask_crop: np.ndarray | None,
    *,
    rgb_r: int,
    rgb_g: int,
    rgb_b: int,
    constant_alpha: int | None = None,
) -> dict[int, bytes]:
    """
    Encode channel payloads keyed by Photoshop Channel ID (-1=Alpha, 0=R, 1=G, 2=B).

    Empty layers (`mask_crop is None`) emit valid raw 0-length channel blocks (`0x0000`).
    """
    if mask_crop is None:
        empty_block = struct.pack(">H", 0)
        return {-1: empty_block, 0: empty_block, 1: empty_block, 2: empty_block}

    bh, bw = int(mask_crop.shape[0]), int(mask_crop.shape[1])
    if constant_alpha is not None:
        a_const = _encode_constant_packbits_row(constant_alpha, bw)
        r_const = _encode_constant_packbits_row(rgb_r, bw)
        g_const = _encode_constant_packbits_row(rgb_g, bw)
        b_const = _encode_constant_packbits_row(rgb_b, bw)
        result: dict[int, bytes] = {}
        for ch_id, row_blob in ((-1, a_const), (0, r_const), (1, g_const), (2, b_const)):
            header_table = struct.pack(f">H{bh}H", 1, *([len(row_blob)] * bh))
            result[ch_id] = header_table + (row_blob * bh)
        return result

    is_soft = mask_crop.dtype == np.uint8 and bool(np.any((mask_crop > 0) & (mask_crop < 255)))
    if is_soft:
        row_bool = mask_crop > 0
        encoded = {
            -1: _encode_packbits_channel_blob(mask_crop),
            0: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_r), np.uint8(0))),
            1: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_g), np.uint8(0))),
            2: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_b), np.uint8(0))),
        }
        del row_bool
        return encoded

    row_bool = mask_crop > 0
    return {
        -1: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(255), np.uint8(0))),
        0: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_r), np.uint8(0))),
        1: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_g), np.uint8(0))),
        2: _encode_packbits_channel_blob(np.where(row_bool, np.uint8(rgb_b), np.uint8(0))),
    }


def _pack_image_resource_block(resource_id: int, payload: bytes) -> bytes:
    """Wrap an `8BIM` Image Resource block with empty Pascal name and even-byte padding."""
    block = PSD_RESOURCE_SIG + struct.pack(">HBB I", resource_id, 0, 0, len(payload)) + payload
    if len(block) % 2:
        block += b"\x00"
    return block


def _build_image_resources(
    dpi_x: float | None,
    dpi_y: float | None,
    *,
    extra_blocks: Sequence[tuple[int, bytes]] = (),
) -> bytes:
    """Build Image Resources section with optional ResolutionInfo (`0x03ED`) and spot blocks."""
    buf = io.BytesIO()
    if dpi_x is not None and dpi_y is not None and dpi_x > 0 and dpi_y > 0:
        h_res_fixed = max(1, round(float(dpi_x) * 65536.0))
        v_res_fixed = max(1, round(float(dpi_y) * 65536.0))
        # ResolutionInfo: hRes(4), hResUnit=1 ppi(2), widthUnit=1 in(2),
        # vRes(4), vResUnit=1, hUnit=1
        res_data = struct.pack(">IHH IHH", h_res_fixed, 1, 1, v_res_fixed, 1, 1)
        buf.write(_pack_image_resource_block(PSD_RESOURCE_RESOLUTION_INFO, res_data))

    for res_id, payload in extra_blocks:
        buf.write(_pack_image_resource_block(res_id, payload))

    blocks_bytes = buf.getvalue()
    return struct.pack(">I", len(blocks_bytes)) + blocks_bytes


def _validate_psd_canvas(
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
) -> None:
    """Validate PSD dimensions and non-empty separation plates."""
    if canvas_width <= 0 or canvas_height <= 0 or not plates:
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message="PSD export requires positive canvas dimensions and at least one plate.",
        )
    if canvas_width > PSD_MAX_DIMENSION_PX or canvas_height > PSD_MAX_DIMENSION_PX:
        raise SeparationEngineError(
            code="PSD_DIMENSIONS_EXCEED_LIMIT",
            message=(
                f"Canvas size ({canvas_width}x{canvas_height}) exceeds standard PSD limit "
                f"({PSD_MAX_DIMENSION_PX}x{PSD_MAX_DIMENSION_PX} px)."
            ),
        )


_SPOOL_MAX_BYTES = 8 * 1024 * 1024
_STREAM_COPY_BYTES = 1024 * 1024


def _alloc_work_array(
    shape: tuple[int, ...],
    dtype: np.dtype[Any] | type[Any],
    *,
    fill_value: float,
    tmp_dir: str | Path,
    use_memmap: bool,
    tag: str,
) -> np.ndarray:
    """Allocate a working array on heap when small or as a disk-backed memmap when >16 MP."""
    if not use_memmap:
        if fill_value == 0:
            return np.zeros(shape, dtype=dtype)
        return np.full(shape, fill_value, dtype=dtype)
    path = Path(tmp_dir) / f"{tag}.bin"
    mm = np.memmap(path, dtype=dtype, mode="w+", shape=shape)
    if fill_value == 0:
        # Fresh memmap files are zero-initialized by the OS; explicit chunked zero keeps parity.
        mm.flush()
    else:
        rows = max(64, min(512, 4_000_000 // max(1, int(shape[1]) if len(shape) > 1 else 1)))
        for y0 in range(0, int(shape[0]), rows):
            y1 = min(int(shape[0]), y0 + rows)
            mm[y0:y1] = fill_value
        mm.flush()
    return mm


def _close_work_array(arr: np.ndarray | None) -> None:
    if arr is None:
        return
    mm = getattr(arr, "_mmap", None)
    if mm is not None and not getattr(mm, "closed", False):
        mm.close()


def _check_classic_psd_size(total_bytes: int) -> None:
    if total_bytes > PSD_MAX_CLASSIC_BYTES:
        raise SeparationEngineError(
            code="PSD_FILE_TOO_LARGE",
            message=(
                f"Estimated PSD output ({total_bytes / 1_000_000_000:.2f} GB) exceeds Adobe "
                "classic PSD (8BPS v1) 2 GB safety limit. Enter the artwork's real source DPI, "
                "use 1-bit engraving TIFF screens, or choose a lower output DPI."
            ),
        )


def _copy_file_span(src: IO[bytes], dst: IO[bytes], offset: int, length: int) -> None:
    """Copy a byte span sequentially between file-like objects using a 1 MiB buffer."""
    src.seek(offset)
    remaining = length
    while remaining > 0:
        chunk = src.read(min(_STREAM_COPY_BYTES, remaining))
        if not chunk:
            break
        dst.write(chunk)
        remaining -= len(chunk)


def _encode_packbits_plane_c(
    plane: np.ndarray,
    row_lengths: list[int],
    dst: IO[bytes] | None = None,
    out_rows: list[bytes] | None = None,
) -> bool:
    """
    Encode a 2D uint8 plane as Adobe PackBits scanlines via Pillow/libtiff C strips.

    Returns False without mutating `row_lengths`, `dst`, or `out_rows` if single-row
    TIFF strip layout is unavailable, so callers fall back safely to Python RLE.
    """
    if plane.ndim != 2:
        raise ValueError("PackBits plane must be 2D.")
    h, w = int(plane.shape[0]), int(plane.shape[1])
    if h == 0:
        return True
    if w == 0:
        row_lengths.extend([0] * h)
        if out_rows is not None:
            out_rows.extend([b""] * h)
        return True

    first_val = int(plane[0, 0])
    if bool(np.all(plane == first_val)):
        row_enc = _encode_constant_packbits_row(first_val, w)
        row_lengths.extend([len(row_enc)] * h)
        if dst is not None:
            block = row_enc * min(h, 256)
            full, rem = divmod(h, 256)
            for _ in range(full):
                dst.write(block)
            if rem:
                dst.write(row_enc * rem)
        if out_rows is not None:
            out_rows.extend([row_enc] * h)
        return True

    plane_u8 = (
        plane
        if (plane.dtype == np.uint8 and plane.flags.c_contiguous)
        else np.ascontiguousarray(plane, dtype=np.uint8)
    )
    buf = io.BytesIO()
    try:
        Image.fromarray(plane_u8).save(
            buf, format="TIFF", compression="packbits", tiffinfo={278: 1}
        )
        if plane_u8 is not plane:
            del plane_u8
        buf.seek(0)
        with Image.open(buf) as tif:
            tags = getattr(tif, "tag_v2", None)
            if tags is None:
                return False
            raw_offs = tags.get(273)
            raw_cnts = tags.get(279)
            rps = tags.get(278)
        if raw_offs is None or raw_cnts is None or rps not in (1, (1,)):
            return False
        offs = (raw_offs,) if isinstance(raw_offs, int) else tuple(raw_offs)
        cnts = (raw_cnts,) if isinstance(raw_cnts, int) else tuple(raw_cnts)
        if len(offs) != h or len(cnts) != h:
            return False
        mv = buf.getbuffer()
        try:
            mv_len = len(mv)
            if any(
                off < 0 or cnt < 0 or off + cnt > mv_len
                for off, cnt in zip(offs, cnts, strict=True)
            ):
                return False
            if dst is not None:
                contiguous = all(offs[i] + cnts[i] == offs[i + 1] for i in range(h - 1))
                if contiguous:
                    total_span = offs[-1] + cnts[-1] - offs[0]
                    dst.write(mv[offs[0] : offs[0] + total_span])
                else:
                    for off, cnt in zip(offs, cnts, strict=True):
                        dst.write(mv[off : off + cnt])
            if out_rows is not None:
                for off, cnt in zip(offs, cnts, strict=True):
                    out_rows.append(bytes(mv[off : off + cnt]))
            row_lengths.extend(cnts)
            return True
        finally:
            mv.release()
    except Exception:
        return False
    finally:
        buf.close()


def _encode_packbits_channel_blob(plane: np.ndarray) -> bytes:
    """Encode a 2D uint8 plane into one PSD channel payload (compression + lengths + rows)."""
    bh = int(plane.shape[0])
    buf = io.BytesIO()
    buf.write(struct.pack(">H", 1))
    buf.write(b"\x00" * (bh * 2))
    row_lengths: list[int] = []
    _encode_packbits_plane_to_stream(plane, row_lengths, buf)
    buf.seek(2)
    buf.write(struct.pack(f">{bh}H", *row_lengths))
    blob = buf.getvalue()
    buf.close()
    return blob


def _encode_packbits_plane_to_stream(
    plane: np.ndarray,
    row_lengths: list[int],
    dst: IO[bytes],
) -> None:
    """PackBits-encode an 8-bit plane directly to a stream, deduping consecutive identical rows."""
    if _encode_packbits_plane_c(plane, row_lengths, dst=dst):
        return
    prev_key: bytes | None = None
    prev_enc = b""
    for y in range(int(plane.shape[0])):
        row = plane[y]
        key = row.tobytes()
        if key != prev_key:
            prev_enc = _encode_packbits_scanline_uint8(row)
            prev_key = key
        row_lengths.append(len(prev_enc))
        dst.write(prev_enc)


def _encode_bool_plane_to_stream(
    plane: np.ndarray,
    *,
    true_val: int,
    row_lengths: list[int],
    dst: IO[bytes],
) -> None:
    """PackBits-encode a boolean plane directly to a stream."""
    u8 = np.where(plane, np.uint8(true_val & 0xFF), np.uint8(0))
    _encode_packbits_plane_to_stream(u8, row_lengths, dst)
    del u8


def _encode_packbits_plane_rows(
    plane: np.ndarray,
    row_lengths: list[int],
    encoded_rows: list[bytes],
) -> None:
    """Encode a 2D uint8 plane scanline-by-scanline into PackBits RLE with row deduplication."""
    if _encode_packbits_plane_c(plane, row_lengths, out_rows=encoded_rows):
        return
    height = int(plane.shape[0])
    prev_row_bytes: bytes | None = None
    prev_enc: bytes = b""
    for y in range(height):
        row_arr = plane[y]
        rk = row_arr.tobytes()
        if prev_row_bytes is not None and rk == prev_row_bytes:
            enc = prev_enc
        else:
            enc = _encode_packbits_scanline_uint8(row_arr)
            prev_row_bytes = rk
            prev_enc = enc
        row_lengths.append(len(enc))
        encoded_rows.append(enc)


def _composite_plate_alpha_over(
    comp_rgba: np.ndarray,
    comp_f: np.ndarray | None,
    comp_a_f: np.ndarray | None,
    mask_u8: np.ndarray,
    plate: PsdLayerSpec,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Composite a single visible plate over an RGBA backdrop buffer."""
    has_soft = bool(np.any((mask_u8 > 0) & (mask_u8 < 255)))
    if has_soft and comp_f is None:
        comp_f = comp_rgba[:, :, :3].astype(np.float32)
        comp_a_f = comp_rgba[:, :, 3].astype(np.float32) / 255.0
    if comp_f is not None and comp_a_f is not None:
        af = (mask_u8.astype(np.float32) / 255.0)[:, :, None]
        lrgb = np.array([plate.rgb_r, plate.rgb_g, plate.rgb_b], dtype=np.float32)[None, None, :]
        comp_f = lrgb * af + comp_f * (1.0 - af)
        comp_a_f = af[:, :, 0] + comp_a_f * (1.0 - af[:, :, 0])
    elif np.any(mask_u8 > 0):
        comp_rgba[mask_u8 > 0] = [
            int(plate.rgb_r),
            int(plate.rgb_g),
            int(plate.rgb_b),
            255,
        ]
    return comp_f, comp_a_f


def _encode_pascal_name_padded4(name: str) -> bytes:
    """Encode legacy Pascal string (`<= 31` bytes ASCII) padded cleanly to a 4-byte multiple."""
    ascii_bytes = name.encode("ascii", errors="replace")[:31]
    raw = bytes([len(ascii_bytes)]) + ascii_bytes
    pad = (4 - (len(raw) % 4)) % 4
    return raw + (b"\x00" * pad)


def _encode_luni_block(name: str) -> bytes:
    """Encode Photoshop `luni` UTF-16BE Unicode layer name extra-data block."""
    utf16 = name.encode("utf-16-be")
    char_count = len(utf16) // 2
    payload = struct.pack(">I", char_count) + utf16
    if len(payload) % 4:
        payload += b"\x00" * (4 - (len(payload) % 4))
    return PSD_RESOURCE_SIG + b"luni" + struct.pack(">I", len(payload)) + payload


def _encode_lyid_block(layer_id: int) -> bytes:
    """Encode monotonic Layer ID (`lyid`) extra-data block."""
    return PSD_RESOURCE_SIG + b"lyid" + struct.pack(">II", 4, layer_id)


def _format_layer_display_name(idx: int, name: str, colour_hex: str) -> str:
    clean_name = name.strip() or f"Plate {idx + 1}"
    hex_str = colour_hex.strip().upper()
    if hex_str and hex_str not in clean_name.upper():
        return f"{idx + 1}. {clean_name} ({hex_str})"[:120]
    return f"{idx + 1}. {clean_name}"[:120]


def build_layered_rgb_psd(
    *,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    include_background_reference: bool = False,
) -> bytes:
    """
    Serialize aligned separation masks into an 8-bit Layered RGB PSD (`8BPS`) binary.

    Layers are ordered top-to-bottom in Photoshop's Layers panel according to `sort_order`,
    preserving pixel registration at `(0, 0)`, visibility flags, Unicode layer names, optional
    DPI metadata, and a reconstructed merged composite image section.
    """
    _validate_psd_canvas(canvas_width, canvas_height, plates)

    ordered_top_to_bottom = sorted(plates, key=lambda p: p.sort_order)
    # Bottom-to-top binary layer order so sort_order=0 sits at the top of Photoshop's Layers panel.
    layer_build_sequence: list[tuple[str, int, int, int, bool, np.ndarray | None, bool]] = []

    comp_rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    comp_f: np.ndarray | None = None
    comp_a_f: np.ndarray | None = None
    if include_background_reference:
        comp_rgba[:, :] = [255, 255, 255, 255]
        layer_build_sequence.append(
            ("Reference Background (White)", 255, 255, 255, True, None, True)
        )

    # Decode bottom-to-top to composite accurately and encode tight layer channels sequentially.
    for orig_idx in range(len(ordered_top_to_bottom) - 1, -1, -1):
        plate = ordered_top_to_bottom[orig_idx]
        mask_u8 = decode_plate_mask_alpha_png(
            plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        if plate.is_visible:
            comp_f, comp_a_f = _composite_plate_alpha_over(
                comp_rgba, comp_f, comp_a_f, mask_u8, plate
            )

        display_name = _format_layer_display_name(orig_idx, plate.name, plate.colour_hex)
        layer_build_sequence.append(
            (
                display_name,
                int(plate.rgb_r),
                int(plate.rgb_g),
                int(plate.rgb_b),
                bool(plate.is_visible),
                mask_u8,
                False,
            )
        )

    if comp_f is not None and comp_a_f is not None:
        comp_rgba[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
        comp_rgba[:, :, 3] = np.clip(np.rint(comp_a_f * 255.0), 0, 255).astype(np.uint8)
        del comp_f, comp_a_f

    # Encode per-layer records & channels sequentially, freeing decoded masks immediately.
    encoded_records: list[tuple[bytes, list[bytes]]] = []
    for layer_num, (
        layer_name,
        rgb_r,
        rgb_g,
        rgb_b,
        is_visible,
        layer_mask,
        is_solid_bg,
    ) in enumerate(layer_build_sequence, start=1):
        if is_solid_bg:
            top, left, bottom, right = 0, 0, canvas_height, canvas_width
            full_dummy = np.empty((canvas_height, canvas_width), dtype=bool)
            ch_map = _encode_layer_channels_packbits(
                full_dummy,
                rgb_r=rgb_r,
                rgb_g=rgb_g,
                rgb_b=rgb_b,
                constant_alpha=255,
            )
            del full_dummy
        elif layer_mask is not None and np.any(layer_mask):
            ys, xs = np.nonzero(layer_mask)
            top = int(ys.min())
            bottom = int(ys.max()) + 1
            left = int(xs.min())
            right = int(xs.max()) + 1
            mask_crop = np.ascontiguousarray(layer_mask[top:bottom, left:right])
            del ys, xs, layer_mask
            ch_map = _encode_layer_channels_packbits(
                mask_crop,
                rgb_r=rgb_r,
                rgb_g=rgb_g,
                rgb_b=rgb_b,
            )
            del mask_crop
        else:
            top = left = bottom = right = 0
            if layer_mask is not None:
                del layer_mask
            ch_map = _encode_layer_channels_packbits(None, rgb_r=0, rgb_g=0, rgb_b=0)

        # Standard RGBA order (0=R, 1=G, 2=B, -1=Transparency) matches Channel ID lookups cleanly.
        ch_order = (0, 1, 2, -1)
        ch_blobs = [ch_map[ch_id] for ch_id in ch_order]

        extra_data = (
            struct.pack(">II", 0, 0)  # empty layer mask data + empty blending ranges
            + _encode_pascal_name_padded4(layer_name)
            + _encode_luni_block(layer_name)
            + _encode_lyid_block(layer_num)
        )
        # Photoshop flags bit 1 (0x02) = invisible/hidden (0 = visible)
        flags = 0 if is_visible else 0x02

        rec = io.BytesIO()
        rec.write(struct.pack(">4iH", top, left, bottom, right, len(ch_order)))
        for ch_id, blob in zip(ch_order, ch_blobs, strict=True):
            rec.write(struct.pack(">hI", ch_id, len(blob)))
        rec.write(PSD_RESOURCE_SIG)
        rec.write(b"norm")
        rec.write(struct.pack(">4B", 255, 0, flags, 0))
        rec.write(struct.pack(">I", len(extra_data)))
        rec.write(extra_data)

        encoded_records.append((rec.getvalue(), ch_blobs))

    layer_info_buf = io.BytesIO()
    # Negative layer count indicates the 4th merged composite channel stores transparency.
    layer_info_buf.write(struct.pack(">h", -len(encoded_records)))
    for rec_bytes, _ in encoded_records:
        layer_info_buf.write(rec_bytes)
    for _, ch_blobs in encoded_records:
        for blob in ch_blobs:
            layer_info_buf.write(blob)

    layer_info_bytes = layer_info_buf.getvalue()
    if len(layer_info_bytes) % 2:
        layer_info_bytes += b"\x00"

    layer_and_mask_buf = io.BytesIO()
    layer_and_mask_buf.write(struct.pack(">I", len(layer_info_bytes)))
    layer_and_mask_buf.write(layer_info_bytes)
    layer_and_mask_buf.write(struct.pack(">I", 0))  # global layer mask info length = 0
    layer_and_mask_bytes = layer_and_mask_buf.getvalue()

    # Encode merged Image Data section (channels 0=R, 1=G, 2=B, 3=A in PackBits RLE)
    merged_row_lengths: list[int] = []
    merged_rows: list[bytes] = []
    for ch_idx in range(4):
        _encode_packbits_plane_rows(comp_rgba[:, :, ch_idx], merged_row_lengths, merged_rows)
    del comp_rgba

    final_buf = io.BytesIO()
    final_buf.write(
        struct.pack(
            ">4sH6sHIIHH",
            PSD_SIGNATURE,
            PSD_VERSION,
            b"\x00" * 6,
            4,
            canvas_height,
            canvas_width,
            8,
            PSD_COLOR_MODE_RGB,
        )
    )
    final_buf.write(struct.pack(">I", 0))  # Color Mode Data length
    final_buf.write(_build_image_resources(dpi_x, dpi_y))
    final_buf.write(struct.pack(">I", len(layer_and_mask_bytes)))
    final_buf.write(layer_and_mask_bytes)
    final_buf.write(struct.pack(">H", 1))  # Compression = PackBits RLE
    final_buf.write(struct.pack(f">{len(merged_row_lengths)}H", *merged_row_lengths))
    for enc_row in merged_rows:
        final_buf.write(enc_row)

    return final_buf.getvalue()


PRINT_PSD_PAPER_LAYER_NAME = "Paper (white)"
PRINT_PSD_SPOT_SOLIDITY = 100
# `lspf` protection flags (Photoshop 6+): bit 0 transparency, bit 1 pixels, bit 2 position.
_LSPF_LOCK_POSITION = 0x04
_LSPF_LOCK_ALL = 0x07
# Smooth layer edges: scale (output pixels) of the smoothed outline the anti-aliasing is
# drawn from. 1.5 px at 300 dpi is 0.13 mm, below what a rotary screen can resolve.
PRINT_PSD_EDGE_SIGMA = 1.5
# Inside a screen, only pixels the smoothed outline really cuts are softened: real corners,
# small dots and thin lines (whose blurred value stays below this) keep full ink.
_EDGE_INSIDE_MIN_BLUR = 0.45
# Tiles (output pixels) the soft edges are worked out in; all-ink or all-bare tiles are skipped.
_EDGE_TILE = 128
# Gradient direction -> 8-neighbour step: |component| above cos(67.5 deg) moves one pixel.
_EDGE_STEP_GAIN = 1.0 / (2.0 * 0.38268343)
# Fine detail keeps hard edges: a screen's inside is softened only where the feature is at
# least ~7 px wide (local distance to background >= 3.5), and its soft edge never reaches
# into a gap narrower than ~5 px (local distance to the ink < 2.5).
_EDGE_MIN_FEATURE_HALF_WIDTH = 3.5
_EDGE_MIN_GAP_HALF_WIDTH = 2.5
_WIN5 = np.ones((5, 5), dtype=np.uint8)
_WIN7 = np.ones((7, 7), dtype=np.uint8)


class _SoftMaskFoundError(Exception):
    """Internal signal: a plate carries soft alpha, so the print PSD needs a partition."""


@dataclass(frozen=True)
class _LayerTints:
    """Screen pixels whose layer colour is blended toward the ink beneath (canvas coords)."""

    ys: np.ndarray
    xs: np.ndarray
    rgb: np.ndarray  # (k, 3) uint8


_NO_TINTS = _LayerTints(
    ys=np.zeros(0, dtype=np.int32),
    xs=np.zeros(0, dtype=np.int32),
    rgb=np.zeros((0, 3), dtype=np.uint8),
)


def _neighbour(m: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """`out[y, x] = m[y + dy, x + dx]`, False beyond the array."""
    h, w = m.shape
    out = np.zeros_like(m)
    ys, ye = max(0, -dy), min(h, h - dy)
    xs, xe = max(0, -dx), min(w, w - dx)
    out[ys:ye, xs:xe] = m[ys + dy : ye + dy, xs + dx : xe + dx]
    return out


def _near_outline_corners(m: np.ndarray) -> np.ndarray:
    """Within 2 px of a pixel of `m` that has background on two adjacent sides."""
    o = ~m
    corners = (
        m
        & (_neighbour(o, -1, 0) | _neighbour(o, 1, 0))
        & (_neighbour(o, 0, -1) | _neighbour(o, 0, 1))
    )
    return cv2.dilate(corners.astype(np.uint8), _WIN5).astype(bool)


def _local_half_width(m: np.ndarray) -> np.ndarray:
    """Largest distance to the background within 3 px: about half the local feature width."""
    dist = cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5)
    return cv2.dilate(dist, _WIN7)


def _soft_layer_alpha(
    mask: np.ndarray,
    *,
    rank: int,
    owner_rank: np.ndarray,
    rank_rgb: np.ndarray,
    sigma: float = PRINT_PSD_EDGE_SIGMA,
) -> tuple[np.ndarray, _LayerTints]:
    """
    Anti-aliased layer alpha for one screen that still thresholds to exactly that screen.

    The screen's staircase outline is smoothed (Gaussian of `sigma` px) and each pixel gets
    its coverage by the smooth outline, under one rule: ``alpha >= 128`` exactly on the
    screen and ``alpha <= 127`` everywhere else, so "50 % of the layer" is the screen itself.

    - Outside the screen, where this layer lies above everything covering the pixel, the
      coverage (capped below 50 %) is drawn over the ink or paper beneath.
    - Inside, where the smooth outline cuts a pixel this layer tops, the share of the
      neighbour across the edge is shown: paper by lowering alpha (never under 128), a lower
      ink by blending the layer colour toward it (alpha stays 255). A neighbour above draws
      its own soft edge here.
    - Only staircase steps are softened: the inside next to a notch of the outline, the
      outside next to a step's corner. Straight edges on the pixel grid and real corners stay
      hard; so do the insides of dots and lines under ~7 px wide, and gaps under ~5 px wide
      are never filled, so fine detail is never washed out.
    """
    h, w = mask.shape
    alpha = np.zeros((h, w), dtype=np.uint8)
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return alpha, _NO_TINTS
    cols = np.flatnonzero(mask.any(axis=0))
    # Context every window keeps around the tile it decides: the blur and gradient (radius 7
    # at sigma 1.5), the outline-corner test (3) and the half-width test (3 + 3.5) all see
    # the same pixels they would on the whole canvas, so tiling never changes a value.
    pad = int(np.ceil(4.0 * sigma)) + 2
    x0, x1 = max(0, int(cols[0]) - pad), min(w, int(cols[-1]) + 1 + pad)
    r0, r1 = max(0, int(rows[0]) - pad), min(h, int(rows[-1]) + 1 + pad)
    rgb_self = rank_rgb[rank].astype(np.float32)
    tint_ys: list[np.ndarray] = []
    tint_xs: list[np.ndarray] = []
    tint_rgb: list[np.ndarray] = []
    tile = _EDGE_TILE
    for ty0 in range(r0, r1, tile):
        ty1 = min(r1, ty0 + tile)
        h0, h1 = max(0, ty0 - pad), min(h, ty1 + pad)
        for tx0 in range(x0, x1, tile):
            tx1 = min(x1, tx0 + tile)
            w0, w1 = max(x0, tx0 - pad), min(x1, tx1 + pad)
            m = mask[h0:h1, w0:w1]
            # A window that is all ink or all bare has no outline to soften: its tile is
            # exactly the screen (alpha 255 / 0). Most of a print-size canvas is like that.
            if not m.any():
                continue
            if m.all():
                alpha[ty0:ty1, tx0:tx1] = 255
                continue
            a, tint = _soft_alpha_window(
                m,
                owner_rank[h0:h1, w0:w1],
                rank=rank,
                rgb_self=rgb_self,
                rank_rgb=rank_rgb,
                sigma=sigma,
                core=(ty0 - h0, ty1 - h0, tx0 - w0, tx1 - w0),
            )
            alpha[ty0:ty1, tx0:tx1] = a
            if tint is not None:
                tint_ys.append((tint[0] + h0).astype(np.int32))
                tint_xs.append((tint[1] + w0).astype(np.int32))
                tint_rgb.append(tint[2])
    if not tint_ys:
        return alpha, _NO_TINTS
    ys_all = np.concatenate(tint_ys)
    xs_all = np.concatenate(tint_xs)
    key = ys_all.astype(np.int64) * w + xs_all
    order = np.argsort(key)
    del key
    return alpha, _LayerTints(
        ys=ys_all[order], xs=xs_all[order], rgb=np.concatenate(tint_rgb)[order]
    )


def _soft_alpha_window(
    m: np.ndarray,
    orank: np.ndarray,
    *,
    rank: int,
    rgb_self: np.ndarray,
    rank_rgb: np.ndarray,
    sigma: float,
    core: tuple[int, int, int, int],
) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray] | None]:
    """Soft alpha (and lower-ink tints) of one window's core; see `_soft_layer_alpha`."""
    c0, c1, k0, k1 = core
    s = cv2.GaussianBlur(
        m.astype(np.float32),
        (0, 0),
        sigmaX=sigma,
        sigmaY=sigma,
        borderType=cv2.BORDER_REPLICATE,
    )
    gx = cv2.Sobel(s, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(s, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    g = np.sqrt(gx * gx + gy * gy)
    # Pixel coverage by the smooth outline (s = 0.5) from the signed distance to it.
    cov = np.clip(0.5 - (0.5 - s) / np.maximum(g, 1e-3), 0.0, 1.0)
    a = np.where(m, np.uint8(255), np.uint8(0))

    outside = ~m & (orank < rank) & (cov >= 0.5 / 255.0)
    outside &= _near_outline_corners(m)
    if outside.any():  # the distance test is the costly one: only run it when it matters
        outside &= _local_half_width(~m) >= _EDGE_MIN_GAP_HALF_WIDTH
        a[outside] = np.minimum(np.rint(cov[outside] * 255.0), 127).astype(np.uint8)

    interior = (
        _neighbour(m, -1, 0) & _neighbour(m, 1, 0) & _neighbour(m, 0, -1) & _neighbour(m, 0, 1)
    )
    cand = (
        m
        & ~interior
        & (orank == rank)
        & (s >= _EDGE_INSIDE_MIN_BLUR)
        & (cov <= 1.0 - 0.5 / 255.0)
    )
    cand[:c0] = False
    cand[c1:] = False
    cand[:, :k0] = False
    cand[:, k1:] = False
    cand &= _near_outline_corners(~m)
    if cand.any():
        cand &= _local_half_width(m) >= _EDGE_MIN_FEATURE_HALF_WIDTH
    tint: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
    ys, xs = np.nonzero(cand)
    if ys.size:
        gs = np.maximum(g[ys, xs], 1e-6)
        sx = np.clip(np.rint(-gx[ys, xs] / gs * _EDGE_STEP_GAIN), -1, 1).astype(np.int64)
        sy = np.clip(np.rint(-gy[ys, xs] / gs * _EDGE_STEP_GAIN), -1, 1).astype(np.int64)
        ny = np.clip(ys + sy, 0, m.shape[0] - 1)
        nx = np.clip(xs + sx, 0, m.shape[1] - 1)
        nrank = orank[ny, nx].astype(np.int64)
        amount = np.minimum(np.rint((1.0 - cov[ys, xs]) * 255.0), 127).astype(np.int64)
        ok = (amount > 0) & ((sx != 0) | (sy != 0))
        to_paper = ok & (nrank == 0)
        a[ys[to_paper], xs[to_paper]] = (255 - amount[to_paper]).astype(np.uint8)
        below = ok & (nrank > 0) & (nrank < rank)
        if bool(below.any()):
            share = (amount[below].astype(np.float32) / 255.0)[:, None]
            mixed = (1.0 - share) * rgb_self + share * rank_rgb[nrank[below]].astype(np.float32)
            tint = (ys[below], xs[below], np.clip(np.rint(mixed), 0, 255).astype(np.uint8))
    return a[c0:c1, k0:k1], tint


def _composite_soft_layer(
    comp: np.ndarray, alpha: np.ndarray, rgb: tuple[int, int, int], tints: _LayerTints
) -> None:
    """Paint one soft layer over the running composite in place (normal blend, 8-bit)."""
    rows = np.flatnonzero(alpha.any(axis=1))
    if rows.size == 0:
        return
    cols = np.flatnonzero(alpha.any(axis=0))
    t, b, lft, r = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    a = alpha[t:b, lft:r]
    view = comp[t:b, lft:r]
    view[a == 255] = rgb
    if tints.ys.size:
        comp[tints.ys, tints.xs] = tints.rgb
    ys, xs = np.nonzero((a > 0) & (a < 255))
    if ys.size:
        av = a[ys, xs].astype(np.uint32)[:, None]
        base = view[ys, xs].astype(np.uint32)
        ink = np.array(rgb, dtype=np.uint32)[None, :]
        view[ys, xs] = ((base * (255 - av) + ink * av + 127) // 255).astype(np.uint8)


def _encode_soft_layer_channels(
    alpha_crop: np.ndarray,
    *,
    rgb: tuple[int, int, int],
    tint_ys: np.ndarray,
    tint_xs: np.ndarray,
    tint_rgb: np.ndarray,
) -> dict[int, bytes]:
    """
    PackBits channels for a layer with soft alpha and optional per-pixel colour tints.

    The colour channels carry the ink colour across the whole layer box (Photoshop ignores
    colour where alpha is 0), so untinted rows are constant: tiny and fast to encode, and
    resampling the layer can never pull a dark fringe in from transparent pixels.
    """
    bh, bw = int(alpha_crop.shape[0]), int(alpha_crop.shape[1])
    encoded: dict[int, bytes] = {-1: _encode_packbits_channel_blob(alpha_crop)}
    if tint_ys.size == 0:
        for ch in range(3):
            row_enc = _encode_constant_packbits_row(rgb[ch], bw)
            encoded[ch] = struct.pack(f">H{bh}H", 1, *([len(row_enc)] * bh)) + (row_enc * bh)
        return encoded

    tinted_rows, inv_idx = np.unique(tint_ys, return_inverse=True)
    tint_row_map = np.full(bh, -1, dtype=np.int32)
    tint_row_map[tinted_rows] = np.arange(int(tinted_rows.shape[0]), dtype=np.int32)
    tinted_count = int(tinted_rows.shape[0])
    for ch in range(3):
        flat_enc = _encode_constant_packbits_row(rgb[ch], bw)
        flat_len = len(flat_enc)
        plane_t = np.full((tinted_count, bw), rgb[ch], dtype=np.uint8)
        plane_t[inv_idx, tint_xs] = tint_rgb[:, ch]
        t_lens: list[int] = []
        t_chunks: list[bytes] = []
        _encode_packbits_plane_rows(plane_t, t_lens, t_chunks)
        del plane_t

        row_lengths = [
            flat_len if int(ti) < 0 else t_lens[int(ti)] for ti in tint_row_map
        ]
        buf = io.BytesIO()
        buf.write(struct.pack(">H", 1))
        buf.write(struct.pack(f">{bh}H", *row_lengths))
        for ti in tint_row_map:
            t_idx = int(ti)
            buf.write(flat_enc if t_idx < 0 else t_chunks[t_idx])
        t_chunks.clear()
        encoded[ch] = buf.getvalue()
        buf.close()
    return encoded


def _encode_lspf_block(flags: int) -> bytes:
    return PSD_RESOURCE_SIG + b"lspf" + struct.pack(">II", 4, flags)


def _encode_bool_plane_rows(
    plane: np.ndarray,
    *,
    true_val: int,
    row_lengths: list[int],
    encoded_rows: list[bytes],
) -> None:
    """PackBits-encode a boolean plane (`true_val` where True, 0 elsewhere), deduping rows."""
    prev_key: bytes | None = None
    prev_enc = b""
    for y in range(int(plane.shape[0])):
        row = plane[y]
        key = row.tobytes()
        if key != prev_key:
            prev_enc = _encode_packbits_from_mask_row(row, true_val=true_val)
            prev_key = key
        row_lengths.append(len(prev_enc))
        encoded_rows.append(prev_enc)


def _print_layer_record(
    *,
    name: str,
    rgb: tuple[int, int, int],
    is_visible: bool,
    mask: np.ndarray | None,
    layer_id: int,
    canvas_width: int,
    canvas_height: int,
    solid: bool = False,
    lock_flags: int = 0,
    alpha: np.ndarray | None = None,
    tints: _LayerTints = _NO_TINTS,
) -> tuple[bytes, list[bytes]]:
    """
    Encode one RGBA layer record plus its channel payloads (R, G, B, alpha).

    Hard-edged from `mask`, or, when `alpha` (uint8, canvas-sized) is given, soft-edged
    with `tints` overriding the layer colour at those pixels.
    """
    if alpha is not None and bool(alpha.any()):
        rows = np.flatnonzero(alpha.any(axis=1))
        cols = np.flatnonzero(alpha.any(axis=0))
        top, bottom = int(rows[0]), int(rows[-1]) + 1
        left, right = int(cols[0]), int(cols[-1]) + 1
        ch_map = _encode_soft_layer_channels(
            np.ascontiguousarray(alpha[top:bottom, left:right]),
            rgb=rgb,
            tint_ys=tints.ys - top,
            tint_xs=tints.xs - left,
            tint_rgb=tints.rgb,
        )
    elif alpha is not None:
        top = left = bottom = right = 0
        ch_map = _encode_layer_channels_packbits(None, rgb_r=0, rgb_g=0, rgb_b=0)
    elif solid:
        top, left, bottom, right = 0, 0, canvas_height, canvas_width
        ch_map = _encode_layer_channels_packbits(
            np.empty((canvas_height, canvas_width), dtype=bool),
            rgb_r=rgb[0],
            rgb_g=rgb[1],
            rgb_b=rgb[2],
            constant_alpha=255,
        )
    elif mask is not None and bool(mask.any()):
        rows = np.flatnonzero(mask.any(axis=1))
        cols = np.flatnonzero(mask.any(axis=0))
        top, bottom = int(rows[0]), int(rows[-1]) + 1
        left, right = int(cols[0]), int(cols[-1]) + 1
        ch_map = _encode_layer_channels_packbits(
            np.ascontiguousarray(mask[top:bottom, left:right]),
            rgb_r=rgb[0],
            rgb_g=rgb[1],
            rgb_b=rgb[2],
        )
    else:
        top = left = bottom = right = 0
        ch_map = _encode_layer_channels_packbits(None, rgb_r=0, rgb_g=0, rgb_b=0)

    ch_order = (0, 1, 2, -1)
    ch_blobs = [ch_map[ch_id] for ch_id in ch_order]
    extra_data = (
        struct.pack(">II", 0, 0)
        + _encode_pascal_name_padded4(name)
        + _encode_luni_block(name)
        + _encode_lyid_block(layer_id)
        + (_encode_lspf_block(lock_flags) if lock_flags else b"")
    )
    # Flags: bit 0 = transparency protected, bit 1 = hidden.
    flags = (0 if is_visible else 0x02) | (0x01 if lock_flags & 0x01 else 0)
    rec = io.BytesIO()
    rec.write(struct.pack(">4iH", top, left, bottom, right, len(ch_order)))
    for ch_id, blob in zip(ch_order, ch_blobs, strict=True):
        rec.write(struct.pack(">hI", ch_id, len(blob)))
    rec.write(PSD_RESOURCE_SIG)
    rec.write(b"norm")
    rec.write(struct.pack(">4B", 255, 0, flags, 0))
    rec.write(struct.pack(">I", len(extra_data)))
    rec.write(extra_data)
    return rec.getvalue(), ch_blobs


def _soft_plate_partition(
    ordered: Sequence[PsdLayerSpec], canvas_width: int, canvas_height: int
) -> np.ndarray:
    """
    Resolve soft (anti-aliased) plates into one screen per pixel: the ink with the most
    coverage wins, and pixels that are less than half inked stay paper (-1).
    """
    best = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    total = np.zeros((canvas_height, canvas_width), dtype=np.uint16)
    labels = np.full((canvas_height, canvas_width), -1, dtype=np.int16)
    for idx, plate in enumerate(ordered):
        m = decode_plate_mask_alpha_png(
            plate.mask_png_bytes, expected_width=canvas_width, expected_height=canvas_height
        )
        win = m > best
        labels[win] = idx
        best[win] = m[win]
        total += m
        del m, win
    labels[total < 128] = -1
    return labels


def build_layered_rgb_psd_to_file(
    *,
    output_path: Path,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    include_background_reference: bool = False,
) -> Path:
    """Stream `build_layered_rgb_psd` output straight to `output_path` on disk."""
    data = build_layered_rgb_psd(
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        plates=plates,
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        include_background_reference=include_background_reference,
    )
    _check_classic_psd_size(len(data))
    output_path.write_bytes(data)
    return output_path


def build_print_ready_psd_to_file(
    *,
    output_path: Path,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    layer_stack_top_to_bottom: Sequence[int] | None = None,
    spot_solidity: int = PRINT_PSD_SPOT_SOLIDITY,
    soft_layer_edges: bool = True,
    progress: Callable[[float], None] | None = None,
) -> Path:
    """
    Disk-backed streaming variant of `build_print_ready_psd` for 300/600/1200 dpi outputs.

    Uses temporary disk memmaps when the canvas exceeds 16 MP and writes the finished PSD
    directly into `output_path` without holding the whole file in Python RAM.
    """
    _validate_psd_canvas(canvas_width, canvas_height, plates)
    ordered = sorted(plates, key=lambda p: p.sort_order)
    n = len(ordered)
    if 3 + n > PSD_MAX_CHANNELS:
        raise SeparationEngineError(
            code="PSD_CHANNEL_LIMIT_EXCEEDED",
            message=(
                f"Print-ready PSD requires {3 + n} channels, exceeding Photoshop's 8BPS limit "
                f"of {PSD_MAX_CHANNELS} channels."
            ),
        )
    stack = list(layer_stack_top_to_bottom) if layer_stack_top_to_bottom is not None else []
    if sorted(stack) != list(range(n)):
        stack = list(range(n))
    rank = {plate_idx: n - pos for pos, plate_idx in enumerate(stack)}
    rgbs = [(int(p.rgb_r), int(p.rgb_g), int(p.rgb_b)) for p in ordered]
    names = [_format_layer_display_name(i, p.name, p.colour_hex) for i, p in enumerate(ordered)]
    use_memmap = (canvas_width * canvas_height) > _MEMMAP_PIXEL_THRESHOLD

    def _render_to_file(get_mask: Callable[[int], np.ndarray]) -> Path:
        with tempfile.TemporaryDirectory(prefix="ts_psd_") as tmp_dir:
            work_memmaps: list[np.ndarray] = []

            def _alloc(
                shape: tuple[int, ...],
                dtype: np.dtype[Any] | type[Any],
                *,
                fill_value: float,
                tag: str,
            ) -> np.ndarray:
                arr = _alloc_work_array(
                    shape,
                    dtype,
                    fill_value=fill_value,
                    tmp_dir=tmp_dir,
                    use_memmap=use_memmap,
                    tag=tag,
                )
                work_memmaps.append(arr)
                return arr

            try:
                comp: np.ndarray | None = (
                    None
                    if soft_layer_edges
                    else _alloc(
                        (canvas_height, canvas_width, 3), np.uint8, fill_value=255, tag="comp_rgb"
                    )
                )
                comp_rank = (
                    None
                    if soft_layer_edges
                    else _alloc(
                        (canvas_height, canvas_width), np.int16, fill_value=0, tag="comp_rank"
                    )
                )
                owner_rank = (
                    _alloc(
                        (canvas_height, canvas_width), np.int16, fill_value=0, tag="owner_rank"
                    )
                    if soft_layer_edges
                    else None
                )
                has_overlap = False
                spot_lengths: list[int] = []
                layer_spans: dict[int, tuple[bytes, int, int]] = {}
                steps = (2 * n if owner_rank is not None else n) or 1
                done = 0

                def _tick() -> None:
                    nonlocal done
                    done += 1
                    if progress is not None:
                        progress(min(1.0, done / steps))

                with (
                    tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES, dir=tmp_dir) as spot_tmp,
                    tempfile.SpooledTemporaryFile(
                        max_size=_SPOOL_MAX_BYTES, dir=tmp_dir
                    ) as layer_blobs_tmp,
                    tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES, dir=tmp_dir) as comp_tmp,
                ):

                    def _write_layer_span(
                        rec_bytes: bytes, blobs: list[bytes]
                    ) -> tuple[bytes, int, int]:
                        offset = layer_blobs_tmp.tell()
                        total_len = 0
                        for blob in blobs:
                            layer_blobs_tmp.write(blob)
                            total_len += len(blob)
                        blobs.clear()
                        return rec_bytes, offset, total_len

                    for idx, plate in enumerate(ordered):
                        mask = get_mask(idx)
                        if owner_rank is not None:
                            if not has_overlap and bool(np.any((owner_rank > 0) & mask)):
                                has_overlap = True
                            np.maximum(owner_rank, np.int16(rank[idx]), out=owner_rank, where=mask)
                        spot_u8 = np.where(mask, np.uint8(0), np.uint8(255))
                        if owner_rank is not None:
                            del mask
                        _encode_packbits_plane_to_stream(spot_u8, spot_lengths, spot_tmp)
                        del spot_u8
                        if owner_rank is not None:
                            _tick()
                            continue
                        if plate.is_visible and comp is not None and comp_rank is not None:
                            top_here = mask & (comp_rank < rank[idx])
                            comp[top_here] = rgbs[idx]
                            comp_rank[top_here] = rank[idx]
                            del top_here
                        rec_bytes, blobs = _print_layer_record(
                            name=names[idx],
                            rgb=rgbs[idx],
                            is_visible=bool(plate.is_visible),
                            mask=mask,
                            layer_id=idx + 2,
                            canvas_width=canvas_width,
                            canvas_height=canvas_height,
                            lock_flags=_LSPF_LOCK_POSITION,
                        )
                        layer_spans[idx] = _write_layer_span(rec_bytes, blobs)
                        del mask, rec_bytes, blobs
                        _tick()

                    if owner_rank is not None:
                        comp = _alloc(
                            (canvas_height, canvas_width, 3),
                            np.uint8,
                            fill_value=255,
                            tag="comp_soft",
                        )
                        rank_rgb = np.full((n + 1, 3), 255, dtype=np.uint8)
                        for idx in range(n):
                            rank_rgb[rank[idx]] = rgbs[idx]
                        for idx in reversed(stack):
                            mask = (
                                get_mask(idx)
                                if has_overlap
                                else (owner_rank == np.int16(rank[idx]))
                            )
                            alpha, tints = _soft_layer_alpha(
                                mask, rank=rank[idx], owner_rank=owner_rank, rank_rgb=rank_rgb
                            )
                            del mask
                            if ordered[idx].is_visible:
                                _composite_soft_layer(comp, alpha, rgbs[idx], tints)
                            rec_bytes, blobs = _print_layer_record(
                                name=names[idx],
                                rgb=rgbs[idx],
                                is_visible=bool(ordered[idx].is_visible),
                                mask=None,
                                layer_id=idx + 2,
                                canvas_width=canvas_width,
                                canvas_height=canvas_height,
                                lock_flags=_LSPF_LOCK_POSITION,
                                alpha=alpha,
                                tints=tints,
                            )
                            layer_spans[idx] = _write_layer_span(rec_bytes, blobs)
                            del alpha, tints, rec_bytes, blobs
                            _tick()
                        del owner_rank

                    assert comp is not None
                    paper_rec, paper_blobs = _print_layer_record(
                        name=PRINT_PSD_PAPER_LAYER_NAME,
                        rgb=(255, 255, 255),
                        is_visible=True,
                        mask=None,
                        layer_id=1,
                        canvas_width=canvas_width,
                        canvas_height=canvas_height,
                        solid=True,
                        lock_flags=_LSPF_LOCK_ALL,
                    )
                    paper_span = _write_layer_span(paper_rec, paper_blobs)
                    del paper_rec, paper_blobs

                    comp_lengths: list[int] = []
                    for ch in range(3):
                        _encode_packbits_plane_to_stream(comp[:, :, ch], comp_lengths, comp_tmp)
                    del comp, comp_rank

                    sequence_spans = [paper_span] + [layer_spans[i] for i in reversed(stack)]
                    layer_spans.clear()
                    layer_info_len = 2 + sum(
                        len(rec_bytes) + blobs_len for rec_bytes, _, blobs_len in sequence_spans
                    )
                    layer_info_pad = layer_info_len % 2
                    lm_len = 4 + layer_info_len + layer_info_pad + 4
                    comp_bytes_len = comp_tmp.tell()
                    spot_bytes_len = spot_tmp.tell()
                    spot_res = _build_spot_channel_resources(ordered, spot_solidity=spot_solidity)
                    res_bytes = _build_image_resources(dpi_x, dpi_y, extra_blocks=spot_res)
                    all_lengths = comp_lengths + spot_lengths
                    comp_lengths.clear()
                    spot_lengths.clear()

                    est_total = (
                        26
                        + 4
                        + len(res_bytes)
                        + 4
                        + lm_len
                        + 2
                        + 2 * len(all_lengths)
                        + comp_bytes_len
                        + spot_bytes_len
                    )
                    _check_classic_psd_size(est_total)

                    with output_path.open("wb") as out_fh:
                        out_fh.write(
                            struct.pack(
                                ">4sH6sHIIHH",
                                PSD_SIGNATURE,
                                PSD_VERSION,
                                b"\x00" * 6,
                                3 + n,
                                canvas_height,
                                canvas_width,
                                8,
                                PSD_COLOR_MODE_RGB,
                            )
                        )
                        out_fh.write(struct.pack(">I", 0))
                        out_fh.write(res_bytes)
                        out_fh.write(struct.pack(">I", lm_len))
                        out_fh.write(struct.pack(">I", layer_info_len))
                        out_fh.write(struct.pack(">h", len(sequence_spans)))
                        for rec_bytes, _, _ in sequence_spans:
                            out_fh.write(rec_bytes)
                        for _, blob_off, blob_len in sequence_spans:
                            _copy_file_span(layer_blobs_tmp, out_fh, blob_off, blob_len)
                        sequence_spans.clear()
                        if layer_info_pad:
                            out_fh.write(b"\x00")
                        out_fh.write(struct.pack(">I", 0))
                        out_fh.write(struct.pack(">H", 1))
                        out_fh.write(struct.pack(f">{len(all_lengths)}H", *all_lengths))
                        all_lengths.clear()
                        _copy_file_span(comp_tmp, out_fh, 0, comp_bytes_len)
                        _copy_file_span(spot_tmp, out_fh, 0, spot_bytes_len)
            finally:
                for arr in work_memmaps:
                    _close_work_array(arr)
                work_memmaps.clear()
                gc.collect()
        return output_path

    def _binary_mask(idx: int) -> np.ndarray:
        m = decode_plate_mask_alpha_png(
            ordered[idx].mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        if bool(np.any((m > 0) & (m < 255))):
            raise _SoftMaskFoundError
        return m > 0

    try:
        return _render_to_file(_binary_mask)
    except _SoftMaskFoundError:
        labels = _soft_plate_partition(ordered, canvas_width, canvas_height)
        return _render_to_file(lambda idx: labels == idx)


def build_print_ready_psd(
    *,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    layer_stack_top_to_bottom: Sequence[int] | None = None,
    spot_solidity: int = PRINT_PSD_SPOT_SOLIDITY,
    soft_layer_edges: bool = True,
    progress: Callable[[float], None] | None = None,
) -> bytes:
    """
    One Photoshop file that is ready for print: layers to look at and spot channels to output.

    Backward-compatible bytes wrapper over `build_print_ready_psd_to_file`.
    """
    fd, raw_path = tempfile.mkstemp(prefix="ts_print_psd_", suffix=".psd")
    os.close(fd)
    tmp_path = Path(raw_path)
    try:
        build_print_ready_psd_to_file(
            output_path=tmp_path,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            plates=plates,
            dpi_x=dpi_x,
            dpi_y=dpi_y,
            layer_stack_top_to_bottom=layer_stack_top_to_bottom,
            spot_solidity=spot_solidity,
            soft_layer_edges=soft_layer_edges,
            progress=progress,
        )
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def _build_spot_channel_resources(
    ordered_plates: Sequence[PsdLayerSpec],
    *,
    spot_solidity: int,
) -> list[tuple[int, bytes]]:
    """Build Photoshop spot-channel name, ID, and DisplayInfo image resource payloads."""
    pascal_buf = io.BytesIO()
    unicode_buf = io.BytesIO()
    display_legacy_buf = io.BytesIO()
    display_buf = io.BytesIO()
    display_buf.write(struct.pack(">I", 1))  # CS3+ DisplayInfo version = 1
    alpha_ids_buf = io.BytesIO()

    solidity = max(0, min(100, int(spot_solidity)))
    for idx, plate in enumerate(ordered_plates):
        ch_name = _format_layer_display_name(idx, plate.name, plate.colour_hex)
        pascal_bytes = ch_name.encode("macroman", errors="replace")[:255]
        pascal_buf.write(bytes([len(pascal_bytes)]))
        pascal_buf.write(pascal_bytes)

        u16_bytes = ch_name.encode("utf-16-be")
        unicode_buf.write(struct.pack(">I", len(u16_bytes) // 2))
        unicode_buf.write(u16_bytes)

        r16 = int(plate.rgb_r) * 257
        g16 = int(plate.rgb_g) * 257
        b16 = int(plate.rgb_b) * 257
        display_buf.write(struct.pack(">6HB", 0, r16, g16, b16, 0, solidity, PSD_ALPHA_KIND_SPOT))
        display_legacy_buf.write(
            struct.pack(">6H2B", 0, r16, g16, b16, 0, solidity, PSD_ALPHA_KIND_SPOT, 0)
        )
        alpha_ids_buf.write(struct.pack(">I", idx + 1))

    return [
        (PSD_RESOURCE_ALPHA_NAMES_PASCAL, pascal_buf.getvalue()),
        (PSD_RESOURCE_DISPLAY_INFO_LEGACY, display_legacy_buf.getvalue()),
        (PSD_RESOURCE_ALPHA_NAMES_UNICODE, unicode_buf.getvalue()),
        (PSD_RESOURCE_ALPHA_IDENTIFIERS, alpha_ids_buf.getvalue()),
        (PSD_RESOURCE_DISPLAY_INFO, display_buf.getvalue()),
    ]


def _all_plates_binary(
    ordered: Sequence[PsdLayerSpec], canvas_width: int, canvas_height: int
) -> bool:
    """True when every plate mask is strictly 0/255 (real screens, not soft previews)."""
    for plate in ordered:
        m = decode_plate_mask_alpha_png(
            plate.mask_png_bytes, expected_width=canvas_width, expected_height=canvas_height
        )
        if bool(np.any((m > 0) & (m < 255))):
            return False
    return True


def build_multichannel_spot_psd_to_file(
    *,
    output_path: Path,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    spot_solidity: int = 85,
    spot_channel_mode: SpotChannelMode = "multichannel",
) -> Path:
    """
    Disk-streamed variant of `build_multichannel_spot_psd` for 300/600/1200 dpi exports.

    Streams PackBits-compressed spot channels directly to disk instead of holding all planes
    and encoded scanlines in Python RAM simultaneously.
    """
    _validate_psd_canvas(canvas_width, canvas_height, plates)
    if spot_channel_mode not in ("multichannel", "rgb_plus_spot"):
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message=f"Unsupported PSD spot channel mode '{spot_channel_mode}'.",
        )
    if spot_solidity < 1 or spot_solidity > 100:
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message="spot_solidity must be between 1 and 100.",
        )

    ordered = sorted(plates, key=lambda p: p.sort_order)
    base_channels = 0 if spot_channel_mode == "multichannel" else 3
    total_channels = base_channels + len(ordered)
    if total_channels > PSD_MAX_CHANNELS:
        raise SeparationEngineError(
            code="PSD_CHANNEL_LIMIT_EXCEEDED",
            message=(
                f"Spot-channel PSD requires {total_channels} channels, exceeding Photoshop's "
                f"8BPS limit of {PSD_MAX_CHANNELS} channels."
            ),
        )

    use_memmap = (canvas_width * canvas_height) > _MEMMAP_PIXEL_THRESHOLD
    row_lengths: list[int] = []
    with (
        tempfile.TemporaryDirectory(prefix="ts_mcpsd_") as tmp_dir,
        tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES, dir=tmp_dir) as planes_tmp,
    ):
        work_memmaps: list[np.ndarray] = []

        def _alloc(
            shape: tuple[int, ...],
            dtype: np.dtype[Any] | type[Any],
            *,
            fill_value: float,
            tag: str,
        ) -> np.ndarray:
            arr = _alloc_work_array(
                shape,
                dtype,
                fill_value=fill_value,
                tmp_dir=tmp_dir,
                use_memmap=use_memmap,
                tag=tag,
            )
            work_memmaps.append(arr)
            return arr

        try:
            if spot_channel_mode == "rgb_plus_spot":
                comp_rgba = _alloc(
                    (canvas_height, canvas_width, 4),
                    np.uint8,
                    fill_value=255,
                    tag="mc_comp",
                )
                comp_f: np.ndarray | None = None
                comp_a_f: np.ndarray | None = None
                for idx in range(len(ordered) - 1, -1, -1):
                    plate = ordered[idx]
                    if not plate.is_visible:
                        continue
                    mask_u8 = decode_plate_mask_alpha_png(
                        plate.mask_png_bytes,
                        expected_width=canvas_width,
                        expected_height=canvas_height,
                    )
                    comp_f, comp_a_f = _composite_plate_alpha_over(
                        comp_rgba, comp_f, comp_a_f, mask_u8, plate
                    )
                    del mask_u8
                if comp_f is not None:
                    comp_rgba[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
                    del comp_f, comp_a_f
                for ch_idx in range(3):
                    _encode_packbits_plane_to_stream(
                        comp_rgba[:, :, ch_idx], row_lengths, planes_tmp
                    )
                del comp_rgba

            exact_screens = _all_plates_binary(ordered, canvas_width, canvas_height)
            remain: np.ndarray | None = None
            has_occlusion = False
            for plate in ordered:
                mask_u8 = decode_plate_mask_alpha_png(
                    plate.mask_png_bytes,
                    expected_width=canvas_width,
                    expected_height=canvas_height,
                )
                if not exact_screens and has_occlusion and remain is not None:
                    mask_f = mask_u8.astype(np.float32) / np.float32(255.0)
                    eff_u8 = np.clip(
                        np.rint(mask_f * remain * np.float32(255.0)), 0, 255
                    ).astype(np.uint8)
                else:
                    mask_f = None
                    eff_u8 = mask_u8
                ink_density = (255 - eff_u8).astype(np.uint8)
                if plate.is_visible and np.any(mask_u8 > 0):
                    if remain is None:
                        remain = _alloc(
                            (canvas_height, canvas_width),
                            np.float32,
                            fill_value=1.0,
                            tag="mc_remain",
                        )
                    cur_f = (
                        mask_f
                        if mask_f is not None
                        else (mask_u8.astype(np.float32) / np.float32(255.0))
                    )
                    remain *= np.float32(1.0) - cur_f
                    has_occlusion = True
                del mask_u8, eff_u8, mask_f
                _encode_packbits_plane_to_stream(ink_density, row_lengths, planes_tmp)
                del ink_density
            del remain

            planes_len = planes_tmp.tell()
            color_mode = (
                PSD_COLOR_MODE_MULTICHANNEL
                if spot_channel_mode == "multichannel"
                else PSD_COLOR_MODE_RGB
            )
            extra_resources = _build_spot_channel_resources(ordered, spot_solidity=spot_solidity)
            res_bytes = _build_image_resources(dpi_x, dpi_y, extra_blocks=extra_resources)
            est_total = 26 + 4 + len(res_bytes) + 4 + 2 + 2 * len(row_lengths) + planes_len
            _check_classic_psd_size(est_total)

            with output_path.open("wb") as out_fh:
                out_fh.write(
                    struct.pack(
                        ">4sH6sHIIHH",
                        PSD_SIGNATURE,
                        PSD_VERSION,
                        b"\x00" * 6,
                        total_channels,
                        canvas_height,
                        canvas_width,
                        8,
                        color_mode,
                    )
                )
                out_fh.write(struct.pack(">I", 0))
                out_fh.write(res_bytes)
                out_fh.write(struct.pack(">I", 0))
                out_fh.write(struct.pack(">H", 1))
                out_fh.write(struct.pack(f">{len(row_lengths)}H", *row_lengths))
                row_lengths.clear()
                _copy_file_span(planes_tmp, out_fh, 0, planes_len)
        finally:
            for arr in work_memmaps:
                _close_work_array(arr)
            work_memmaps.clear()
            gc.collect()
    return output_path


def build_multichannel_spot_psd(
    *,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    dpi_x: float | None = None,
    dpi_y: float | None = None,
    spot_solidity: int = 85,
    spot_channel_mode: SpotChannelMode = "multichannel",
) -> bytes:
    """
    Serialize aligned separation masks into an 8-bit Spot-Channel PSD (`8BPS`) binary.

    Backward-compatible bytes wrapper over `build_multichannel_spot_psd_to_file`.
    """
    fd, raw_path = tempfile.mkstemp(prefix="ts_mc_psd_", suffix=".psd")
    os.close(fd)
    tmp_path = Path(raw_path)
    try:
        build_multichannel_spot_psd_to_file(
            output_path=tmp_path,
            canvas_width=canvas_width,
            canvas_height=canvas_height,
            plates=plates,
            dpi_x=dpi_x,
            dpi_y=dpi_y,
            spot_solidity=spot_solidity,
            spot_channel_mode=spot_channel_mode,
        )
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def _parse_pascal_alpha_names(blob: bytes) -> list[str]:
    """Decode Photoshop resource 1006 repeating 1-byte length-prefixed Pascal names."""
    names: list[str] = []
    pos = 0
    total = len(blob)
    while pos < total:
        slen = blob[pos]
        pos += 1
        if pos + slen > total:
            break
        names.append(blob[pos : pos + slen].decode("macroman", errors="replace"))
        pos += slen
    return names


def _parse_unicode_alpha_names(blob: bytes) -> list[str]:
    """Decode Photoshop resource 1045 repeating UTF-16BE alpha/spot names."""
    names: list[str] = []
    pos = 0
    total = len(blob)
    while pos + 4 <= total:
        char_count = struct.unpack_from(">I", blob, pos)[0]
        pos += 4
        byte_len = char_count * 2
        if pos + byte_len > total:
            break
        names.append(blob[pos : pos + byte_len].decode("utf-16-be", errors="replace"))
        pos += byte_len
    return names


def _parse_display_info_entries(
    blob: bytes, *, legacy: bool
) -> tuple[list[tuple[int, int, int]], list[int], list[int]]:
    """Decode Photoshop DisplayInfo (1077 CS3+ or 1007 legacy) channel colour/solidity/kind."""
    colours: list[tuple[int, int, int]] = []
    solidities: list[int] = []
    kinds: list[int] = []
    if legacy:
        pos = 0
        rec_size = 14
        fmt = ">6H2B"
    else:
        if len(blob) < 4:
            return colours, solidities, kinds
        pos = 4  # skip uint32 version
        rec_size = 13
        fmt = ">6HB"

    while pos + rec_size <= len(blob):
        unpacked = struct.unpack_from(fmt, blob, pos)
        color_space, c1, c2, c3, _c4, opacity, kind = unpacked[:7]
        if color_space == 0:
            colours.append((round(c1 / 257.0), round(c2 / 257.0), round(c3 / 257.0)))
        else:
            colours.append((0, 0, 0))
        solidities.append(int(opacity))
        kinds.append(int(kind))
        pos += rec_size
    return colours, solidities, kinds


def _decode_image_data_planes(
    psd_bytes: bytes | memoryview,
    *,
    offset: int,
    channels: int,
    height: int,
    width: int,
    decode: bool = True,
) -> np.ndarray:
    """
    Decode merged/channel Image Data section into a `(H, W, C)` uint8 array.

    With `decode=False` every scanline is still checked strictly, but no pixels are
    produced (an empty array is returned): what the inspector needs, without allocating
    gigabytes for a print-size file.
    """
    if offset + 2 > len(psd_bytes):
        raise ValueError("Missing PSD Image Data compression header.")
    comp = struct.unpack_from(">H", psd_bytes, offset)[0]
    offset += 2
    out = (
        np.zeros((height, width, channels), dtype=np.uint8)
        if decode
        else np.zeros((0, 0, channels), dtype=np.uint8)
    )
    if comp == 1:
        total_rows = channels * height
        if offset + (total_rows * 2) > len(psd_bytes):
            raise ValueError("Truncated PSD Image Data PackBits row length table.")
        row_lens = struct.unpack_from(f">{total_rows}H", psd_bytes, offset)
        offset += total_rows * 2
        for ch_idx in range(channels):
            ch_rows = row_lens[ch_idx * height : (ch_idx + 1) * height]
            try:
                if decode:
                    out[:, :, ch_idx] = decode_packbits_plane(
                        psd_bytes, offset, ch_rows, height=height, width=width
                    )
                else:
                    validate_packbits_plane(
                        psd_bytes, offset, ch_rows, height=height, width=width
                    )
            except ValueError as exc:
                raise ValueError(f"PSD Image Data channel {ch_idx}: {exc}") from exc
            offset += sum(ch_rows)
    elif comp == 0:
        expected_raw = channels * height * width
        if len(psd_bytes) - offset != expected_raw:
            raise ValueError("Raw merged PSD image byte count mismatch.")
        plane_size = height * width
        for ch_idx in range(channels if decode else 0):
            start = offset + ch_idx * plane_size
            out[:, :, ch_idx] = np.frombuffer(
                psd_bytes[start : start + plane_size], dtype=np.uint8
            ).reshape((height, width))
    else:
        raise ValueError(f"Unsupported merged PSD compression mode {comp}.")
    return out


def inspect_psd_bytes(psd_bytes: bytes) -> PsdInspectionSummary:
    """
    Strictly parse and verify PSD binary headers, resources, layers/spot channels, and image data.

    Supports both Layered RGB (`ColorMode=3`), RGB + Spot Channels (`ColorMode=3`, `lm_len=0`),
    and Multichannel Spot-Channel (`ColorMode=7`) deliverables.
    """
    if len(psd_bytes) < 34:
        raise ValueError("PSD binary is too small to contain header sections.")

    sig, version, _reserved, channels, height, width, depth, color_mode = struct.unpack_from(
        ">4sH6sHIIHH", psd_bytes, 0
    )
    if sig != PSD_SIGNATURE or version != PSD_VERSION:
        raise ValueError("Invalid PSD 8BPS header signature or version.")
    if depth != 8 or channels < 1 or channels > PSD_MAX_CHANNELS:
        raise ValueError("Unsupported PSD bit depth or channel count.")
    if color_mode == PSD_COLOR_MODE_RGB:
        if channels < 3:
            raise ValueError("Unsupported RGB PSD channel count.")
    elif color_mode != PSD_COLOR_MODE_MULTICHANNEL:
        raise ValueError("Unsupported PSD colour mode, channel count, or bit depth.")

    offset = 26
    color_mode_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4 + color_mode_len

    resources_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4
    resources_end = offset + resources_len
    dpi_x: float | None = None
    dpi_y: float | None = None
    pascal_names: list[str] = []
    unicode_names: list[str] = []
    spot_colours: list[tuple[int, int, int]] = []
    spot_solidities: list[int] = []
    spot_kinds: list[int] = []
    legacy_display_parsed: tuple[list[tuple[int, int, int]], list[int], list[int]] | None = None

    r_pos = offset
    while r_pos + 10 <= resources_end:
        rsig = psd_bytes[r_pos : r_pos + 4]
        if rsig != PSD_RESOURCE_SIG:
            raise ValueError("Corrupt Image Resource signature in PSD.")
        res_id = struct.unpack_from(">H", psd_bytes, r_pos + 4)[0]
        r_pos += 6
        name_len = psd_bytes[r_pos]
        name_total = 1 + name_len
        if name_total % 2:
            name_total += 1
        r_pos += name_total
        data_len = struct.unpack_from(">I", psd_bytes, r_pos)[0]
        r_pos += 4
        data_slice = psd_bytes[r_pos : r_pos + data_len]
        if res_id == PSD_RESOURCE_RESOLUTION_INFO and len(data_slice) >= 12:
            h_fixed, _hu, _wu, v_fixed, _vu, _hu2 = struct.unpack_from(">IHH IHH", data_slice, 0)
            dpi_x = round(h_fixed / 65536.0, 2)
            dpi_y = round(v_fixed / 65536.0, 2)
        elif res_id == PSD_RESOURCE_ALPHA_NAMES_PASCAL:
            pascal_names = _parse_pascal_alpha_names(data_slice)
        elif res_id == PSD_RESOURCE_ALPHA_NAMES_UNICODE:
            unicode_names = _parse_unicode_alpha_names(data_slice)
        elif res_id == PSD_RESOURCE_DISPLAY_INFO:
            spot_colours, spot_solidities, spot_kinds = _parse_display_info_entries(
                data_slice, legacy=False
            )
        elif res_id == PSD_RESOURCE_DISPLAY_INFO_LEGACY:
            legacy_display_parsed = _parse_display_info_entries(data_slice, legacy=True)
        r_pos += data_len + (data_len % 2)
    offset = resources_end

    if not spot_kinds and legacy_display_parsed is not None:
        spot_colours, spot_solidities, spot_kinds = legacy_display_parsed
    spot_names = unicode_names if unicode_names else pascal_names

    lm_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4
    lm_end = offset + lm_len

    layer_names: list[str] = []
    layer_visible: list[bool] = []
    layer_bboxes: list[tuple[int, int, int, int]] = []
    layer_channels_meta: list[list[tuple[int, int]]] = []
    has_merged_alpha = False
    layer_count = 0
    psd_view = memoryview(psd_bytes)

    if lm_len == 0:
        is_spot_doc = color_mode == PSD_COLOR_MODE_MULTICHANNEL or (
            color_mode == PSD_COLOR_MODE_RGB and channels > 3
        )
        if not is_spot_doc:
            raise ValueError("Invalid PSD Layer Info section length.")
    else:
        layer_info_len = struct.unpack_from(">I", psd_bytes, offset)[0]
        if layer_info_len <= 0 or offset + 4 + layer_info_len > lm_end:
            raise ValueError("Invalid PSD Layer Info section length.")
        li_pos = offset + 4
        raw_layer_count = struct.unpack_from(">h", psd_bytes, li_pos)[0]
        li_pos += 2
        has_merged_alpha = raw_layer_count < 0
        layer_count = abs(raw_layer_count)

        for _ in range(layer_count):
            top, left, bottom, right, ch_num = struct.unpack_from(">4iH", psd_bytes, li_pos)
            li_pos += 18
            ch_meta: list[tuple[int, int]] = []
            for _ in range(ch_num):
                ch_id, ch_len = struct.unpack_from(">hI", psd_bytes, li_pos)
                li_pos += 6
                ch_meta.append((ch_id, ch_len))
            blend_sig = psd_bytes[li_pos : li_pos + 4]
            if blend_sig != PSD_RESOURCE_SIG:
                raise ValueError("Invalid layer blend signature.")
            li_pos += 8  # sig + blend key
            flags = psd_bytes[li_pos + 2]
            li_pos += 4  # opacity, clipping, flags, filler
            extra_len = struct.unpack_from(">I", psd_bytes, li_pos)[0]
            li_pos += 4
            extra_end = li_pos + extra_len

            mask_len = struct.unpack_from(">I", psd_bytes, li_pos)[0]
            li_pos += 4 + mask_len
            ranges_len = struct.unpack_from(">I", psd_bytes, li_pos)[0]
            li_pos += 4 + ranges_len

            p_len = psd_bytes[li_pos]
            p_total = 1 + p_len
            p_pad = (4 - (p_total % 4)) % 4
            ascii_name = psd_bytes[li_pos + 1 : li_pos + 1 + p_len].decode(
                "ascii", errors="replace"
            )
            li_pos += p_total + p_pad

            unicode_name: str | None = None
            while li_pos + 12 <= extra_end:
                esig = psd_bytes[li_pos : li_pos + 4]
                ekey = psd_bytes[li_pos + 4 : li_pos + 8]
                elen = struct.unpack_from(">I", psd_bytes, li_pos + 8)[0]
                li_pos += 12
                if esig == PSD_RESOURCE_SIG and ekey == b"luni" and elen >= 4:
                    ucount = struct.unpack_from(">I", psd_bytes, li_pos)[0]
                    unicode_name = psd_bytes[li_pos + 4 : li_pos + 4 + (ucount * 2)].decode(
                        "utf-16-be"
                    )
                li_pos += elen
            li_pos = extra_end

            layer_names.append(unicode_name if unicode_name is not None else ascii_name)
            layer_visible.append((flags & 0x02) == 0)
            layer_bboxes.append((top, left, bottom, right))
            layer_channels_meta.append(ch_meta)

        for (top, left, bottom, right), ch_meta in zip(
            layer_bboxes, layer_channels_meta, strict=True
        ):
            bh = bottom - top
            bw = right - left
            for _ch_id, ch_len in ch_meta:
                ch_blob = psd_view[li_pos : li_pos + ch_len]
                if len(ch_blob) != ch_len or len(ch_blob) < 2:
                    raise ValueError("Truncated PSD layer channel payload.")
                comp_mode = struct.unpack_from(">H", ch_blob, 0)[0]
                if bh > 0 and bw > 0:
                    if comp_mode == 1:
                        row_lens = struct.unpack_from(f">{bh}H", ch_blob, 2)
                        validate_packbits_plane(
                            ch_blob, 2 + (bh * 2), row_lens, height=bh, width=bw
                        )
                    elif comp_mode == 0:
                        if len(ch_blob) - 2 != bh * bw:
                            raise ValueError("Raw PSD layer channel byte count mismatch.")
                    else:
                        raise ValueError(f"Unsupported layer compression mode {comp_mode}.")
                li_pos += ch_len

    offset = lm_end
    _decode_image_data_planes(
        psd_view,
        offset=offset,
        channels=channels,
        height=height,
        width=width,
        decode=False,
    )

    spot_channel_count = (
        channels
        if color_mode == PSD_COLOR_MODE_MULTICHANNEL
        else max(len(spot_names), len(spot_kinds), max(0, channels - 3) if lm_len == 0 else 0)
    )

    return PsdInspectionSummary(
        width=width,
        height=height,
        channels=channels,
        depth=depth,
        color_mode=color_mode,
        layer_count=layer_count,
        has_merged_transparency_flag=has_merged_alpha,
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        layer_names=tuple(layer_names),
        layer_visible_flags=tuple(layer_visible),
        layer_bboxes=tuple(layer_bboxes),
        channel_ids_per_layer=tuple(
            tuple(ch_id for ch_id, _ in meta) for meta in layer_channels_meta
        ),
        spot_channel_count=spot_channel_count,
        spot_channel_names=tuple(spot_names),
        spot_channel_colours=tuple(spot_colours),
        spot_channel_solidities=tuple(spot_solidities),
        spot_channel_kinds=tuple(spot_kinds),
    )


def decode_layered_psd_pixels(
    psd_bytes: bytes,
) -> tuple[PsdInspectionSummary, dict[str, np.ndarray], np.ndarray]:
    """
    Fully decode every layer and the merged composite back into `(H, W, 4)` RGBA NumPy arrays.

    Intended for deterministic round-trip test verification of rendered layered RGB `.psd` files.
    """
    summary = inspect_psd_bytes(psd_bytes)
    if summary.color_mode != PSD_COLOR_MODE_RGB or summary.layer_count == 0:
        raise ValueError("decode_layered_psd_pixels requires a Layered RGB PSD with layers.")
    h, w = summary.height, summary.width
    offset = 26
    color_mode_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4 + color_mode_len
    resources_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4 + resources_len
    lm_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    lm_end = offset + 4 + lm_len

    li_pos = offset + 8
    raw_layer_count = struct.unpack_from(">h", psd_bytes, li_pos)[0]
    li_pos += 2
    layer_count = abs(raw_layer_count)

    layer_meta: list[tuple[str, tuple[int, int, int, int], list[tuple[int, int]]]] = []
    for layer_idx in range(layer_count):
        top, left, bottom, right, ch_num = struct.unpack_from(">4iH", psd_bytes, li_pos)
        li_pos += 18
        ch_meta = []
        for _ in range(ch_num):
            ch_id, ch_len = struct.unpack_from(">hI", psd_bytes, li_pos)
            li_pos += 6
            ch_meta.append((ch_id, ch_len))
        li_pos += 12
        extra_len = struct.unpack_from(">I", psd_bytes, li_pos)[0]
        li_pos += 4 + extra_len
        layer_meta.append((summary.layer_names[layer_idx], (top, left, bottom, right), ch_meta))

    layers_rgba: dict[str, np.ndarray] = {}
    channel_to_band = {0: 0, 1: 1, 2: 2, -1: 3}
    for lname, (top, left, bottom, right), ch_meta in layer_meta:
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        bh = bottom - top
        bw = right - left
        for ch_id, ch_len in ch_meta:
            ch_blob = psd_bytes[li_pos : li_pos + ch_len]
            li_pos += ch_len
            if bh <= 0 or bw <= 0:
                continue
            comp_mode = struct.unpack_from(">H", ch_blob, 0)[0]
            if comp_mode == 1:
                row_lens = struct.unpack_from(f">{bh}H", ch_blob, 2)
                plane = decode_packbits_plane(
                    ch_blob, 2 + (bh * 2), row_lens, height=bh, width=bw
                )
            else:
                plane = np.frombuffer(ch_blob[2:], dtype=np.uint8).reshape((bh, bw))
            band = channel_to_band[ch_id]
            canvas[top:bottom, left:right, band] = plane
        layers_rgba[lname] = canvas

    comp_rgba = _decode_image_data_planes(
        psd_bytes,
        offset=lm_end,
        channels=summary.channels,
        height=h,
        width=w,
    )
    return summary, layers_rgba, comp_rgba


def decode_multichannel_psd_channels(
    psd_bytes: bytes,
) -> tuple[PsdInspectionSummary, list[tuple[str, np.ndarray]]]:
    """
    Decode all named spot ink density planes from a Multichannel or RGB+Spot `.psd` binary.

    Returns `(summary, [(channel_name, ink_density_uint8), ...])`, where `0 = 100% ink` and
    `255 = 0% ink` per Adobe Photoshop Spot Channel convention.
    """
    summary = inspect_psd_bytes(psd_bytes)
    if summary.spot_channel_count <= 0:
        raise ValueError("PSD does not contain spot or multichannel ink planes.")
    offset = 26
    color_mode_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4 + color_mode_len
    resources_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    offset += 4 + resources_len
    lm_len = struct.unpack_from(">I", psd_bytes, offset)[0]
    lm_end = offset + 4 + lm_len

    all_planes = _decode_image_data_planes(
        psd_bytes,
        offset=lm_end,
        channels=summary.channels,
        height=summary.height,
        width=summary.width,
    )
    start_idx = 0 if summary.color_mode == PSD_COLOR_MODE_MULTICHANNEL else 3
    spot_planes: list[tuple[str, np.ndarray]] = []
    for rel_idx, ch_idx in enumerate(range(start_idx, summary.channels)):
        name = (
            summary.spot_channel_names[rel_idx]
            if rel_idx < len(summary.spot_channel_names)
            else f"Spot Channel {rel_idx + 1}"
        )
        spot_planes.append((name, all_planes[:, :, ch_idx].copy()))
    return summary, spot_planes


ORA_MIME_TYPE = "image/openraster"


def build_openraster_ora(
    *,
    canvas_width: int,
    canvas_height: int,
    plates: Sequence[PsdLayerSpec],
    include_background_reference: bool = False,
) -> bytes:
    """
    Serialize aligned separation masks into an OpenRaster (`.ora`) multi-layer archive
    compatible with GIMP and Krita workflows, using uncompressed `mimetype` header per spec.
    """
    if canvas_width <= 0 or canvas_height <= 0 or not plates:
        raise SeparationEngineError(
            code="INVALID_EXPORT_INPUT",
            message="ORA export requires positive canvas dimensions and at least one plate.",
        )

    ordered = sorted(plates, key=lambda p: p.sort_order)
    buf = io.BytesIO()
    comp_f = np.zeros((canvas_height, canvas_width, 3), dtype=np.float32)
    comp_a_f = np.zeros((canvas_height, canvas_width), dtype=np.float32)
    if include_background_reference:
        comp_f[:, :] = 255.0
        comp_a_f[:, :] = 1.0

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", ORA_MIME_TYPE.encode("ascii"), compress_type=zipfile.ZIP_STORED)

        xml_layers: list[str] = []
        # Pre-render bottom-to-top for mergedimage, then emit stack.xml top-to-bottom.
        rgba_blobs: dict[int, bytes] = {}
        for idx in range(len(ordered) - 1, -1, -1):
            plate = ordered[idx]
            mask_u8 = decode_plate_mask_alpha_png(
                plate.mask_png_bytes,
                expected_width=canvas_width,
                expected_height=canvas_height,
            )
            layer_rgba = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
            active = mask_u8 > 0
            if np.any(active):
                layer_rgba[active, 0] = int(plate.rgb_r)
                layer_rgba[active, 1] = int(plate.rgb_g)
                layer_rgba[active, 2] = int(plate.rgb_b)
                layer_rgba[active, 3] = mask_u8[active]
            v_layer = pyvips.Image.new_from_memory(
                layer_rgba.data, canvas_width, canvas_height, 4, "uchar"
            )
            rgba_blobs[idx] = bytes(v_layer.write_to_buffer(".png", compression=6))
            del v_layer, layer_rgba

            if plate.is_visible and np.any(active):
                af = (mask_u8.astype(np.float32) / 255.0)[:, :, None]
                lrgb = np.array([plate.rgb_r, plate.rgb_g, plate.rgb_b], dtype=np.float32)[
                    None, None, :
                ]
                comp_f = lrgb * af + comp_f * (1.0 - af)
                comp_a_f = af[:, :, 0] + comp_a_f * (1.0 - af[:, :, 0])
            del mask_u8, active

        for idx, plate in enumerate(ordered):
            layer_path = f"data/layer_{idx:03d}.png"
            zf.writestr(layer_path, rgba_blobs[idx])
            vis_attr = "visible" if plate.is_visible else "hidden"
            lname = _xml_escape(_format_layer_display_name(idx, plate.name, plate.colour_hex))
            xml_layers.append(
                f'    <layer name="{lname}" src="{layer_path}" x="0" y="0" '
                f'opacity="1.0" visibility="{vis_attr}" composite-op="svg:src-over" />'
            )
        if include_background_reference:
            bg = np.full((canvas_height, canvas_width, 4), 255, dtype=np.uint8)
            v_bg = pyvips.Image.new_from_memory(bg.data, canvas_width, canvas_height, 4, "uchar")
            zf.writestr("data/layer_bg.png", bytes(v_bg.write_to_buffer(".png", compression=6)))
            del v_bg, bg
            xml_layers.append(
                '    <layer name="Reference Background (White)" src="data/layer_bg.png" '
                'x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />'
            )

        comp_u8 = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
        comp_u8[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
        comp_u8[:, :, 3] = np.clip(np.rint(comp_a_f * 255.0), 0, 255).astype(np.uint8)
        v_comp = pyvips.Image.new_from_memory(comp_u8.data, canvas_width, canvas_height, 4, "uchar")
        zf.writestr("mergedimage.png", bytes(v_comp.write_to_buffer(".png", compression=6)))
        del v_comp, comp_u8, comp_f, comp_a_f

        stack_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<image version="0.0.5" w="{canvas_width}" h="{canvas_height}">\n'
            "  <stack>\n" + "\n".join(xml_layers) + "\n  </stack>\n</image>\n"
        )
        zf.writestr("stack.xml", stack_xml.encode("utf-8"))

    return buf.getvalue()
