"""Deterministic structural & perceptual quality validation for Reduced Composites & plate masks."""

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from engines.palette.quantizer import (
    assign_pixels_ciede2000,
    ciede2000_distance_matrix,
    srgb_to_lab,
)

QualityStatus = Literal["passed", "warning", "failed"]


@dataclass(frozen=True)
class QualityIssue:
    """Single structured validation error or advisory warning."""

    code: str
    severity: Literal["error", "warning"]
    message: str
    recommendation: str | None = None


@dataclass(frozen=True)
class PaletteQualitySummary:
    """Perceptual fidelity summary & plate-count guidance computed after palette reduction."""

    quality_status: QualityStatus
    mean_delta_e: float
    p95_delta_e: float
    max_delta_e: float
    coverage_within_tolerance_percent: float
    recommended_target_colours: int | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompositeValidationReport:
    """Complete structural & perceptual validation report for plates + Reduced Composite."""

    is_valid: bool
    quality_status: QualityStatus
    active_plate_count: int
    expected_plate_count: int | None
    opaque_source_pixels: int
    covered_opaque_pixels: int
    missing_opaque_pixels: int
    unexpected_transparent_holes: int
    unexpected_composite_colors: int
    invalid_alpha_pixels: int
    plate_composite_desync_pixels: int
    total_speckle_count: int
    excessive_speckles: bool
    fractured_plate_count: int
    mean_delta_e: float
    p95_delta_e: float
    max_delta_e: float
    coverage_within_tolerance_percent: float
    recommended_target_colours: int | None
    issues: tuple[QualityIssue, ...] = ()


def estimate_recommended_target_count(
    unique_rgb: NDArray[np.uint8],
    counts: NDArray[np.int64],
    palette_rgb: NDArray[np.uint8],
    *,
    current_count: int,
    max_target_colours: int = 16,
) -> int | None:
    """
    Estimate whether increasing target plate count materially improves perceptual fidelity.

    Computes how many additional CIEDE2000-distinct residual clusters (`DE00 >= 11.5`) carry
    meaningful pixel weight when current `target_colour_count` leaves high reconstruction error.
    """
    if len(unique_rgb) == 0 or len(palette_rgb) == 0:
        return None
    u_lab = srgb_to_lab(unique_rgb)
    p_lab = srgb_to_lab(palette_rgb)
    nearest_idx, _ = assign_pixels_ciede2000(u_lab, p_lab)

    # Batch CIEDE2000 directly against assigned swatch for fast residual measurement.
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import colour

        de_vals = np.asarray(
            colour.delta_E(u_lab, p_lab[nearest_idx], method="CIE 2000"),
            dtype=np.float64,
        )

    total_px = float(np.sum(counts))
    if total_px <= 0.0:
        return None

    # Sort descending by residual magnitude to identify uncovered distinct clusters.
    high_mask = de_vals >= 11.5
    if not np.any(high_mask):
        return None

    hi_lab = u_lab[high_mask]
    hi_counts = counts[high_mask]
    hi_de = de_vals[high_mask]
    order = np.argsort(-(hi_counts.astype(np.float64) * hi_de))
    hi_lab = hi_lab[order]
    hi_counts = hi_counts[order]

    extra_centers: list[NDArray[np.float64]] = []
    min_share = 0.0020 * total_px
    limit = min(len(hi_lab), 1500)
    max_extra = max(0, min(max_target_colours, 16) - current_count)
    for i in range(limit):
        if len(extra_centers) >= max_extra:
            break
        if float(hi_counts[i]) < min_share and float(hi_de[order[i]]) < 18.0:
            continue
        row = hi_lab[i : i + 1]
        if extra_centers:
            prev = np.vstack(extra_centers)
            if float(np.min(ciede2000_distance_matrix(row, prev))) < 11.5:
                continue
        extra_centers.append(hi_lab[i])

    if not extra_centers:
        # At least +2 if significant residual area failed 11.5 DE threshold
        if float(hi_counts.sum()) / total_px >= 0.06:
            return min(max_target_colours, current_count + 2)
        return None

    suggested = min(max_target_colours, current_count + max(2, len(extra_centers)))
    return suggested if suggested > current_count else None


