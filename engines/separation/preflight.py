"""Pure deterministic preflight validation engine for revision plates (`SRS FR-PF-001..010`)."""

import re
from dataclasses import dataclass
from typing import Any, Literal

import cv2
import numpy as np

from engines.separation.engine import (
    SeparationEngineError,
    decode_plate_mask_alpha_png,
)

PREFLIGHT_ALGORITHM_NAME = "textile_studio_structural_preflight"
PREFLIGHT_ALGORITHM_VERSION = "1.0.0"

PreflightSeverity = Literal["pass", "warning", "error"]
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class PreflightPlateInput:
    """Saved or working separation plate metadata + binary mask PNG bytes for inspection."""

    plate_id: str
    name: str
    colour_hex: str
    rgb_r: int
    rgb_g: int
    rgb_b: int
    canvas_width: int
    canvas_height: int
    origin_x: int
    origin_y: int
    is_visible: bool
    sort_order: int
    mask_png_bytes: bytes | None
    palette_entry_id: str | None = None


@dataclass(frozen=True)
class PreflightPaletteEntryInput:
    """Palette swatch entry referenced by the revision's separation set."""

    entry_id: str
    display_name: str
    hex_value: str
    is_selected: bool


@dataclass(frozen=True)
class PreflightEvaluationInput:
    """Complete immutable input snapshot evaluated by the preflight service."""

    job_id: str
    revision_id: str | None
    revision_number: int | None
    revision_status: str | None
    is_working_draft: bool
    has_unsaved_edits: bool
    source_present: bool
    source_format: str | None
    source_width: int | None
    source_height: int | None
    source_checksum_sha256: str | None
    embedded_dpi_x: float | None
    embedded_dpi_y: float | None
    separation_set_id: str | None
    canvas_width: int | None
    canvas_height: int | None
    origin_x: int | None
    origin_y: int | None
    algorithm_version: str | None
    plates: list[PreflightPlateInput]
    palette_entries: list[PreflightPaletteEntryInput]
    target_dpi: float | None = None
    strict_dpi_blocking: bool = False
    flag_tiny_speckles: bool = True
    mask_representation: Literal["binary", "grayscale"] = "binary"
    soft_alpha_core_threshold: int = 16


@dataclass(frozen=True)
class PreflightCheckResult:
    """Single actionable SRS preflight finding (`TAD §9.2`)."""

    check_id: str
    severity: PreflightSeverity
    message: str
    affected_asset: str | None
    suggested_action: str | None
    blocks_export: bool
    plate_id: str | None = None


@dataclass(frozen=True)
class PreflightEvaluationResult:
    """Aggregate preflight validation outcome for a revision."""

    overall_status: PreflightSeverity
    error_count: int
    warning_count: int
    has_blocking_errors: bool
    algorithm_name: str
    algorithm_version: str
    disclaimer: str
    checks: list[PreflightCheckResult]
    summary_json: dict[str, Any]


def _check_revision_saved(data: PreflightEvaluationInput) -> list[PreflightCheckResult]:
    if data.revision_id is None:
        return [
            PreflightCheckResult(
                check_id="PF-REV-001",
                severity="error",
                message="No saved revision exists on this job to validate for export.",
                affected_asset="revision",
                suggested_action="Generate separation plates first so a saved revision exists.",
                blocks_export=True,
            )
        ]
    if data.is_working_draft or data.has_unsaved_edits:
        return [
            PreflightCheckResult(
                check_id="PF-REV-001",
                severity="error",
                message=(
                    "Revision has unsaved working-draft plate edits and cannot be exported until "
                    "saved."
                ),
                affected_asset=f"revision:{data.revision_id}",
                suggested_action="Save your plate edits as an immutable revision before preflight.",
                blocks_export=True,
            )
        ]
    return [
        PreflightCheckResult(
            check_id="PF-REV-001",
            severity="pass",
            message=(
                f"Revision #{data.revision_number or '?'} is saved and locked from draft drift."
            ),
            affected_asset=f"revision:{data.revision_id}",
            suggested_action=None,
            blocks_export=False,
        )
    ]


