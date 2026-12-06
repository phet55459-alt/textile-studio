"""Adobe Photoshop-compatible 8-bit PSD (`8BPS`) builders and inspectors.

Supports two strictly separated export modes (`FR-EXP-012` / `TAD §10.4` / `TS-111`):
- Layered RGB PSD (`psd_layered`, ColorMode=3): transparent pixel-registered RGBA layers.
- Multichannel Spot-Channel PSD (`psd_multichannel`, ColorMode=7 default or ColorMode=3 + spot):
  named Photoshop Spot Ink Channels in Image Data with inverted ink density (`0 = 100% ink`).
"""

from __future__ import annotations

import io
import struct
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from xml.sax.saxutils import escape as _xml_escape

import numpy as np
import pyvips  # type: ignore[import-untyped]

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
PSD_MIME_TYPE = "image/vnd.adobe.photoshop"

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

    first = bool(mask_row[0])
    if bool(np.all(mask_row == first)):
        return _encode_constant_packbits_row(true_byte if first else 0, width)

    # Extract contiguous runs in C-speed via NumPy XOR boundaries
    diffs = np.flatnonzero(mask_row[1:] != mask_row[:-1]) + 1
    boundaries = np.empty(len(diffs) + 2, dtype=np.int64)
    boundaries[0] = 0
    boundaries[1:-1] = diffs
    boundaries[-1] = width

    out = bytearray()
    lit_buf = bytearray()

    def _flush_literals() -> None:
        nonlocal lit_buf
        pos = 0
        lit_total = len(lit_buf)
        while pos < lit_total:
            chunk = min(128, lit_total - pos)
            out.append(chunk - 1)
            out.extend(lit_buf[pos : pos + chunk])
            pos += chunk
        lit_buf.clear()

    cur_state = first
    for idx in range(len(boundaries) - 1):
        run_len = int(boundaries[idx + 1] - boundaries[idx])
        val = true_byte if cur_state else 0
        if run_len >= 3 or (run_len == 2 and not lit_buf):
            _flush_literals()
            rem = run_len
            while rem > 0:
                chunk = min(128, rem)
                if chunk == 1:
                    lit_buf.append(val)
                else:
                    out.append((257 - chunk) & 0xFF)
                    out.append(val)
                rem -= chunk
        else:
            for _ in range(run_len):
                lit_buf.append(val)
        cur_state = not cur_state

    _flush_literals()
    return bytes(out)


def _encode_packbits_scanline_uint8(row: np.ndarray) -> bytes:
    """Fast NumPy-assisted PackBits encoder for an arbitrary 1D uint8 scanline."""
    width = int(row.shape[0])
    if width == 0:
        return b""
    first_val = int(row[0])
    if bool(np.all(row == first_val)):
        return _encode_constant_packbits_row(first_val, width)

    diffs = np.flatnonzero(row[1:] != row[:-1]) + 1
    boundaries = np.empty(len(diffs) + 2, dtype=np.int64)
    boundaries[0] = 0
    boundaries[1:-1] = diffs
    boundaries[-1] = width

    out = bytearray()
    lit_buf = bytearray()

    def _flush_literals() -> None:
        pos = 0
        total = len(lit_buf)
        while pos < total:
            chunk = min(128, total - pos)
            out.append(chunk - 1)
            out.extend(lit_buf[pos : pos + chunk])
            pos += chunk
        lit_buf.clear()

    for idx in range(len(boundaries) - 1):
        start = int(boundaries[idx])
        end = int(boundaries[idx + 1])
        run_len = end - start
        val = int(row[start])
        if run_len >= 3 or (run_len == 2 and not lit_buf):
            _flush_literals()
            rem = run_len
            while rem > 0:
                chunk = min(128, rem)
                if chunk == 1:
                    lit_buf.append(val)
                else:
                    out.append((257 - chunk) & 0xFF)
                    out.append(val)
                rem -= chunk
        else:
            for _ in range(run_len):
                lit_buf.append(val)

    _flush_literals()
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
    row_lengths: dict[int, list[int]] = {-1: [], 0: [], 1: [], 2: []}
    row_chunks: dict[int, list[bytes]] = {-1: [], 0: [], 1: [], 2: []}

    prev_mask_row_bytes: bytes | None = None
    prev_encoded: dict[int, bytes] = {}

    for y in range(bh):
        row = mask_crop[y]
        row_key = row.tobytes()
        if prev_mask_row_bytes is not None and row_key == prev_mask_row_bytes:
            enc_map = prev_encoded
        else:
            row_bool = row > 0
            alpha_blob = (
                _encode_packbits_scanline_uint8(row)
                if is_soft
                else _encode_packbits_from_mask_row(row_bool, true_val=255)
            )
            enc_map = {
                -1: alpha_blob,
                0: _encode_packbits_from_mask_row(row_bool, true_val=rgb_r),
                1: _encode_packbits_from_mask_row(row_bool, true_val=rgb_g),
                2: _encode_packbits_from_mask_row(row_bool, true_val=rgb_b),
            }
            prev_mask_row_bytes = row_key
            prev_encoded = enc_map

        for ch_id in (-1, 0, 1, 2):
            blob = enc_map[ch_id]
            row_lengths[ch_id].append(len(blob))
            row_chunks[ch_id].append(blob)

    encoded: dict[int, bytes] = {}
    for ch_id in (-1, 0, 1, 2):
        buf = io.BytesIO()
        buf.write(struct.pack(">H", 1))
        buf.write(struct.pack(f">{bh}H", *row_lengths[ch_id]))
        for chunk in row_chunks[ch_id]:
            buf.write(chunk)
        encoded[ch_id] = buf.getvalue()
    return encoded