def evaluate_palette_quality_summary(
    unique_rgb: NDArray[np.uint8],
    counts: NDArray[np.int64],
    palette_rgb: NDArray[np.uint8],
    *,
    requested_target_count: int | None,
    unique_colour_count: int,
    max_target_colours: int = 64,
) -> PaletteQualitySummary:
    """Measure pixel-weighted CIEDE2000 error and warn when target count is tight."""
    if len(unique_rgb) == 0 or len(palette_rgb) == 0:
        return PaletteQualitySummary(
            quality_status="failed",
            mean_delta_e=0.0,
            p95_delta_e=0.0,
            max_delta_e=0.0,
            coverage_within_tolerance_percent=0.0,
            recommended_target_colours=None,
            warnings=("Palette contains no extracted swatches.",),
        )

    u_lab = srgb_to_lab(unique_rgb)
    p_lab = srgb_to_lab(palette_rgb)
    nearest_idx, _ = assign_pixels_ciede2000(u_lab, p_lab)

    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import colour

        de_vals = np.asarray(
            colour.delta_E(u_lab, p_lab[nearest_idx], method="CIE 2000"),
            dtype=np.float64,
        )

    counts_f = counts.astype(np.float64)
    total = float(np.sum(counts_f)) or 1.0
    mean_de = round(float(np.sum(de_vals * counts_f) / total), 2)
    max_de = round(float(np.max(de_vals)), 2)
    within_tol = round(
        (float(np.sum(counts_f[de_vals <= 12.0])) / total) * 100.0,
        2,
    )

    # Exact weighted 95th percentile
    sort_idx = np.argsort(de_vals)
    sorted_de = de_vals[sort_idx]
    cum_w = np.cumsum(counts_f[sort_idx]) / total
    p95_pos = int(np.searchsorted(cum_w, 0.95, side="left"))
    p95_pos = min(max(0, p95_pos), len(sorted_de) - 1)
    p95_de = round(float(sorted_de[p95_pos]), 2)

    warnings_list: list[str] = []
    status: QualityStatus = "passed"
    recommended: int | None = None

    if (
        requested_target_count is not None
        and unique_colour_count > len(palette_rgb)
        and len(palette_rgb) < requested_target_count
    ):
        status = "warning"
        warnings_list.append(
            f"Generated {len(palette_rgb)} distinct plates instead of requested "
            f"{requested_target_count} due to strict similarity merging."
        )

    if within_tol < 90.0 or p95_de > 13.5 or (mean_de > 8.0 and max_de > 20.0):
        status = "warning"
        recommended = estimate_recommended_target_count(
            unique_rgb,
            counts,
            palette_rgb,
            current_count=len(palette_rgb),
            max_target_colours=min(max_target_colours, 16),
        )
        if recommended is not None:
            warnings_list.append(
                f"{len(palette_rgb)} plates leave noticeable colour loss "
                f"(95th pct ΔE00 {p95_de:.1f}, within-tolerance {within_tol:.1f}%). "
                f"Try {recommended} plates for higher colour fidelity."
            )
        else:
            warnings_list.append(
                f"{len(palette_rgb)} plates leave elevated colour error "
                f"(95th pct ΔE00 {p95_de:.1f}, within-tolerance {within_tol:.1f}%)."
            )

    return PaletteQualitySummary(
        quality_status=status,
        mean_delta_e=mean_de,
        p95_delta_e=p95_de,
        max_delta_e=max_de,
        coverage_within_tolerance_percent=within_tol,
        recommended_target_colours=recommended,
        warnings=tuple(warnings_list),
    )


