"""Working (print) resolution: screens separated at the artwork's grid, rebuilt at N x."""

from __future__ import annotations

import io
import json
import tempfile
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from engines.benchmarks.ground_truth import (
    CASES,
    build_upscale_fixture,
    labels_from_masks,
    score_separation,
)
from engines.separation.engine import (
    SeparationPaletteEntry,
    generate_separation_plates_from_file,
)
from engines.separation.resolution import (
    choose_processing_scale,
    plan_output_resolution,
    working_scale,
)
from PIL import Image

from app.core.enums import ExportFormat
from app.core.rate_limit import get_rate_limiter
from tests.test_e2e_critical_journeys import _build_env, _login


def test_auto_scale_targets_print_size_and_respects_real_resolution() -> None:
    # Web-size art (no real resolution) is rebuilt to a ~3000 px long side.
    assert choose_processing_scale(736, 1104) == 3
    assert choose_processing_scale(900, 700) == 3
    assert choose_processing_scale(1500, 1200) == 2
    assert choose_processing_scale(640, 480) == 4
    assert choose_processing_scale(2600, 2000) == 1
    assert choose_processing_scale(736, 1104, source_dpi=72.0) == 3
    # A file that carries a production resolution is only raised to ~300 dpi.
    assert choose_processing_scale(736, 1104, source_dpi=300.0) == 1
    assert choose_processing_scale(1000, 800, source_dpi=150.0) == 2
    # Explicit factors are honoured within the working-size cap.
    assert choose_processing_scale(1000, 1000, 2) == 2
    assert choose_processing_scale(2600, 2000, 4) == 1  # 4x and 2x exceed 12 MP
    assert choose_processing_scale(2000, 1500, 4, max_working_megapixels=50.0) == 4


def test_working_scale_and_export_plan_keep_the_print_size() -> None:
    assert working_scale(2208, 3312, 736, 1104) == 3
    assert working_scale(736, 1104, 736, 1104) == 1
    assert working_scale(2208, 3300, 736, 1104) is None
    assert working_scale(100, 50, 40, 20) is None
    native = plan_output_resolution(736, 1104, target_dpi=300.0, embedded_dpi_x=72.0)
    rebuilt = plan_output_resolution(
        2208, 3312, target_dpi=300.0, embedded_dpi_x=72.0, source_pixel_scale=3.0
    )
    assert (rebuilt.output_width, rebuilt.output_height) == (
        native.output_width,
        native.output_height,
    )
    assert rebuilt.output_dpi_x == 300.0


def _entries(inks: list[tuple[int, int, int]]) -> list[SeparationPaletteEntry]:
    return [
        SeparationPaletteEntry(
            palette_entry_id=f"ink-{i}",
            entry_key=f"ink-{i}",
            name=f"Ink {i + 1}",
            hex_value="#{:02X}{:02X}{:02X}".format(*c),
            rgb_r=c[0],
            rgb_g=c[1],
            rgb_b=c[2],
            sort_order=i,
            is_selected=True,
        )
        for i, c in enumerate(inks)
    ]


@pytest.mark.parametrize("case_id", ["paisley_png", "paisley_jpeg"])
def test_working_screens_match_print_resolution_truth_better_than_enlarging(
    case_id: str,
) -> None:
    """A 1/3-size upload, scored against the design drawn at full print resolution."""
    spec = next(c for c in CASES if c.case_id == case_id)
    fx = build_upscale_fixture(spec, scale=3, width=300, height=225)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / f"{case_id}{fx.file_ext}"
        path.write_bytes(fx.image_bytes)
        res3 = generate_separation_plates_from_file(
            path, entries=_entries(fx.inks), processing_scale=3
        )
        res1 = generate_separation_plates_from_file(
            path, entries=_entries(fx.inks), processing_scale=1
        )
    assert (res3.canvas_width, res3.canvas_height) == (900, 675)
    assert res3.processing_scale == 3 and res3.source_width == 300
    assert res3.input_report is not None and res3.input_report["processing_scale"] == 3
    masks3 = [np.asarray(Image.open(io.BytesIO(p.mask_png_bytes))) for p in res3.plates]
    stack = np.stack(masks3) > 0
    assert int(stack.sum(axis=0).min()) == 1 and int(stack.sum(axis=0).max()) == 1
    rebuilt = score_separation(fx, fx.inks, labels_from_masks(masks3))

    lab1 = labels_from_masks(
        [np.asarray(Image.open(io.BytesIO(p.mask_png_bytes))) for p in res1.plates]
    )
    enlarged = score_separation(fx, fx.inks, np.repeat(np.repeat(lab1, 3, axis=0), 3, axis=1))
    # measured (300x225 -> 900x675): png 99.5 vs 98.6 %, jpeg q70 97.8 vs 97.2 %
    assert rebuilt.pixel_accuracy >= enlarged.pixel_accuracy + 0.004, (rebuilt, enlarged)
    assert rebuilt.mean_iou > enlarged.mean_iou
    assert rebuilt.hairline_recall >= enlarged.hairline_recall - 0.01