def _check_source_artwork(data: PreflightEvaluationInput) -> list[PreflightCheckResult]:
    if not data.source_present:
        return [
            PreflightCheckResult(
                check_id="PF-SRC-001",
                severity="error",
                message="Active source artwork is missing from this job.",
                affected_asset="source_artwork",
                suggested_action="Upload supported PNG or JPEG source artwork to the job.",
                blocks_export=True,
            )
        ]
    fmt = (data.source_format or "").lower()
    if fmt not in {"image/png", "image/jpeg", "png", "jpeg", "jpg"}:
        return [
            PreflightCheckResult(
                check_id="PF-SRC-001",
                severity="error",
                message=f"Unsupported source artwork format '{data.source_format or 'unknown'}'.",
                affected_asset="source_artwork",
                suggested_action="Re-upload the source design in PNG or JPEG format.",
                blocks_export=True,
            )
        ]
    return [
        PreflightCheckResult(
            check_id="PF-SRC-001",
            severity="pass",
            message=(
                f"Source artwork verified ({fmt}, {data.source_width}x{data.source_height} px)."
            ),
            affected_asset="source_artwork",
            suggested_action=None,
            blocks_export=False,
        )
    ]


def _check_required_metadata(data: PreflightEvaluationInput) -> list[PreflightCheckResult]:
    missing: list[str] = []
    if not data.separation_set_id:
        missing.append("separation_set_id")
    if not data.algorithm_version:
        missing.append("algorithm_version")
    if not data.source_checksum_sha256:
        missing.append("source_checksum_sha256")
    if data.canvas_width is None or data.canvas_height is None:
        missing.append("canvas_dimensions")

    if missing:
        return [
            PreflightCheckResult(
                check_id="PF-META-001",
                severity="error",
                message=f"Required traceability metadata is missing: {', '.join(missing)}.",
                affected_asset="revision_metadata",
                suggested_action="Regenerate or re-save the separation revision cleanly.",
                blocks_export=True,
            )
        ]
    return [
        PreflightCheckResult(
            check_id="PF-META-001",
            severity="pass",
            message=(
                "Required revision checksum, algorithm version, and canvas metadata are present."
            ),
            affected_asset="revision_metadata",
            suggested_action=None,
            blocks_export=False,
        )
    ]


def _check_palette_and_sync(data: PreflightEvaluationInput) -> list[PreflightCheckResult]:
    results: list[PreflightCheckResult] = []
    if not data.plates:
        return [
            PreflightCheckResult(
                check_id="PF-PAL-001",
                severity="error",
                message="Separation revision contains zero colour plates.",
                affected_asset="plates",
                suggested_action="Run colour separation with a confirmed palette before preflight.",
                blocks_export=True,
            )
        ]

    invalid_hex_plates = [
        p for p in data.plates if not _HEX_RE.match(p.colour_hex or "")
    ]
    if invalid_hex_plates:
        for plate in invalid_hex_plates:
            results.append(
                PreflightCheckResult(
                    check_id="PF-PAL-002",
                    severity="error",
                    message=(
                        f"Plate '{plate.name}' has invalid colour reference '{plate.colour_hex}'."
                    ),
                    affected_asset=f"plate:{plate.name}",
                    plate_id=plate.plate_id,
                    suggested_action="Assign a valid #RRGGBB swatch colour to the plate.",
                    blocks_export=True,
                )
            )

    if data.palette_entries:
        selected_ids = {e.entry_id for e in data.palette_entries if e.is_selected}
        plate_entry_ids = {p.palette_entry_id for p in data.plates if p.palette_entry_id}
        missing_from_plates = sorted(selected_ids - plate_entry_ids)
        unexpected_in_plates = sorted(plate_entry_ids - selected_ids) if selected_ids else []
        if missing_from_plates or unexpected_in_plates:
            results.append(
                PreflightCheckResult(
                    check_id="PF-PAL-003",
                    severity="warning",
                    message=(
                        "Separation plates differ from current palette selection "
                        f"(missing={len(missing_from_plates)}, "
                        f"unexpected={len(unexpected_in_plates)})."
                    ),
                    affected_asset="palette",
                    suggested_action=(
                        "Confirm whether plate edits/splits intentionally diverged or re-run."
                    ),
                    blocks_export=False,
                )
            )

    if not results:
        results.append(
            PreflightCheckResult(
                check_id="PF-PAL-001",
                severity="pass",
                message=f"All {len(data.plates)} plate colour references are valid.",
                affected_asset="palette",
                suggested_action=None,
                blocks_export=False,
            )
        )
    return results