def validate_composite_and_plates(
    *,
    comp_rgba: NDArray[np.uint8],
    visible_mask: NDArray[np.bool_],
    label_map: NDArray[np.int32],
    plate_rgbs: list[tuple[int, int, int]],
    plate_selected: list[bool],
    plate_speckle_counts: list[int] | None = None,
    plate_island_counts: list[int] | None = None,
    mean_delta_e: float = 0.0,
    p95_delta_e: float = 0.0,
    max_delta_e: float = 0.0,
    coverage_within_tolerance_percent: float = 100.0,
    recommended_target_colours: int | None = None,
    expected_plate_count: int | None = None,
    allow_unassigned: bool = False,
) -> CompositeValidationReport:
    """
    Deterministically audit structural plate-to-composite consistency and perceptual accuracy.

    Critical structural defects mark `is_valid = False` and `quality_status = "failed"`.
    """
    h, w = visible_mask.shape
    opaque_source_pixels = int(np.count_nonzero(visible_mask))
    selected_indices = [i for i, sel in enumerate(plate_selected) if sel]
    all_selected = len(selected_indices) == len(plate_selected)

    active_union = np.zeros((h, w), dtype=np.bool_)
    expected_rgb = np.zeros((h, w, 3), dtype=np.uint8)
    for idx in selected_indices:
        m = label_map == idx
        if np.any(m):
            active_union |= m
            r, g, b = plate_rgbs[idx]
            expected_rgb[m] = [r, g, b]

    covered_opaque_pixels = int(np.count_nonzero(visible_mask & active_union))
    if allow_unassigned or not all_selected:
        missing_opaque_pixels = 0
        unexpected_transparent_holes = int(
            np.count_nonzero(active_union & (comp_rgba[:, :, 3] == 0))
        )
    else:
        missing_opaque_pixels = int(np.count_nonzero(visible_mask & (label_map < 0)))
        unexpected_transparent_holes = int(
            np.count_nonzero(visible_mask & (comp_rgba[:, :, 3] == 0))
        )

    comp_alpha = comp_rgba[:, :, 3]
    comp_opaque = comp_alpha > 0
    invalid_alpha_pixels = int(
        np.count_nonzero(
            (comp_opaque & ~active_union) | (active_union & ~comp_opaque)
        )
    )

    rgb_mismatch = active_union & np.any(comp_rgba[:, :, :3] != expected_rgb, axis=2)
    plate_composite_desync_pixels = int(
        np.count_nonzero((comp_opaque != active_union) | rgb_mismatch)
    )

    allowed_packed = {
        ((int(plate_rgbs[idx][0]) << 16) | (int(plate_rgbs[idx][1]) << 8) | int(plate_rgbs[idx][2]))
        for idx in selected_indices
    }
    unexpected_composite_colors = 0
    if np.any(comp_opaque):
        vis_rgb = comp_rgba[comp_opaque][:, :3]
        vis_packed = (
            (vis_rgb[:, 0].astype(np.uint32) << 16)
            | (vis_rgb[:, 1].astype(np.uint32) << 8)
            | vis_rgb[:, 2].astype(np.uint32)
        )
        uniq_vis = np.unique(vis_packed)
        disallowed = [int(v) for v in uniq_vis.tolist() if int(v) not in allowed_packed]
        if disallowed:
            unexpected_composite_colors = int(np.count_nonzero(np.isin(vis_packed, disallowed)))

    total_speckles = int(sum(plate_speckle_counts)) if plate_speckle_counts else 0
    # Relative threshold normalized by canvas area & plate count
    speckle_limit = max(350, int((h * w) * 0.0020))
    excessive_speckles = total_speckles > speckle_limit

    fractured_plate_count = 0
    if plate_island_counts:
        fractured_plate_count = sum(1 for c in plate_island_counts if c > 450)

    issues: list[QualityIssue] = []
    if plate_composite_desync_pixels > 0:
        issues.append(
            QualityIssue(
                code="PLATE_COMPOSITE_DESYNC",
                severity="error",
                message=(
                    f"{plate_composite_desync_pixels:,} pixels differ between active plate masks "
                    "and the reconstructed composite."
                ),
                recommendation="Rebuild the reduced composite directly from active plate masks.",
            )
        )
    if unexpected_composite_colors > 0:
        issues.append(
            QualityIssue(
                code="UNEXPECTED_COMPOSITE_COLORS",
                severity="error",
                message=(
                    f"Reduced composite contains {unexpected_composite_colors:,} pixels outside "
                    "the approved active palette."
                ),
                recommendation="Ensure composite rendering avoids blended or interpolated colors.",
            )
        )
    if unexpected_transparent_holes > 0 or missing_opaque_pixels > 0:
        issues.append(
            QualityIssue(
                code="MISSING_OPAQUE_PIXELS",
                severity="error",
                message=(
                    f"Detected {unexpected_transparent_holes:,} unexpected transparent holes and "
                    f"{missing_opaque_pixels:,} unassigned opaque pixels."
                ),
                recommendation="Verify alpha thresholds and ensure full pixel-to-plate coverage.",
            )
        )
    if invalid_alpha_pixels > 0:
        issues.append(
            QualityIssue(
                code="INVALID_ALPHA_VALUES",
                severity="error",
                message=(
                    f"{invalid_alpha_pixels:,} pixels have mismatched alpha vs active plates."
                ),
                recommendation="Preserve source alpha cleanly on active pixels only.",
            )
        )
    if (
        expected_plate_count is not None
        and len(plate_rgbs) != expected_plate_count
        and opaque_source_pixels > 0
    ):
        issues.append(
            QualityIssue(
                code="PLATE_COUNT_MISMATCH",
                severity="warning",
                message=(
                    f"Generated {len(plate_rgbs)} plates against target of {expected_plate_count}."
                ),
                recommendation="Re-run analysis or adjust target plate count.",
            )
        )
    if excessive_speckles or fractured_plate_count > 0:
        issues.append(
            QualityIssue(
                code="EXCESSIVE_FRAGMENTS",
                severity="warning",
                message=(
                    f"Detected {total_speckle_count_label(total_speckles)} isolated fragments "
                    f"across {len(plate_rgbs)} plates."
                ),
                recommendation=(
                    "Enable Light (16 px) speckle cleanup or increase target palette size."
                ),
            )
        )
    if (
        coverage_within_tolerance_percent < 90.0
        or p95_delta_e > 13.5
        or (mean_delta_e > 8.0 and max_delta_e > 20.0)
    ):
        rec = (
            f"Increase palette target to {recommended_target_colours} plates "
            "to capture missed tones."
            if recommended_target_colours is not None
            else "Increase target plate count or pin missing hotspot colours from Heatmap."
        )
        issues.append(
            QualityIssue(
                code="HIGH_RECONSTRUCTION_ERROR",
                severity="warning",
                message=(
                    f"Perceptual colour difference is elevated (95th pct ΔE00 {p95_delta_e:.1f}, "
                    f"{coverage_within_tolerance_percent:.1f}% within ≤12 ΔE)."
                ),
                recommendation=rec,
            )
        )

    has_error = any(item.severity == "error" for item in issues)
    has_warning = any(item.severity == "warning" for item in issues)
    status: QualityStatus = "failed" if has_error else ("warning" if has_warning else "passed")

    return CompositeValidationReport(
        is_valid=not has_error,
        quality_status=status,
        active_plate_count=len(selected_indices),
        expected_plate_count=expected_plate_count,
        opaque_source_pixels=opaque_source_pixels,
        covered_opaque_pixels=covered_opaque_pixels,
        missing_opaque_pixels=missing_opaque_pixels,
        unexpected_transparent_holes=unexpected_transparent_holes,
        unexpected_composite_colors=unexpected_composite_colors,
        invalid_alpha_pixels=invalid_alpha_pixels,
        plate_composite_desync_pixels=plate_composite_desync_pixels,
        total_speckle_count=total_speckles,
        excessive_speckles=excessive_speckles,
        fractured_plate_count=fractured_plate_count,
        mean_delta_e=round(float(mean_delta_e), 2),
        p95_delta_e=round(float(p95_delta_e), 2),
        max_delta_e=round(float(max_delta_e), 2),
        coverage_within_tolerance_percent=round(float(coverage_within_tolerance_percent), 2),
        recommended_target_colours=recommended_target_colours,
        issues=tuple(issues),
    )