def _pack_image_resource_block(resource_id: int, payload: bytes) -> bytes:
    """Wrap an `8BIM` Image Resource block with empty Pascal name and even-byte padding."""
    block = (
        PSD_RESOURCE_SIG
        + struct.pack(">HBB I", resource_id, 0, 0, len(payload))
        + payload
    )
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


def _encode_packbits_plane_rows(
    plane: np.ndarray,
    row_lengths: list[int],
    encoded_rows: list[bytes],
) -> None:
    """Encode a 2D uint8 plane scanline-by-scanline into PackBits RLE with row deduplication."""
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
        display_buf.write(
            struct.pack(">6HB", 0, r16, g16, b16, 0, solidity, PSD_ALPHA_KIND_SPOT)
        )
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

    Defaults to `ColorMode=7` (Multichannel) so every separated production ink appears
    directly as its own named Spot Ink Channel in Photoshop's Channels panel without
    generic Red/Green/Blue composite channels. Also supports `rgb_plus_spot` (`ColorMode=3`).
    Spot ink density uses Photoshop print polarity: `0 = 100% ink`, `255 = 0% ink`.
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

    row_lengths: list[int] = []
    encoded_rows: list[bytes] = []

    if spot_channel_mode == "rgb_plus_spot":
        comp_rgba = np.full((canvas_height, canvas_width, 4), 255, dtype=np.uint8)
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
            _encode_packbits_plane_rows(comp_rgba[:, :, ch_idx], row_lengths, encoded_rows)
        del comp_rgba

    remain: np.ndarray | None = None
    has_occlusion = False
    for plate in ordered:
        mask_u8 = decode_plate_mask_alpha_png(
            plate.mask_png_bytes,
            expected_width=canvas_width,
            expected_height=canvas_height,
        )
        # Convert Porter-Duff Normal-Over layer alpha into knocked-out net spot ink coverage
        # so Photoshop ColorMode=7 Spot Channels do not over-ink occluded underbase plates
        # (disjoint plates keep remain == 1.0 bit-for-bit; 0 = 100% solid ink, 255 = paper).
        if has_occlusion and remain is not None:
            mask_f = mask_u8.astype(np.float32) / np.float32(255.0)
            eff_u8 = np.clip(np.rint(mask_f * remain * np.float32(255.0)), 0, 255).astype(np.uint8)
        else:
            mask_f = None
            eff_u8 = mask_u8
        ink_density = (255 - eff_u8).astype(np.uint8)
        if plate.is_visible and np.any(mask_u8 > 0):
            if remain is None:
                remain = np.ones((canvas_height, canvas_width), dtype=np.float32)
            cur_f = (
                mask_f
                if mask_f is not None
                else (mask_u8.astype(np.float32) / np.float32(255.0))
            )
            remain *= np.float32(1.0) - cur_f
            has_occlusion = True
        del mask_u8, eff_u8, mask_f
        _encode_packbits_plane_rows(ink_density, row_lengths, encoded_rows)
        del ink_density
    del remain

    color_mode = (
        PSD_COLOR_MODE_MULTICHANNEL if spot_channel_mode == "multichannel" else PSD_COLOR_MODE_RGB
    )
    extra_resources = _build_spot_channel_resources(ordered, spot_solidity=spot_solidity)

    final_buf = io.BytesIO()
    final_buf.write(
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
    final_buf.write(struct.pack(">I", 0))  # Color Mode Data length
    final_buf.write(_build_image_resources(dpi_x, dpi_y, extra_blocks=extra_resources))
    final_buf.write(struct.pack(">I", 0))  # Layer and Mask Info length = 0 (layerless spot PSD)
    final_buf.write(struct.pack(">H", 1))  # Compression = PackBits RLE
    final_buf.write(struct.pack(f">{len(row_lengths)}H", *row_lengths))
    for enc_row in encoded_rows:
        final_buf.write(enc_row)

    return final_buf.getvalue()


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
    psd_bytes: bytes,
    *,
    offset: int,
    channels: int,
    height: int,
    width: int,
) -> np.ndarray:
    """Decode merged/channel Image Data section into a `(H, W, C)` uint8 array."""
    if offset + 2 > len(psd_bytes):
        raise ValueError("Missing PSD Image Data compression header.")
    comp = struct.unpack_from(">H", psd_bytes, offset)[0]
    offset += 2
    out = np.zeros((height, width, channels), dtype=np.uint8)
    if comp == 1:
        total_rows = channels * height
        if offset + (total_rows * 2) > len(psd_bytes):
            raise ValueError("Truncated PSD Image Data PackBits row length table.")
        row_lens = struct.unpack_from(f">{total_rows}H", psd_bytes, offset)
        offset += total_rows * 2
        idx = 0
        for ch_idx in range(channels):
            band_bytes = bytearray()
            for _ in range(height):
                rlen = row_lens[idx]
                idx += 1
                if offset + rlen > len(psd_bytes):
                    raise ValueError("Truncated PSD Image Data PackBits scanline.")
                band_bytes.extend(packbits_decode_bytes(psd_bytes[offset : offset + rlen], width))
                offset += rlen
            out[:, :, ch_idx] = np.frombuffer(bytes(band_bytes), dtype=np.uint8).reshape(
                (height, width)
            )
    elif comp == 0:
        expected_raw = channels * height * width
        if len(psd_bytes) - offset != expected_raw:
            raise ValueError("Raw merged PSD image byte count mismatch.")
        plane_size = height * width
        for ch_idx in range(channels):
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
                ch_blob = psd_bytes[li_pos : li_pos + ch_len]
                if len(ch_blob) != ch_len or len(ch_blob) < 2:
                    raise ValueError("Truncated PSD layer channel payload.")
                comp_mode = struct.unpack_from(">H", ch_blob, 0)[0]
                if bh > 0 and bw > 0:
                    if comp_mode == 1:
                        row_lens = struct.unpack_from(f">{bh}H", ch_blob, 2)
                        pos = 2 + (bh * 2)
                        for rlen in row_lens:
                            packbits_decode_bytes(ch_blob[pos : pos + rlen], bw)
                            pos += rlen
                    elif comp_mode == 0:
                        if len(ch_blob) - 2 != bh * bw:
                            raise ValueError("Raw PSD layer channel byte count mismatch.")
                    else:
                        raise ValueError(f"Unsupported layer compression mode {comp_mode}.")
                li_pos += ch_len

    offset = lm_end
    _decode_image_data_planes(
        psd_bytes,
        offset=offset,
        channels=channels,
        height=height,
        width=width,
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
                pos = 2 + (bh * 2)
                band_rows = bytearray()
                for rlen in row_lens:
                    band_rows.extend(packbits_decode_bytes(ch_blob[pos : pos + rlen], bw))
                    pos += rlen
                plane = np.frombuffer(bytes(band_rows), dtype=np.uint8).reshape((bh, bw))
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
            v_bg = pyvips.Image.new_from_memory(
                bg.data, canvas_width, canvas_height, 4, "uchar"
            )
            zf.writestr("data/layer_bg.png", bytes(v_bg.write_to_buffer(".png", compression=6)))
            del v_bg, bg
            xml_layers.append(
                '    <layer name="Reference Background (White)" src="data/layer_bg.png" '
                'x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />'
            )

        comp_u8 = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
        comp_u8[:, :, :3] = np.clip(np.rint(comp_f), 0, 255).astype(np.uint8)
        comp_u8[:, :, 3] = np.clip(np.rint(comp_a_f * 255.0), 0, 255).astype(np.uint8)
        v_comp = pyvips.Image.new_from_memory(
            comp_u8.data, canvas_width, canvas_height, 4, "uchar"
        )
        zf.writestr("mergedimage.png", bytes(v_comp.write_to_buffer(".png", compression=6)))
        del v_comp, comp_u8, comp_f, comp_a_f

        stack_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<image version="0.0.5" w="{canvas_width}" h="{canvas_height}">\n'
            "  <stack>\n"
            + "\n".join(xml_layers)
            + "\n  </stack>\n</image>\n"
        )
        zf.writestr("stack.xml", stack_xml.encode("utf-8"))

    return buf.getvalue()
