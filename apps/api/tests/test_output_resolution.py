"""Production output resolution (e.g. 300 dpi): planning, sub-pixel resampling, export."""

from __future__ import annotations

import io
import json
import zipfile

import cv2
import numpy as np
import pytest
from engines.separation import (
    SEPARATION_ALGORITHM_NAME,
    SEPARATION_ALGORITHM_VERSION,
    ExportPlateInput,
    RevisionExportRequestData,
    SeparationEngineError,
    build_validated_revision_export,
)
from engines.separation.resolution import (
    RESAMPLE_METHOD_GUIDED,
    ResolutionPlanError,
    plan_output_resolution,
    upscale_label_map,
)
from PIL import Image

NAVY = (24, 54, 111)
GOLD = (230, 190, 90)
CREAM = (238, 232, 214)
INKS = [CREAM, NAVY, GOLD]


def _png(mask: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(mask.astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def _render(w: int, h: int, s: int) -> tuple[np.ndarray, np.ndarray]:
    """A navy disc and a gold diagonal band on cream, at s x supersampling."""
    yy, xx = np.mgrid[0 : h * s, 0 : w * s].astype(np.float64) / s
    hi = np.zeros((h * s, w * s), dtype=np.int32)
    hi[(xx - w * 0.35) ** 2 + (yy - h * 0.5) ** 2 < (h * 0.3) ** 2] = 1
    hi[np.abs((xx - w * 0.55) - (yy - h * 0.1)) < 1.6] = 2
    return hi, np.asarray(INKS, dtype=np.float64)


def _downsample_rgb(hi: np.ndarray, pal: np.ndarray, s: int) -> np.ndarray:
    lin = np.where(pal / 255 <= 0.04045, pal / 255 / 12.92, ((pal / 255 + 0.055) / 1.055) ** 2.4)
    h, w = hi.shape[0] // s, hi.shape[1] // s
    lo = lin[hi].reshape(h, s, w, s, 3).mean(axis=(1, 3))
    srgb = np.where(lo <= 0.0031308, lo * 12.92, 1.055 * lo ** (1 / 2.4) - 0.055)
    return np.clip(np.rint(srgb * 255), 0, 255).astype(np.uint8)


def test_plan_uses_embedded_override_and_assumed_resolution() -> None:
    p = plan_output_resolution(1000, 800, target_dpi=300)
    assert (p.output_width, p.output_height) == (4167, 3333)
    assert p.source_dpi_origin == "assumed" and p.resampled
    assert p.as_manifest(method="m")["output_dpi_x"] == pytest.approx(300.0, abs=0.2)

    p = plan_output_resolution(1000, 800, target_dpi=300, embedded_dpi_x=150, embedded_dpi_y=150)
    assert (p.output_width, p.output_height, p.source_dpi_origin) == (2000, 1600, "embedded")

    p = plan_output_resolution(
        1000, 800, target_dpi=300, embedded_dpi_x=150, embedded_dpi_y=150, source_dpi_override=100
    )
    assert (p.output_width, p.output_height, p.source_dpi_origin) == (3000, 2400, "override")
    assert p.physical_width_mm == pytest.approx(254.0)


def test_plan_never_downsamples_and_guards_output_size() -> None:
    p = plan_output_resolution(1000, 800, target_dpi=300, embedded_dpi_x=600, embedded_dpi_y=600)
    assert not p.resampled and (p.output_width, p.output_height) == (1000, 800)
    assert p.as_manifest()["method"] == "native"

    # A big file without resolution is taken to be at production resolution already.
    p = plan_output_resolution(6000, 4000, target_dpi=300)
    assert not p.resampled and p.source_dpi_origin == "assumed_production"

    with pytest.raises(ResolutionPlanError) as exc:
        plan_output_resolution(6000, 4000, target_dpi=300, source_dpi_override=72)
    assert exc.value.code == "EXPORT_OUTPUT_TOO_LARGE"
    with pytest.raises(ResolutionPlanError):
        plan_output_resolution(100, 100, target_dpi=5000)


def _features(src: np.ndarray, out: np.ndarray, lab: int) -> tuple[int, int, int]:
    """(source pieces, source pieces still printed in their own footprint, output pieces)."""
    (h, w), (oh, ow) = src.shape, out.shape
    n, cc = cv2.connectedComponents((src == lab).astype(np.uint8), connectivity=8)
    ys = np.minimum((np.arange(oh) * h / oh).astype(int), h - 1)
    xs = np.minimum((np.arange(ow) * w / ow).astype(int), w - 1)
    foot = cc[np.ix_(ys, xs)]
    present = np.unique(foot[(out == lab) & (foot > 0)]).size
    m, _ = cv2.connectedComponents((out == lab).astype(np.uint8), connectivity=8)
    return n - 1, int(present), m - 1


def test_upscale_is_an_exact_partition_and_keeps_every_source_feature() -> None:
    rng = np.random.default_rng(3)
    src = rng.integers(-1, 4, size=(37, 53)).astype(np.int16)
    src = np.asarray(cv2.medianBlur(src.astype(np.uint8) + 1, 3), dtype=np.int16) - 1
    out = upscale_label_map(src, 221, 157)
    assert out.shape == (157, 221)
    assert set(np.unique(out)) <= set(np.unique(src))
    for lab in range(4):
        n_src, present, n_out = _features(src, out, lab)
        assert present == n_src  # no dot, hairline or pinhole disappears
        assert n_out <= n_src + 3  # nothing shatters (a crossing may cut a diagonal once)
    sy, sx = 157 / 37, 221 / 53
    cy = ((np.arange(37) + 0.5) * sy).astype(int)
    cx = ((np.arange(53) + 0.5) * sx).astype(int)
    # Source centres keep their screen, except splinters handed back to their surroundings.
    assert float(np.mean(out[np.ix_(cy, cx)] == src)) >= 0.99


def test_guided_upscale_adds_no_splinters_to_fine_detail() -> None:
    """Dots and sub-pixel lines rebuilt at 3x: as many specks as the source, never more."""
    s, w, h = 3, 160, 120
    rng = np.random.default_rng(11)
    yy, xx = np.mgrid[0 : h * s, 0 : w * s].astype(np.float64) / s
    hi = np.zeros((h * s, w * s), dtype=np.int32)
    for _ in range(140):  # dots 0.6-1.6 px across
        cx_, cy_, r = rng.uniform(4, w - 4), rng.uniform(4, h - 4), rng.uniform(0.3, 0.8)
        hi[(xx - cx_) ** 2 + (yy - cy_) ** 2 < r * r] = int(rng.integers(1, 3))
    for i in range(9):  # wavy hairlines 0.7-1.4 px wide
        y0, amp, width = 8 + i * 12.5, rng.uniform(1, 4), rng.uniform(0.35, 0.7)
        hi[np.abs(yy - (y0 + amp * np.sin(xx / rng.uniform(5, 11)))) < width] = 1 + i % 2
    pal = np.asarray(INKS, dtype=np.float64)
    rgb = _downsample_rgb(hi, pal, s)
    lo = np.argmin(
        np.linalg.norm(rgb[:, :, None, :].astype(np.float64) - pal[None, None], axis=3), axis=2
    ).astype(np.int16)
    out = upscale_label_map(lo, w * s, h * s, guide_rgb=rgb, ink_rgbs=INKS)
    for lab in range(3):
        n_src, present, n_out = _features(lo, out, lab)
        assert present == n_src
        assert n_out <= n_src + 3, (lab, n_src, n_out)
        n_lo, _l, st_lo, _c = cv2.connectedComponentsWithStats(
            (lo == lab).astype(np.uint8), connectivity=8
        )
        n_hi, _h, st_hi, _c2 = cv2.connectedComponentsWithStats(
            (out == lab).astype(np.uint8), connectivity=8
        )
        specks_lo = int(np.sum(st_lo[1:, cv2.CC_STAT_AREA] <= 2))
        specks_hi = int(np.sum(st_hi[1:, cv2.CC_STAT_AREA] <= 2 * s * s))
        assert specks_hi <= specks_lo, (lab, specks_lo, specks_hi)


def test_upscale_keeps_one_pixel_diagonal_hairline_continuous() -> None:
    src = np.zeros((40, 40), dtype=np.int16)
    idx = np.arange(3, 37)
    src[idx, idx] = 1  # 1 px diagonal: neighbours touch only at corners
    src[idx, 39 - idx] = 2  # crossing anti-diagonal of another screen
    out = upscale_label_map(src, 167, 167)
    for k in (1, 2):
        n, _ = cv2.connectedComponents((out == k).astype(np.uint8), connectivity=8)
        assert n - 1 <= 2  # a crossing may cut one diagonal once, never into a dotted line
    n1, _ = cv2.connectedComponents((out == 1).astype(np.uint8), connectivity=4)
    assert n1 - 1 <= 2


def test_guided_upscale_follows_true_edges_better_than_nearest_neighbour() -> None:
    s = 4
    hi, pal = _render(120, 90, s)
    rgb = _downsample_rgb(hi, pal, s)
    lo_labels = np.argmin(
        np.linalg.norm(rgb[:, :, None, :].astype(np.float64) - pal[None, None], axis=3), axis=2
    ).astype(np.int16)
    guided = upscale_label_map(lo_labels, 480, 360, guide_rgb=rgb, ink_rgbs=INKS)
    nearest = np.repeat(np.repeat(lo_labels, s, 0), s, 1)
    edge = np.zeros_like(hi, dtype=bool)
    edge[:, 1:] |= hi[:, 1:] != hi[:, :-1]
    edge[1:, :] |= hi[1:, :] != hi[:-1, :]
    band = cv2.dilate(edge.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    acc_g = float(np.mean(guided[band] == hi[band]))
    acc_n = float(np.mean(nearest[band] == hi[band]))
    assert acc_g > acc_n + 0.04, (acc_g, acc_n)


def _export(**kw: object) -> RevisionExportRequestData:
    s = 4
    hi, pal = _render(60, 40, s)
    rgb = _downsample_rgb(hi, pal, s)
    labels = np.argmin(
        np.linalg.norm(rgb[:, :, None, :].astype(np.float64) - pal[None, None], axis=3), axis=2
    )
    plates = [
        ExportPlateInput(
            f"p{i}",
            name,
            "#{:02X}{:02X}{:02X}".format(*INKS[i]),
            *INKS[i],
            60,
            40,
            0,
            0,
            True,
            i,
            _png(np.where(labels == i, 255, 0)),
        )
        for i, name in enumerate(["Cream", "Navy", "Gold"])
    ]
    base: dict[str, object] = dict(
        job_id="job-dpi",
        project_name="Rotary",
        job_name="Disc Band",
        revision_id="rev-dpi",
        revision_number=1,
        source_checksum_sha256="d" * 64,
        preflight_report_id=None,
        canvas_width=60,
        canvas_height=40,
        origin_x=0,
        origin_y=0,
        dpi_x=None,
        dpi_y=None,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
        processing_settings={},
        plates=plates,
        export_format="tiff_plates",
        include_png_plates=True,
        include_composite=True,
        include_tiff_screens=True,
        output_dpi=300.0,
        guide_rgb=rgb,
    )
    base.update(kw)
    return RevisionExportRequestData(**base)  # type: ignore[arg-type]


def test_export_renders_every_deliverable_at_300_dpi_in_register() -> None:
    bundle = build_validated_revision_export(_export(trap_px=1))
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        screens = []
        for name in ("01_cream", "02_navy", "03_gold"):
            with Image.open(io.BytesIO(zf.read(f"screens/{name}.tif"))) as im:
                assert im.size == (250, 167)
                assert round(float(im.info["dpi"][0])) == 300
                screens.append(~np.asarray(im))
        with Image.open(io.BytesIO(zf.read("plates/02_navy_mask.png"))) as im:
            assert im.size == (250, 167)
            assert round(float(im.info["dpi"][0])) == 300
        with Image.open(io.BytesIO(zf.read("composite_preview.png"))) as im:
            assert im.size == (250, 167)
    res = manifest["output_resolution"]
    assert res["target_dpi"] == 300.0 and res["source_dpi_origin"] == "assumed"
    assert (res["output_width"], res["output_height"]) == (250, 167)
    assert res["method"] == RESAMPLE_METHOD_GUIDED
    assert manifest["canvas"]["width"] == 250 and manifest["canvas"]["dpi_x"] == 300.0
    # Every pixel is printed by at least one screen; overlap only where trapping spreads.
    stack = np.stack(screens).astype(np.int32)
    assert stack.sum(axis=0).min() >= 1
    assert manifest["plates"][1]["canvas_width"] == 250


def test_export_native_resolution_and_too_large_output() -> None:
    bundle = build_validated_revision_export(_export(output_dpi=None))
    with zipfile.ZipFile(io.BytesIO(bundle.primary_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        with Image.open(io.BytesIO(zf.read("screens/02_navy.tif"))) as im:
            assert im.size == (60, 40)
    assert "output_resolution" not in manifest

    with pytest.raises(SeparationEngineError) as exc:
        build_validated_revision_export(
            _export(source_dpi_override=10.0, output_dpi=2540.0, max_output_megapixels=1.0)
        )
    assert exc.value.code == "EXPORT_OUTPUT_TOO_LARGE"


def test_upscale_smooths_one_pixel_edge_jitter_towards_the_true_curve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-026: a wandering 1 px outline is enlarged closer to the real circle, with fewer steps."""
    import engines.separation.resolution as res

    def rough(m: np.ndarray) -> int:
        m8 = m.astype(np.int8)
        return int(np.abs(np.diff(m8, axis=0)).sum() + np.abs(np.diff(m8, axis=1)).sum())

    h, w, s = 60, 80, 4
    yy, xx = np.mgrid[0 : h * s, 0 : w * s]
    truth = np.hypot((xx + 0.5) / s - 40, (yy + 0.5) / s - 30) < 20
    y1, x1 = np.mgrid[0:h, 0:w]
    r = np.hypot(x1 - 40, y1 - 30)
    for seed in (1, 2, 3):
        rng = np.random.default_rng(seed)
        jitter = np.kron(rng.integers(-1, 2, size=(h // 2, w // 2)), np.ones((2, 2), int))
        src = np.full((h, w), -1, np.int16)
        src[(r + jitter * (np.abs(r - 20) < 2)) < 20] = 1
        smooth = upscale_label_map(src, w * s, h * s)
        with monkeypatch.context() as m:
            # every pixel "hairline" = no smoothing and every centre pinned (the old behaviour)
            m.setattr(res, "_hairline_pixels", lambda lbl: np.ones(np.shape(lbl), bool))
            pinned = upscale_label_map(src, w * s, h * s)
        assert np.mean((smooth == 1) == truth) > np.mean((pinned == 1) == truth)
        assert rough(smooth == 1) < rough(pinned == 1)