def total_speckle_count_label(count: int) -> str:
    return f"{count:,}"


def validation_report_to_dict(report: CompositeValidationReport) -> dict[str, Any]:
    """Serialize validation report safely into JSON-compatible dict."""
    return {
        "is_valid": report.is_valid,
        "quality_status": report.quality_status,
        "active_plate_count": report.active_plate_count,
        "expected_plate_count": report.expected_plate_count,
        "opaque_source_pixels": report.opaque_source_pixels,
        "covered_opaque_pixels": report.covered_opaque_pixels,
        "missing_opaque_pixels": report.missing_opaque_pixels,
        "unexpected_transparent_holes": report.unexpected_transparent_holes,
        "unexpected_composite_colors": report.unexpected_composite_colors,
        "invalid_alpha_pixels": report.invalid_alpha_pixels,
        "plate_composite_desync_pixels": report.plate_composite_desync_pixels,
        "total_speckle_count": report.total_speckle_count,
        "excessive_speckles": report.excessive_speckles,
        "fractured_plate_count": report.fractured_plate_count,
        "mean_delta_e": report.mean_delta_e,
        "p95_delta_e": report.p95_delta_e,
        "max_delta_e": report.max_delta_e,
        "coverage_within_tolerance_percent": report.coverage_within_tolerance_percent,
        "recommended_target_colours": report.recommended_target_colours,
        "issues": [
            {
                "code": issue.code,
                "severity": issue.severity,
                "message": issue.message,
                "recommendation": issue.recommendation,
            }
            for issue in report.issues
        ],
    }