def _check_plates_geometry_and_content(
    data: PreflightEvaluationInput,
) -> tuple[list[PreflightCheckResult], dict[str, Any]]:
    checks: list[PreflightCheckResult] = []
    if not data.plates or data.canvas_width is None or data.canvas_height is None:
        return checks, {
            "empty_plates": 0,
            "speckle_plates": 0,
            "total_tiny_speckles": 0,
            "total_fringe_dust": 0,
        }

    expected_w = data.canvas_width
    expected_h = data.canvas_height
    expected_ox = data.origin_x if data.origin_x is not None else 0
    expected_oy = data.origin_y if data.origin_y is not None else 0

    dim_errors = 0
    align_errors = 0
    empty_plates = 0
    speckle_plates = 0
    total_tiny_speckles = 0
    total_fringe_dust = 0

    if (
        data.source_width is not None
        and data.source_height is not None
        and (data.source_width != expected_w or data.source_height != expected_h)
    ):
        dim_errors += 1
        checks.append(
            PreflightCheckResult(
                check_id="PF-DIM-001",
                severity="error",
                message=(
                    f"Separation canvas ({expected_w}x{expected_h}) does not match active source "
                    f"artwork ({data.source_width}x{data.source_height})."
                ),
                affected_asset="separation_set",
                suggested_action="Re-run separation against the active source artwork.",
                blocks_export=True,
            )
        )

    if expected_ox != 0 or expected_oy != 0:
        align_errors += 1
        checks.append(
            PreflightCheckResult(
                check_id="PF-ALIGN-001",
                severity="error",
                message=(
                    f"Separation set origin ({expected_ox}, {expected_oy}) is not aligned "
                    "to (0, 0)."
                ),
                affected_asset="separation_set",
                suggested_action="Regenerate separation plates with clean (0, 0) registration.",
                blocks_export=True,
            )
        )

    decoded_masks: dict[str, np.ndarray] = {}
    eff_alphas: dict[str, np.ndarray] = {}
    for plate in data.plates:
        if (
            plate.canvas_width != expected_w
            or plate.canvas_height != expected_h
            or not plate.mask_png_bytes
        ):
            continue
        try:
            decoded_masks[plate.plate_id] = decode_plate_mask_alpha_png(
                plate.mask_png_bytes,
                expected_width=expected_w,
                expected_height=expected_h,
            )
        except SeparationEngineError:
            continue

    if data.mask_representation == "grayscale" and decoded_masks:
        remain = np.ones((expected_h, expected_w), dtype=np.float32)
        has_occ = False
        for plate in sorted(data.plates, key=lambda p: (p.sort_order, p.name)):
            raw_m = decoded_masks.get(plate.plate_id)
            if raw_m is None:
                continue
            if has_occ:
                raw_f = raw_m.astype(np.float32) / np.float32(255.0)
                eff_u8 = np.clip(np.rint(raw_f * remain * np.float32(255.0)), 0, 255).astype(
                    np.uint8
                )
            else:
                raw_f = None
                eff_u8 = raw_m
            eff_alphas[plate.plate_id] = eff_u8
            if plate.is_visible and np.any(raw_m > 0):
                cur_f = (
                    raw_f
                    if raw_f is not None
                    else (raw_m.astype(np.float32) / np.float32(255.0))
                )
                remain *= np.float32(1.0) - cur_f
                has_occ = True

    for plate in data.plates:
        if plate.canvas_width != expected_w or plate.canvas_height != expected_h:
            dim_errors += 1
            checks.append(
                PreflightCheckResult(
                    check_id="PF-DIM-002",
                    severity="error",
                    message=(
                        f"Plate '{plate.name}' metadata dimensions "
                        f"({plate.canvas_width}x{plate.canvas_height}) do not match canvas "
                        f"({expected_w}x{expected_h})."
                    ),
                    affected_asset=f"plate:{plate.name}",
                    plate_id=plate.plate_id,
                    suggested_action="Regenerate or re-save the misaligned plate.",
                    blocks_export=True,
                )
            )
            continue

        if plate.origin_x != expected_ox or plate.origin_y != expected_oy:
            align_errors += 1
            checks.append(
                PreflightCheckResult(
                    check_id="PF-ALIGN-002",
                    severity="error",
                    message=(
                        f"Plate '{plate.name}' origin ({plate.origin_x}, {plate.origin_y}) "
                        f"does not match separation origin ({expected_ox}, {expected_oy})."
                    ),
                    affected_asset=f"plate:{plate.name}",
                    plate_id=plate.plate_id,
                    suggested_action=(
                        "Reset registration origin to (0, 0) by regenerating separations."
                    ),
                    blocks_export=True,
                )
            )

        if not plate.mask_png_bytes:
            dim_errors += 1
            checks.append(
                PreflightCheckResult(
                    check_id="PF-MASK-001",
                    severity="error",
                    message=f"Plate '{plate.name}' binary mask asset is missing.",
                    affected_asset=f"plate:{plate.name}",
                    plate_id=plate.plate_id,
                    suggested_action="Regenerate colour separations so all plate masks exist.",
                    blocks_export=True,
                )
            )
            continue

        if plate.plate_id in decoded_masks:
            mask_alpha = decoded_masks[plate.plate_id]
        else:
            try:
                mask_alpha = decode_plate_mask_alpha_png(
                    plate.mask_png_bytes,
                    expected_width=expected_w,
                    expected_height=expected_h,
                )
            except SeparationEngineError as exc:
                dim_errors += 1
                checks.append(
                    PreflightCheckResult(
                        check_id="PF-DIM-003",
                        severity="error",
                        message=f"Plate '{plate.name}': {exc.message}",
                        affected_asset=f"plate:{plate.name}",
                        plate_id=plate.plate_id,
                        suggested_action="Regenerate or restore a valid mask image for this plate.",
                        blocks_export=True,
                    )
                )
                continue

        fg_pixels = int(np.count_nonzero(mask_alpha > 0))
        if fg_pixels == 0:
            empty_plates += 1
            checks.append(
                PreflightCheckResult(
                    check_id="PF-EMPTY-001",
                    severity="warning",
                    message=(
                        f"Plate '{plate.name}' contains zero painted/active pixels (empty plate)."
                    ),
                    affected_asset=f"plate:{plate.name}",
                    plate_id=plate.plate_id,
                    suggested_action=(
                        "Verify whether an empty plate is expected or merge/remove unused plates "
                        "before export."
                    ),
                    blocks_export=False,
                )
            )
        elif data.flag_tiny_speckles:
            if data.mask_representation == "grayscale":
                core_thresh = max(9, min(255, int(data.soft_alpha_core_threshold)))
                eval_alpha = eff_alphas.get(plate.plate_id, mask_alpha)
                # Inspect true geometric islands on the plate's >= core_thresh support,
                # ignoring occluded underbase islands whose effective visible ink is < core_thresh.
                raw_core_u8 = (mask_alpha >= core_thresh).astype(np.uint8)
                num_core, cc_core, stats_core, _ = cv2.connectedComponentsWithStats(
                    raw_core_u8, connectivity=8
                )
                core_tiny = 0
                occluded_tiny = 0
                if num_core > 1:
                    small_ids = np.flatnonzero(stats_core[1:, cv2.CC_STAT_AREA] <= 2) + 1
                    if small_ids.size > 0:
                        small_mask = np.isin(cc_core, small_ids)
                        eff_above = small_mask & (eval_alpha >= core_thresh)
                        active_core_ids = np.unique(cc_core[eff_above])
                        core_tiny = int(np.count_nonzero(active_core_ids > 0))
                        occluded_tiny = int(small_ids.size) - core_tiny
                fringe_only_u8 = ((mask_alpha > 0) & (mask_alpha < core_thresh)).astype(np.uint8)
                num_fringe, _cc_fr, stats_fr, _ = cv2.connectedComponentsWithStats(
                    fringe_only_u8, connectivity=8
                )
                fringe_tiny = (
                    int(np.count_nonzero(stats_fr[1:, cv2.CC_STAT_AREA] <= 2))
                    if num_fringe > 1
                    else 0
                ) + occluded_tiny
                total_tiny_speckles += core_tiny
                total_fringe_dust += fringe_tiny
                if core_tiny >= 25:
                    speckle_plates += 1
                    fringe_note = (
                        f" ({fringe_tiny} faint anti-aliased fringe dust islands below opacity "
                        f"{core_thresh}/255 ignored as soft edges)"
                        if fringe_tiny > 0
                        else ""
                    )
                    checks.append(
                        PreflightCheckResult(
                            check_id="PF-SPECKLE-001",
                            severity="warning",
                            message=(
                                f"Plate '{plate.name}' contains {core_tiny} print-blocking "
                                f"1-2 px ink islands (alpha >= {core_thresh}/255){fringe_note}."
                            ),
                            affected_asset=f"plate:{plate.name}",
                            plate_id=plate.plate_id,
                            suggested_action=(
                                "Re-run separation with higher Speckle Cleanup (e.g., 4-8 px) "
                                "or inspect small noise islands in the Plate Editor if unwanted."
                            ),
                            blocks_export=False,
                        )
                    )
            else:
                mask_u8 = (mask_alpha > 0).astype(np.uint8)
                num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
                    mask_u8, connectivity=8
                )
                if num_labels > 1:
                    areas = stats[1:, cv2.CC_STAT_AREA]
                    tiny_count = int(np.count_nonzero(areas <= 2))
                    total_tiny_speckles += tiny_count
                    if tiny_count >= 25:
                        speckle_plates += 1
                        checks.append(
                            PreflightCheckResult(
                                check_id="PF-SPECKLE-001",
                                severity="warning",
                                message=(
                                    f"Plate '{plate.name}' contains {tiny_count} tiny isolated "
                                    "1-2 px regions."
                                ),
                                affected_asset=f"plate:{plate.name}",
                                plate_id=plate.plate_id,
                                suggested_action=(
                                    "Re-run with Speckle Cleanup (2-8 px) or inspect small "
                                    "noise islands in the Plate Editor if unwanted."
                                ),
                                blocks_export=False,
                            )
                        )

    if dim_errors == 0:
        checks.append(
            PreflightCheckResult(
                check_id="PF-DIM-001",
                severity="pass",
                message=(
                    f"All {len(data.plates)} plate masks decoded at aligned "
                    f"{expected_w}x{expected_h} px."
                ),
                affected_asset="plates",
                suggested_action=None,
                blocks_export=False,
            )
        )
    if align_errors == 0:
        checks.append(
            PreflightCheckResult(
                check_id="PF-ALIGN-001",
                severity="pass",
                message=(
                    f"All {len(data.plates)} plates share common origin "
                    f"({expected_ox}, {expected_oy})."
                ),
                affected_asset="plates",
                suggested_action=None,
                blocks_export=False,
            )
        )
    return checks, {
        "empty_plates": empty_plates,
        "speckle_plates": speckle_plates,
        "total_tiny_speckles": total_tiny_speckles,
        "total_fringe_dust": total_fringe_dust,
    }