def _specks(masks: list[bytes], max_area: float) -> int:
    total = 0
    for png in masks:
        m = (np.asarray(Image.open(io.BytesIO(png)).convert("L")) > 127).astype(np.uint8)
        _n, _l, stats, _c = cv2.connectedComponentsWithStats(m, connectivity=8)
        total += int(np.count_nonzero(stats[1:, cv2.CC_STAT_AREA] <= max_area))
    return total


def test_rebuilt_screens_add_no_splinters() -> None:
    """Rebuilt screens keep the source's features one-to-one: no new specks to engrave as dust."""
    spec = next(c for c in CASES if c.case_id == "tonal_floral_jpeg")
    fx = build_upscale_fixture(spec, scale=3, width=300, height=225)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / f"splinters{fx.file_ext}"
        path.write_bytes(fx.image_bytes)
        res3 = generate_separation_plates_from_file(
            path, entries=_entries(fx.inks), processing_scale=3
        )
        res1 = generate_separation_plates_from_file(
            path, entries=_entries(fx.inks), processing_scale=1
        )
    specks_1x = _specks([p.mask_png_bytes for p in res1.plates], 2)
    specks_3x = _specks([p.mask_png_bytes for p in res3.plates], 2 * 3 * 3)
    # measured: 43 at 1x; 32 at 3x (91 before splinters were handed back to their surroundings)
    assert specks_3x <= specks_1x, (specks_1x, specks_3x)


