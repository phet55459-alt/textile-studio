"""Print-ready Photoshop export: ink layers (smooth or hard edges) + one spot channel per screen."""

from __future__ import annotations

import io
import struct

import cv2
import numpy as np
import pytest
from engines.separation import (
    decode_layered_psd_pixels,
    decode_multichannel_psd_channels,
    inspect_psd_bytes,
)
from engines.separation.engine import SeparationEngineError
from engines.separation.psd_exporter import (
    PRINT_PSD_PAPER_LAYER_NAME,
    PsdLayerSpec,
    build_multichannel_spot_psd,
    build_print_ready_psd,
)
from engines.separation.rotary import trap_order
from numpy.typing import NDArray
from PIL import Image

W, H = 48, 32
INKS: list[tuple[str, tuple[int, int, int], str]] = [
    ("Antique White", (236, 226, 204), "#ECE2CC"),
    ("Wine Maroon", (128, 24, 42), "#80182A"),
    ("Deep Indigo", (24, 60, 112), "#183C70"),
]


def _png(mask: NDArray[np.uint8]) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(mask.astype(np.uint8)).save(buf, format="PNG")  # 2-D uint8 -> "L"
    return buf.getvalue()


def _label_map() -> NDArray[np.int16]:
    """Cream ground, a maroon shape with a diagonal edge, an indigo hairline and dot."""
    labels = np.zeros((H, W), dtype=np.int16)
    yy, xx = np.mgrid[0:H, 0:W]
    labels[(xx + yy // 2 > 18) & (xx < 34)] = 1
    labels[:, 40] = 2  # 1 px hairline
    labels[5:7, 44:46] = 2  # 2x2 accent dot
    return labels


def _specs(masks: list[NDArray[np.uint8]]) -> list[PsdLayerSpec]:
    return [
        PsdLayerSpec(
            name=name,
            rgb_r=rgb[0],
            rgb_g=rgb[1],
            rgb_b=rgb[2],
            is_visible=True,
            sort_order=i,
            mask_png_bytes=_png(m),
            colour_hex=hx,
        )
        for i, ((name, rgb, hx), m) in enumerate(zip(INKS, masks, strict=True))
    ]


def _spot_planes(psd: bytes) -> dict[str, NDArray[np.uint8]]:
    _summary, planes = decode_multichannel_psd_channels(psd)
    return dict(planes)


def _lspf_flags(psd: bytes) -> list[int]:
    out: list[int] = []
    start = 0
    while (i := psd.find(b"8BIMlspf", start)) >= 0:
        length, flags = struct.unpack_from(">II", psd, i + 8)
        assert length == 4
        out.append(flags)
        start = i + 8
    return out


def test_print_ready_psd_layers_and_spot_channels_match_exactly() -> None:
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    psd = build_print_ready_psd(
        canvas_width=W,
        canvas_height=H,
        plates=_specs(masks),
        dpi_x=300.0,
        dpi_y=300.0,
        soft_layer_edges=False,
    )

    info = inspect_psd_bytes(psd)
    assert info.color_mode == 3  # RGB: opens straight into Photoshop's Layers panel
    assert info.channels == 3 + 3  # RGB composite + one spot channel per ink
    assert (info.dpi_x, info.dpi_y) == (300.0, 300.0)
    assert info.layer_names[0] == PRINT_PSD_PAPER_LAYER_NAME
    assert info.spot_channel_names == (
        "1. Antique White (#ECE2CC)",
        "2. Wine Maroon (#80182A)",
        "3. Deep Indigo (#183C70)",
    )
    assert set(info.spot_channel_kinds) == {2}
    assert set(info.spot_channel_solidities) == {100}
    assert info.spot_channel_colours == tuple(rgb for _n, rgb, _h in INKS)

    _summary, layers, comp = decode_layered_psd_pixels(psd)
    spots = _spot_planes(psd)
    coverage = np.zeros((H, W), dtype=np.int16)
    for k, name in enumerate(info.spot_channel_names):
        rgba = layers[name]
        alpha = rgba[:, :, 3]
        # Hard edges only: no fringe, halo or semi-transparent border pixels.
        assert np.all((alpha == 0) | (alpha == 255))
        assert np.array_equal(alpha > 0, labels == k)
        assert np.all(rgba[alpha > 0][:, :3] == np.array(INKS[k][1], dtype=np.uint8))
        # Spot channel = exactly the screen, Photoshop polarity (0 = 100% ink).
        assert np.array_equal(spots[name], np.where(labels == k, 0, 255).astype(np.uint8))
        coverage += alpha > 0
    assert np.all(coverage == 1)  # no gaps, no overlaps
    # The hairline and the dot survive intact.
    assert np.array_equal(layers[info.spot_channel_names[2]][:, 40, 3], np.full(H, 255))
    expected = np.array([rgb for _n, rgb, _h in INKS], dtype=np.uint8)[labels]
    assert np.array_equal(comp[:, :, :3], expected)


def _photoshop_stack(layers: dict[str, NDArray[np.uint8]], names: tuple[str, ...]) -> NDArray:
    """Normal-blend the decoded layers bottom -> top, as Photoshop displays them."""
    comp = np.full((*layers[names[0]].shape[:2], 3), 255.0)
    for name in names:
        a = layers[name][:, :, 3:4].astype(np.float64) / 255.0
        comp = comp * (1.0 - a) + layers[name][:, :, :3] * a
    return comp


def test_print_ready_psd_smooth_layer_edges_keep_every_screen_exact() -> None:
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    hard = build_print_ready_psd(
        canvas_width=W, canvas_height=H, plates=_specs(masks), soft_layer_edges=False
    )
    soft = build_print_ready_psd(canvas_width=W, canvas_height=H, plates=_specs(masks))

    info = inspect_psd_bytes(soft)
    assert info.layer_names == inspect_psd_bytes(hard).layer_names
    # The engraved screens are untouched: spot channels are identical, byte for byte.
    hard_spots, soft_spots = _spot_planes(hard), _spot_planes(soft)
    for name in info.spot_channel_names:
        assert np.array_equal(hard_spots[name], soft_spots[name])

    _s, layers, comp = decode_layered_psd_pixels(soft)
    _h, _hl, hard_comp = decode_layered_psd_pixels(hard)
    soft_px = 0
    for k, name in enumerate(info.spot_channel_names):
        alpha = layers[name][:, :, 3]
        # Each layer at 50 % is exactly its screen.
        assert np.array_equal(alpha >= 128, labels == k)
        soft_px += int(np.count_nonzero((alpha > 0) & (alpha < 255)))
    assert soft_px > 0  # the diagonal edge is anti-aliased
    assert not np.array_equal(comp, hard_comp)

    # What Photoshop shows (layers stacked) is the composite stored in the file.
    stacked = _photoshop_stack(layers, info.layer_names)
    assert float(np.max(np.abs(stacked - comp[:, :, :3]))) <= 1.0
    # No white fringe: the paper never shows through where the inks cover everything.
    ink_max = np.array([rgb for _n, rgb, _h in INKS]).max(axis=0)
    assert np.all(comp[:, :, :3] <= ink_max)
    # Fine detail is never washed out: the hairline and the 2x2 dot stay solid ink, and
    # their surroundings are exactly as in the hard file.
    indigo = np.array(INKS[2][1], dtype=np.uint8)
    assert np.all(comp[:, 40, :3] == indigo)
    assert np.all(comp[5:7, 44:46, :3] == indigo)
    assert np.array_equal(comp[:, 37:, :3], hard_comp[:, 37:, :3])


def test_print_ready_psd_smooth_edges_on_paper_and_under_trapping() -> None:
    yy, xx = np.mgrid[0:H, 0:W]
    disc = ((xx - 15) ** 2 + (yy - 15) ** 2 <= 11**2).astype(np.uint8) * 255
    blank = np.zeros((H, W), np.uint8)
    psd = build_print_ready_psd(
        canvas_width=W, canvas_height=H, plates=_specs([disc, blank, blank])
    )
    info = inspect_psd_bytes(psd)
    _s, layers, comp = decode_layered_psd_pixels(psd)
    alpha = layers[info.spot_channel_names[0]][:, :, 3]
    assert np.array_equal(alpha >= 128, disc > 0)
    # Against paper both sides of the outline soften, but the screen never drops under 50 %.
    assert np.any((alpha >= 128) & (alpha < 255))
    assert np.any((alpha > 0) & (alpha < 128))
    assert np.all(comp[disc == 0][:, :3] >= np.array(INKS[0][1]))  # paper side: ink or lighter

    # Trapped (overlapping) screens keep their exact screens in every layer and channel.
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    spread = cv2.dilate(masks[0], np.ones((5, 5), np.uint8))
    trapped = [np.where((spread > 0) & (labels != 2), 255, 0).astype(np.uint8), masks[1], masks[2]]
    stack = trap_order([rgb for _n, rgb, _h in INKS])
    psd = build_print_ready_psd(
        canvas_width=W, canvas_height=H, plates=_specs(trapped), layer_stack_top_to_bottom=stack
    )
    info = inspect_psd_bytes(psd)
    _s, layers, comp = decode_layered_psd_pixels(psd)
    spots = _spot_planes(psd)
    for k, name in enumerate(info.spot_channel_names):
        assert np.array_equal(layers[name][:, :, 3] >= 128, trapped[k] > 0)
        assert np.array_equal(spots[name], np.where(trapped[k] > 0, 0, 255).astype(np.uint8))
    stacked = _photoshop_stack(layers, info.layer_names)
    assert float(np.max(np.abs(stacked - comp[:, :, :3]))) <= 1.0


def test_print_ready_psd_smooth_edges_never_soften_fine_detail_or_real_corners() -> None:
    w, h = 64, 48
    yy, xx = np.mgrid[0:h, 0:w]
    ink = np.zeros((h, w), dtype=bool)
    ink[4:12, 4:12] = True  # square: real corners
    ink[(yy - 8) ** 2 + (xx - 24) ** 2 <= 9] = True  # small round dot (r = 3)
    ink[20:44, 4:60] = True
    ink[20:44, 4:60][np.abs(yy[20:44, 4:60] - 20 - (xx[20:44, 4:60] - 4) // 2) < 2] = False
    blank = np.zeros((h, w), np.uint8)
    masks = [np.where(ink, 255, 0).astype(np.uint8), blank, blank]
    plates = [
        PsdLayerSpec(n, *rgb, True, i, _png(m), hx)
        for i, ((n, rgb, hx), m) in enumerate(zip(INKS, masks, strict=True))
    ]
    psd = build_print_ready_psd(canvas_width=w, canvas_height=h, plates=plates)
    _s, layers, _c = decode_layered_psd_pixels(psd)
    alpha = layers[inspect_psd_bytes(psd).spot_channel_names[0]][:, :, 3]
    assert np.array_equal(alpha >= 128, ink)
    # The square and the small dot are untouched; the narrow diagonal gap is never filled.
    assert np.all(np.isin(alpha[0:16, 0:32], (0, 255)))
    # (away from its two mouths, where it opens onto the background)
    gap = ~ink[20:40, 10:48]
    assert gap.any()
    assert np.all(alpha[20:40, 10:48][gap] == 0)
    # The gap's stepped diagonal edges are the only place that gets smoothed.
    assert np.any((alpha > 0) & (alpha < 255))


def test_print_ready_psd_locks_layer_positions_and_paper() -> None:
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    psd = build_print_ready_psd(canvas_width=W, canvas_height=H, plates=_specs(masks))
    # Records run bottom -> top: the paper is fully locked, ink layers lock position only.
    assert _lspf_flags(psd) == [0x07, 0x04, 0x04, 0x04]


def test_print_ready_psd_trap_stack_puts_darkest_on_top_and_keeps_overlap() -> None:
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    # 2 px trap: the light ground spreads under the darker maroon.
    spread = cv2.dilate(masks[0], np.ones((5, 5), np.uint8))
    trapped = [np.where((spread > 0) & (labels != 2), 255, 0).astype(np.uint8), masks[1], masks[2]]
    overlap = (trapped[0] > 0) & (trapped[1] > 0)
    assert overlap.any()

    stack = trap_order([rgb for _n, rgb, _h in INKS])
    assert stack == [2, 1, 0]  # darkest first
    psd = build_print_ready_psd(
        canvas_width=W,
        canvas_height=H,
        plates=_specs(trapped),
        layer_stack_top_to_bottom=stack,
        soft_layer_edges=False,
    )
    info = inspect_psd_bytes(psd)
    # Layers panel lists bottom -> top here: paper, lightest ... darkest.
    assert info.layer_names == (
        PRINT_PSD_PAPER_LAYER_NAME,
        "1. Antique White (#ECE2CC)",
        "2. Wine Maroon (#80182A)",
        "3. Deep Indigo (#183C70)",
    )
    # Spot channels stay in screen order whatever the stacking.
    assert info.spot_channel_names[0] == "1. Antique White (#ECE2CC)"

    _summary, _layers, comp = decode_layered_psd_pixels(psd)
    # Where inks overlap the darker one is what shows, like on the fabric.
    assert np.all(comp[overlap][:, :3] == np.array(INKS[1][1], dtype=np.uint8))
    spots = _spot_planes(psd)
    assert np.all(spots["1. Antique White (#ECE2CC)"][overlap] == 0)  # trap kept on the screen


def test_print_ready_psd_resolves_soft_masks_to_one_screen_per_pixel() -> None:
    ramp = np.tile(np.linspace(255, 0, W).astype(np.uint8), (H, 1))
    soft_a = ramp.copy()
    soft_b = (255 - ramp).astype(np.uint8)
    blank = np.zeros((H, W), np.uint8)
    # A faint corner where no ink reaches half coverage stays paper.
    soft_a[:4, :4] = 40
    soft_b[:4, :4] = 40
    psd = build_print_ready_psd(
        canvas_width=W,
        canvas_height=H,
        plates=_specs([soft_a, soft_b, blank]),
        soft_layer_edges=False,
    )
    info = inspect_psd_bytes(psd)
    _summary, layers, _comp = decode_layered_psd_pixels(psd)
    spots = _spot_planes(psd)

    alphas = [layers[n][:, :, 3] for n in info.spot_channel_names]
    for name, alpha in zip(info.spot_channel_names, alphas, strict=True):
        assert np.all((alpha == 0) | (alpha == 255))
        assert np.array_equal(spots[name] == 0, alpha == 255)
    on_a, on_b = alphas[0] > 0, alphas[1] > 0
    assert not np.any(on_a & on_b)
    assert np.array_equal(on_a[4:], (soft_a > soft_b)[4:])
    assert not on_a[:4, :4].any() and not on_b[:4, :4].any()
    assert not alphas[2].any()


def test_print_ready_psd_rejects_more_inks_than_photoshop_channels() -> None:
    m = np.zeros((4, 4), np.uint8)
    plates = [PsdLayerSpec(f"Ink {i}", 10, 20, 30, True, i, _png(m)) for i in range(54)]
    with pytest.raises(SeparationEngineError) as exc:
        build_print_ready_psd(canvas_width=4, canvas_height=4, plates=plates)
    assert exc.value.code == "PSD_CHANNEL_LIMIT_EXCEEDED"


def test_multichannel_spot_psd_keeps_binary_trap_overlap() -> None:
    labels = _label_map()
    masks = [np.where(labels == k, 255, 0).astype(np.uint8) for k in range(3)]
    spread = cv2.dilate(masks[0], np.ones((5, 5), np.uint8))
    trapped = [np.where((spread > 0) & (labels != 2), 255, 0).astype(np.uint8), masks[1], masks[2]]
    overlap = (trapped[0] > 0) & (trapped[1] > 0)

    psd = build_multichannel_spot_psd(canvas_width=W, canvas_height=H, plates=_specs(trapped))
    spots = _spot_planes(psd)
    # Binary screens are exported exactly: the trap is not knocked out of the lower screen.
    assert np.array_equal(spots["1. Antique White (#ECE2CC)"] == 0, trapped[0] > 0)
    assert np.all(spots["1. Antique White (#ECE2CC)"][overlap] == 0)
    assert np.array_equal(spots["2. Wine Maroon (#80182A)"] == 0, trapped[1] > 0)


def test_multichannel_spot_psd_never_double_inks_when_any_plate_is_soft() -> None:
    # Plate 0 is a soft preview, plate 1 a hard screen underneath it, overlapping on the right.
    soft = np.tile(np.linspace(0, 245, W).astype(np.uint8), (H, 1))
    hard = np.zeros((H, W), np.uint8)
    hard[:, W // 2 :] = 255
    blank = np.zeros((H, W), np.uint8)
    psd = build_multichannel_spot_psd(
        canvas_width=W, canvas_height=H, plates=_specs([soft, hard, blank])
    )
    ink = [1.0 - plane.astype(np.float32) / 255.0 for plane in _spot_planes(psd).values()]
    assert float(np.max(ink[0] + ink[1] + ink[2])) <= 1.02