def _check_optional_target_dpi(data: PreflightEvaluationInput) -> list[PreflightCheckResult]:
    if data.target_dpi is None or data.target_dpi <= 0:
        dpi_desc = (
            f"{data.embedded_dpi_x:.0f}x{data.embedded_dpi_y:.0f} DPI"
            if data.embedded_dpi_x and data.embedded_dpi_y
            else "unspecified"
        )
        return [
            PreflightCheckResult(
                check_id="PF-DPI-001",
                severity="pass",
                message=f"No target DPI requirement configured (source embedded DPI: {dpi_desc}).",
                affected_asset="source_artwork",
                suggested_action=None,
                blocks_export=False,
            )
        ]

    target = float(data.target_dpi)
    if data.embedded_dpi_x is None or data.embedded_dpi_y is None:
        return [
            PreflightCheckResult(
                check_id="PF-DPI-001",
                severity="error" if data.strict_dpi_blocking else "warning",
                message=(
                    f"Configured target DPI ({target:.0f}) could not be verified because source "
                    "artwork has no embedded DPI metadata."
                ),
                affected_asset="source_artwork",
                suggested_action="Confirm physical dimensions/DPI metadata on the source artwork.",
                blocks_export=bool(data.strict_dpi_blocking),
            )
        ]

    min_dpi = min(float(data.embedded_dpi_x), float(data.embedded_dpi_y))
    if min_dpi + 0.5 < target:
        return [
            PreflightCheckResult(
                check_id="PF-DPI-001",
                severity="error" if data.strict_dpi_blocking else "warning",
                message=(
                    f"Embedded artwork DPI ({data.embedded_dpi_x:.0f}x{data.embedded_dpi_y:.0f}) "
                    f"is below configured target ({target:.0f} DPI)."
                ),
                affected_asset="source_artwork",
                suggested_action=f"Provide artwork at least {target:.0f} DPI for target output.",
                blocks_export=bool(data.strict_dpi_blocking),
            )
        ]

    return [
        PreflightCheckResult(
            check_id="PF-DPI-001",
            severity="pass",
            message=(
                f"Embedded DPI ({data.embedded_dpi_x:.0f}x{data.embedded_dpi_y:.0f}) meets "
                f"configured target ({target:.0f} DPI)."
            ),
            affected_asset="source_artwork",
            suggested_action=None,
            blocks_export=False,
        )
    ]