def _web_art_png(w: int = 60, h: int = 40) -> bytes:
    """Anti-aliased navy disc and gold band on cream, saved without a resolution."""
    ss = 8
    yy, xx = np.mgrid[0 : h * ss, 0 : w * ss].astype(np.float32) / ss
    lab = np.zeros((h * ss, w * ss), np.uint8)
    lab[(xx - w * 0.35) ** 2 + (yy - h * 0.5) ** 2 < (h * 0.32) ** 2] = 1
    lab[(yy > h * 0.15) & (yy < h * 0.3) & (xx > w * 0.6)] = 2
    pal = np.array([(242, 234, 216), (24, 54, 111), (184, 154, 88)], np.float32)
    rgb = pal[lab].reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    buf = io.BytesIO()
    Image.fromarray(np.clip(np.rint(rgb), 0, 255).astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def test_api_rebuilds_web_art_at_working_resolution_and_exports_at_print_size(
    tmp_path: Path,
) -> None:
    app, _sf, password, orgs, _storage, _settings, engine = _build_env(tmp_path)
    try:
        org_id = str(orgs["a"].id)
        client, csrf = _login(app, "prepress@alpha.test", password)
        hdr = {"X-CSRF-Token": csrf}
        base = f"/api/v1/organizations/{org_id}"
        proj = client.post(f"{base}/projects", json={"name": "Web art"}, headers=hdr).json()
        job = client.post(
            f"{base}/projects/{proj['id']}/jobs", json={"name": "Low-res"}, headers=hdr
        ).json()
        jb = f"{base}/jobs/{job['id']}"

        stages = ("new", "colours_confirmed", "screens_ready", "exported")

        def progress() -> str:
            items = client.get(f"{base}/jobs", params={"page_size": 100}).json()["items"]
            value = str(next(j for j in items if j["id"] == job["id"])["progress"])
            # The list filter agrees with the field: the job is found under its own stage only.
            for stage in stages:
                found = client.get(
                    f"{base}/jobs", params={"page_size": 100, "progress": stage}
                ).json()["items"]
                assert (job["id"] in {j["id"] for j in found}) == (stage == value), stage
            both = client.get(
                f"{base}/jobs", params=[("progress", "new"), ("progress", value)]
            ).json()["items"]
            assert job["id"] in {j["id"] for j in both}
            return value

        assert progress() == "new"
        up = client.post(
            f"{jb}/artwork", files={"file": ("web.png", _web_art_png(), "image/png")}, headers=hdr
        )
        assert up.status_code == 201
        ana = client.post(
            f"{jb}/analysis", json={"mode": "quantized", "target_colour_count": 3}, headers=hdr
        )
        assert ana.status_code == 202
        pal_id = client.get(f"{jb}/analysis").json()["latest_palette"]["id"]
        client.patch(f"{base}/palettes/{pal_id}", json={"is_confirmed": True}, headers=hdr)
        assert progress() == "colours_confirmed"

        state = client.get(f"{jb}/separations").json()
        assert state["config"]["supported_processing_scales"] == ["auto", 1, 2, 3, 4]

        # Default: automatic working resolution (60 px long side -> 4x).
        assert client.post(f"{jb}/separations", json={}, headers=hdr).status_code == 202
        sep = client.get(f"{jb}/separations").json()["active_separation_set"]
        assert (sep["canvas_width"], sep["canvas_height"]) == (240, 160)
        assert sep["settings_json"]["processing_scale"] == "auto"
        assert sep["settings_json"]["input_report"]["processing_scale"] == 4
        assert sep["settings_json"]["input_report"]["source_width"] == 60
        assert progress() == "screens_ready"

        # The print check accepts screens at a whole multiple of the artwork.
        pf = client.post(f"{jb}/revisions/{sep['revision_id']}/preflight", json={}, headers=hdr)
        assert pf.status_code == 201
        checks = {c["check_id"]: c for c in pf.json()["checks"]}
        assert "PF-DIM-001" not in checks or checks["PF-DIM-001"]["status"] == "pass"
        assert not any(c["blocks_export"] for c in pf.json()["checks"])

        # 300 dpi export keeps the artwork's print size (60 px at 72 ppi = 254 mm/12 = 0.83 in).
        exp = client.post(
            f"{jb}/exports",
            json={
                "revision_id": sep["revision_id"],
                "export_format": ExportFormat.ZIP_BUNDLE.value,
                "preflight_report_id": pf.json()["id"],
                "include_tiff_screens": True,
            },
            headers=hdr,
        )
        assert exp.status_code == 202, exp.text
        detail = client.get(f"{base}/exports/{exp.json()['id']}").json()
        assert detail["status"] == "succeeded", detail
        assert progress() == "exported"
        dl = client.get(f"{base}/exports/{exp.json()['id']}/download")
        data = dl.content
        if dl.status_code in (302, 307):
            data = client.get(dl.headers["location"]).content
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            tif = next(n for n in zf.namelist() if n.startswith("screens/") and n.endswith(".tif"))
            with Image.open(io.BytesIO(zf.read(tif))) as im:
                assert im.size == (250, 167)
                assert round(float(im.info["dpi"][0])) == 300
        assert manifest["output_resolution"]["output_width"] == 250

        # An explicit 1x run keeps the artwork's own pixel grid.
        assert (
            client.post(f"{jb}/separations", json={"processing_scale": 1}, headers=hdr).status_code
            == 202
        )
        sep1 = client.get(f"{jb}/separations").json()["active_separation_set"]
        assert (sep1["canvas_width"], sep1["canvas_height"]) == (60, 40)
        bad = client.post(f"{jb}/separations", json={"processing_scale": 5}, headers=hdr)
        assert bad.status_code == 422
    finally:
        engine.dispose()
        get_rate_limiter().reset()