def evaluate_revision_preflight(data: PreflightEvaluationInput) -> PreflightEvaluationResult:
    """Run deterministic SRS structural preflight rules for a job revision."""
    checks: list[PreflightCheckResult] = []
    checks.extend(_check_revision_saved(data))
    checks.extend(_check_source_artwork(data))
    checks.extend(_check_required_metadata(data))
    checks.extend(_check_palette_and_sync(data))
    plate_checks, plate_stats = _check_plates_geometry_and_content(data)
    checks.extend(plate_checks)
    checks.extend(_check_optional_target_dpi(data))

    error_count = sum(1 for item in checks if item.severity == "error")
    warning_count = sum(1 for item in checks if item.severity == "warning")
    has_blocking = any(item.blocks_export for item in checks)
    overall: PreflightSeverity = (
        "error" if error_count > 0 else ("warning" if warning_count > 0 else "pass")
    )

    return PreflightEvaluationResult(
        overall_status=overall,
        error_count=error_count,
        warning_count=warning_count,
        has_blocking_errors=has_blocking,
        algorithm_name=PREFLIGHT_ALGORITHM_NAME,
        algorithm_version=PREFLIGHT_ALGORITHM_VERSION,
        disclaimer=(
            "Generic structural preflight checks only; not physical press-quality certification."
        ),
        checks=checks,
        summary_json={
            "revision_id": data.revision_id,
            "revision_number": data.revision_number,
            "plate_count": len(data.plates),
            "mask_representation": data.mask_representation,
            "empty_plates": plate_stats["empty_plates"],
            "speckle_plates": plate_stats["speckle_plates"],
            "total_tiny_speckles": plate_stats["total_tiny_speckles"],
            "total_fringe_dust": plate_stats["total_fringe_dust"],
            "target_dpi": data.target_dpi,
        },
    )
