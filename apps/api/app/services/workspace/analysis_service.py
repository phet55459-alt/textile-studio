"""Domain services for colour analysis runs, background execution, and editable palettes."""

import logging
import re
import time
import uuid
from typing import Any, Literal, cast

from engines.palette import (
    EXACT_ALGORITHM_NAME,
    EXACT_ALGORITHM_VERSION,
    QUANTIZED_ALGORITHM_NAME,
    QUANTIZED_ALGORITHM_VERSION,
    ExtractionStrategy,
    PaletteEngineError,
    PlateViewMode,
    SwatchMatchRef,
    analyze_image_file,
    build_separation_export_zip_from_file,
    count_unique_colours_file,
    identify_colour,
    inspect_palette_plates_from_file,
    recount_palette_swatches_from_file,
    render_palette_preview_png,
    render_plate_svg_from_file,
    rgb_to_hex,
    sample_pixel_from_file,
)
from engines.palette.analyzer import parse_hex_color
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import (
    AnalysisMode,
    AssetType,
    AuditAction,
    AuditActorType,
    AuditOutcome,
    ProcessingStatus,
    ProcessingTaskType,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.monitoring import report_worker_exception, trim_process_memory
from app.db.base import utcnow
from app.models.processing import Palette, PaletteEntry, ProcessingRun, Revision
from app.models.workspace import ArtworkAsset, Job
from app.schemas.processing import (
    AnalysisConfigRead,
    AnalysisStartRequest,
    CompositeValidationRead,
    JobAnalysisStateRead,
    PaletteEntriesMergeRequest,
    PaletteEntryAddRequest,
    PaletteEntryRead,
    PaletteEntryUpdateRequest,
    PalettePlateInventoryRead,
    PaletteRead,
    PaletteReorderRequest,
    PaletteUpdateRequest,
    PixelSampleRead,
    PlateMetricRead,
    ProcessingRunRead,
    QualityIssueRead,
)
from app.schemas.workspace import ArtworkAssetRead
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend
from app.services.tasks.dispatcher import TaskDispatcher
from app.services.tasks.reconciliation import reconcile_stale_tasks
from app.services.workspace.revisions_service import allocate_next_revision

logger = logging.getLogger(__name__)


def get_analysis_config(settings: Settings) -> AnalysisConfigRead:
    """Return configured colour analysis thresholds and provisional defaults."""
    return AnalysisConfigRead(
        max_exact_colours=settings.analysis_max_exact_colours,
        default_target_colours=settings.analysis_default_target_colours,
        min_target_colours=settings.analysis_min_target_colours,
        max_target_colours=settings.analysis_max_target_colours,
        default_ignore_transparent=settings.analysis_default_ignore_transparent,
        alpha_threshold=settings.analysis_alpha_threshold,
    )


def _get_scoped_job(db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalar(select(Job).where(Job.organization_id == organization_id, Job.id == job_id))
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job not found in this organization.")
    return job


def _get_scoped_run(db: Session, *, organization_id: uuid.UUID, run_id: uuid.UUID) -> ProcessingRun:
    run = db.scalar(
        select(ProcessingRun).where(
            ProcessingRun.organization_id == organization_id,
            ProcessingRun.id == run_id,
        )
    )
    if run is None:
        raise NotFoundError(
            code="PROCESSING_RUN_NOT_FOUND",
            message="Processing run not found in this organization.",
        )
    return run


def _get_scoped_palette(
    db: Session, *, organization_id: uuid.UUID, palette_id: uuid.UUID
) -> Palette:
    palette = db.scalar(
        select(Palette)
        .options(selectinload(Palette.entries))
        .where(Palette.organization_id == organization_id, Palette.id == palette_id)
    )
    if palette is None:
        raise NotFoundError(
            code="PALETTE_NOT_FOUND",
            message="Palette not found in this organization.",
        )
    return palette


def _resolve_active_source_asset(
    db: Session, *, organization_id: uuid.UUID, job: Job
) -> ArtworkAsset | None:
    if job.source_asset_id is not None:
        linked = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.organization_id == organization_id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.id == job.source_asset_id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                ArtworkAsset.is_active.is_(True),
            )
        )
        if linked is not None:
            return linked

    return db.scalar(
        select(ArtworkAsset)
        .where(
            ArtworkAsset.organization_id == organization_id,
            ArtworkAsset.job_id == job.id,
            ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
            ArtworkAsset.is_active.is_(True),
        )
        .order_by(ArtworkAsset.created_at.desc())
    )


def _serialize_palette_entry(entry: PaletteEntry) -> PaletteEntryRead:
    ident = identify_colour((entry.rgb_r, entry.rgb_g, entry.rgb_b))
    return PaletteEntryRead.model_validate(entry).model_copy(
        update={
            "hue_family": ident.hue_family,
            "cmyk": list(ident.cmyk),
            "lab_l": ident.lab_l,
            "lab_a": ident.lab_a,
            "lab_b": ident.lab_b,
            "lch_c": ident.chroma,
            "lch_h": ident.lch_h,
            "reference_code": ident.reference_code,
            "reference_name": ident.reference_name,
            "reference_delta_e": ident.reference_delta_e,
        }
    )


def _serialize_palette(palette: Palette) -> PaletteRead:
    ordered_entries = sorted(
        palette.entries,
        key=lambda item: (item.sort_order, item.entry_key),
    )
    cfg = dict(palette.settings_json or {})
    qs_raw = cfg.get("quality_status", "passed")
    quality_status: Literal["passed", "warning", "failed"] = (
        cast(Literal["passed", "warning", "failed"], qs_raw)
        if qs_raw in ("passed", "warning", "failed")
        else "passed"
    )
    rec_raw = cfg.get("recommended_target_colours")
    rec_colours = int(rec_raw) if rec_raw is not None else None
    cov_tol_raw = cfg.get("coverage_within_tolerance_percent")
    cov_tol = float(cov_tol_raw) if cov_tol_raw is not None else 100.0
    raw_warnings = cfg.get("quality_warnings")
    warnings_list = (
        [str(item) for item in raw_warnings if isinstance(item, str)]
        if isinstance(raw_warnings, list)
        else []
    )
    return PaletteRead(
        id=palette.id,
        created_at=palette.created_at,
        updated_at=palette.updated_at,
        organization_id=palette.organization_id,
        job_id=palette.job_id,
        revision_id=palette.revision_id,
        processing_run_id=palette.processing_run_id,
        source_asset_id=palette.source_asset_id,
        name=palette.name,
        analysis_mode=palette.analysis_mode,
        algorithm_name=palette.algorithm_name,
        algorithm_version=palette.algorithm_version,
        settings_json=palette.settings_json,
        source_checksum_sha256=palette.source_checksum_sha256,
        target_colour_count=palette.target_colour_count,
        ignore_transparent=palette.ignore_transparent,
        total_pixels=palette.total_pixels,
        analyzed_pixels=palette.analyzed_pixels,
        transparent_pixels=palette.transparent_pixels,
        unique_colour_count=palette.unique_colour_count,
        is_confirmed=palette.is_confirmed,
        confirmed_at=palette.confirmed_at,
        confirmed_by_id=palette.confirmed_by_id,
        entries=[_serialize_palette_entry(entry) for entry in ordered_entries],
        quality_status=quality_status,
        mean_delta_e=float(cfg.get("mean_delta_e", 0.0) or 0.0),
        p95_delta_e=float(cfg.get("p95_delta_e", 0.0) or 0.0),
        coverage_within_tolerance_percent=cov_tol,
        recommended_target_colours=rec_colours,
        quality_warnings=warnings_list,
    )


def _recompute_palette_coverage(palette: Palette, entries: list[PaletteEntry]) -> None:
    denominator = palette.analyzed_pixels
    for entry in entries:
        if denominator > 0:
            pct = round((entry.pixel_count / denominator) * 100.0, 2)
            entry.coverage_percent = min(100.0, max(0.0, pct))
        else:
            entry.coverage_percent = 0.0


def _reindex_entries(entries: list[PaletteEntry]) -> None:
    ordered = sorted(entries, key=lambda item: (item.sort_order, item.entry_key))
    for index, entry in enumerate(ordered):
        entry.sort_order = index


def _reset_confirmation(palette: Palette) -> None:
    palette.is_confirmed = False
    palette.confirmed_at = None
    palette.confirmed_by_id = None


def get_job_analysis_state(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
) -> JobAnalysisStateRead:
    """Return active artwork metadata, recent analysis runs, and saved palettes for a job."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=settings.stale_task_timeout_seconds,
        job_id=job.id,
        task_type=ProcessingTaskType.ANALYZE_PALETTE,
    )
    source_asset = _resolve_active_source_asset(
        db,
        organization_id=tenant.organization.id,
        job=job,
    )
    runs = list(
        db.scalars(
            select(ProcessingRun)
            .where(
                ProcessingRun.organization_id == tenant.organization.id,
                ProcessingRun.job_id == job.id,
                ProcessingRun.task_type == ProcessingTaskType.ANALYZE_PALETTE,
            )
            .order_by(ProcessingRun.created_at.desc(), ProcessingRun.id.desc())
            .limit(10)
        ).all()
    )
    palettes = list(
        db.scalars(
            select(Palette)
            .options(selectinload(Palette.entries))
            .where(
                Palette.organization_id == tenant.organization.id,
                Palette.job_id == job.id,
            )
            .order_by(Palette.updated_at.desc(), Palette.created_at.desc(), Palette.id.desc())
            .limit(10)
        ).all()
    )

    detected_unique_colours: int | None = None
    if source_asset is not None:
        if source_asset.detected_unique_colours is not None:
            detected_unique_colours = source_asset.detected_unique_colours
        else:
            cached_match = next(
                (
                    p.unique_colour_count
                    for p in palettes
                    if p.source_asset_id == source_asset.id and p.unique_colour_count > 0
                ),
                None,
            )
            if cached_match is not None:
                detected_unique_colours = cached_match
            elif (source_asset.width or 0) * (source_asset.height or 0) <= 25_000_000:
                try:
                    with storage.open_local_copy(source_asset.storage_key) as local_path:
                        detected_unique_colours = count_unique_colours_file(
                            local_path,
                            ignore_transparent=settings.analysis_default_ignore_transparent,
                            alpha_threshold=settings.analysis_alpha_threshold,
                            max_image_pixels=settings.max_image_pixels,
                        )
                except Exception:
                    detected_unique_colours = None
            if detected_unique_colours is not None:
                source_asset.detected_unique_colours = detected_unique_colours
                db.commit()

    exceeds_exact_limit = (
        detected_unique_colours is not None
        and detected_unique_colours > settings.analysis_max_exact_colours
    )

    serialized_palettes = [_serialize_palette(item) for item in palettes]
    serialized_runs = [ProcessingRunRead.model_validate(item) for item in runs]
    return JobAnalysisStateRead(
        job_id=job.id,
        source_asset=ArtworkAssetRead.model_validate(source_asset) if source_asset else None,
        detected_unique_colours=detected_unique_colours,
        exceeds_exact_limit=exceeds_exact_limit,
        latest_run=serialized_runs[0] if serialized_runs else None,
        recent_runs=serialized_runs,
        latest_palette=serialized_palettes[0] if serialized_palettes else None,
        palettes=serialized_palettes,
        config=get_analysis_config(settings),
    )


def execute_analysis_run(
    *,
    run_id: uuid.UUID,
    session_factory: sessionmaker[Session],
    settings: Settings,
    storage: PrivateStorageBackend,
) -> None:
    """Execute a queued colour analysis task in a fresh database session."""
    started_mono = time.monotonic()
    run_job_id: uuid.UUID | None = None
    with session_factory() as db:
        run = db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
        if run is None:
            logger.warning("Skipping colour analysis run %s: record no longer exists.", run_id)
            return
        if run.status not in (ProcessingStatus.QUEUED, ProcessingStatus.RUNNING):
            return
        run_job_id = run.job_id

        run.status = ProcessingStatus.RUNNING
        run.started_at = utcnow()
        run.completed_at = None
        run.progress_percent = 15
        run.progress_stage = "loading_source_artwork"
        run.error_code = None
        run.error_message = None
        db.commit()

        try:
            source_asset = None
            if run.source_asset_id is not None:
                source_asset = db.scalar(
                    select(ArtworkAsset).where(
                        ArtworkAsset.organization_id == run.organization_id,
                        ArtworkAsset.job_id == run.job_id,
                        ArtworkAsset.id == run.source_asset_id,
                        ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                        ArtworkAsset.is_active.is_(True),
                    )
                )
            if source_asset is None:
                job = _get_scoped_job(db, organization_id=run.organization_id, job_id=run.job_id)
                source_asset = _resolve_active_source_asset(
                    db, organization_id=run.organization_id, job=job
                )
            if source_asset is None:
                raise PaletteEngineError(
                    code="NO_SOURCE_ARTWORK",
                    message="Active source artwork is missing. Upload artwork before retrying.",
                )

            run.progress_percent = 45
            run.progress_stage = "analyzing_colours"
            db.commit()

            run_settings: dict[str, Any] = dict(run.settings_json or {})
            raw_mode = str(run_settings.get("mode", AnalysisMode.EXACT.value))
            mode_literal: Literal["exact", "quantized"] = (
                "quantized" if raw_mode == AnalysisMode.QUANTIZED.value else "exact"
            )
            raw_strategy = str(run_settings.get("strategy", "auto"))
            strategy_val: ExtractionStrategy = (
                cast(ExtractionStrategy, raw_strategy)
                if raw_strategy in ("auto", "spot_graphic", "photographic")
                else "auto"
            )
            auto_colour_count = bool(run_settings.get("auto_colour_count", False))
            perceptual_grouping = bool(run_settings.get("perceptual_grouping", False))
            exact_grouping_max_plates = int(
                run_settings.get("exact_grouping_max_plates", 32)
            )
            ignore_border_background = bool(run_settings.get("ignore_border_background", False))
            locked_hexes = [str(item) for item in run_settings.get("locked_hex_colours", [])]
            locked_names_raw = run_settings.get("locked_names", {})
            locked_names: dict[str, str] = (
                {str(k).upper(): str(v) for k, v in locked_names_raw.items()}
                if isinstance(locked_names_raw, dict)
                else {}
            )

            with storage.open_local_copy(source_asset.storage_key) as local_path:
                analysis_result = analyze_image_file(
                    local_path,
                    mode=mode_literal,
                    target_colour_count=run_settings.get("target_colour_count"),
                    max_exact_colours=int(
                        run_settings.get("max_exact_colours", settings.analysis_max_exact_colours)
                    ),
                    min_target_colours=int(
                        run_settings.get("min_target_colours", settings.analysis_min_target_colours)
                    ),
                    max_target_colours=int(
                        run_settings.get("max_target_colours", settings.analysis_max_target_colours)
                    ),
                    ignore_transparent=bool(
                        run_settings.get(
                            "ignore_transparent", settings.analysis_default_ignore_transparent
                        )
                    ),
                    alpha_threshold=int(
                        run_settings.get("alpha_threshold", settings.analysis_alpha_threshold)
                    ),
                    locked_hex_colours=locked_hexes or None,
                    max_image_pixels=settings.max_image_pixels,
                    strategy=strategy_val,
                    auto_colour_count=auto_colour_count,
                    ignore_border_background=ignore_border_background,
                    perceptual_grouping=perceptual_grouping,
                    exact_grouping_max_plates=exact_grouping_max_plates,
                )

            run.progress_percent = 80
            run.progress_stage = "saving_palette"
            db.commit()

            analysis_mode_enum = (
                AnalysisMode.QUANTIZED
                if analysis_result.mode == "quantized"
                else AnalysisMode.EXACT
            )
            default_name = (
                f"Quantized Palette ({analysis_result.target_colour_count} colours)"
                if analysis_mode_enum == AnalysisMode.QUANTIZED
                else "Exact Artwork Palette"
            )
            palette_name = (str(run_settings.get("palette_name") or "").strip() or default_name)[
                :128
            ]
            stored_settings = {k: v for k, v in run_settings.items() if k != "locked_names"}
            stored_settings["resolved_strategy"] = analysis_result.resolved_strategy
            stored_settings["ignore_border_background"] = analysis_result.ignore_border_background
            stored_settings["quality_status"] = analysis_result.quality_status
            stored_settings["mean_delta_e"] = analysis_result.mean_delta_e
            stored_settings["p95_delta_e"] = analysis_result.p95_delta_e
            stored_settings["max_delta_e"] = analysis_result.max_delta_e
            stored_settings["coverage_within_tolerance_percent"] = (
                analysis_result.coverage_within_tolerance_percent
            )
            stored_settings["recommended_target_colours"] = (
                analysis_result.recommended_target_colours
            )
            stored_settings["quality_warnings"] = list(analysis_result.quality_warnings)

            # Reuse an existing unconfirmed palette when identical inputs/parameters are re-run
            # so repeated analysis refreshes swatches without polluting history with duplicates.
            candidate_palettes = list(
                db.scalars(
                    select(Palette)
                    .options(selectinload(Palette.entries))
                    .where(
                        Palette.organization_id == run.organization_id,
                        Palette.job_id == run.job_id,
                        Palette.source_asset_id == source_asset.id,
                        Palette.source_checksum_sha256 == source_asset.checksum_sha256,
                        Palette.analysis_mode == analysis_mode_enum,
                        Palette.target_colour_count == analysis_result.target_colour_count,
                        Palette.ignore_transparent == analysis_result.ignore_transparent,
                        Palette.name == palette_name,
                        Palette.is_confirmed.is_(False),
                    )
                    .order_by(Palette.updated_at.desc(), Palette.created_at.desc())
                ).all()
            )
            matching_palette = next(
                (
                    cand
                    for cand in candidate_palettes
                    if (cand.settings_json or {}).get("locked_hex_colours", [])
                    == stored_settings.get("locked_hex_colours", [])
                    and int((cand.settings_json or {}).get("alpha_threshold", 128))
                    == int(stored_settings.get("alpha_threshold", 128))
                    and str((cand.settings_json or {}).get("strategy", "auto"))
                    == str(stored_settings.get("strategy", "auto"))
                    and bool((cand.settings_json or {}).get("ignore_border_background", False))
                    == bool(stored_settings.get("ignore_border_background", False))
                ),
                None,
            )

            if matching_palette is not None:
                palette = matching_palette
                palette.revision_id = run.revision_id
                palette.processing_run_id = run.id
                palette.algorithm_name = analysis_result.algorithm_name
                palette.algorithm_version = analysis_result.algorithm_version
                palette.settings_json = stored_settings
                palette.total_pixels = analysis_result.metadata.total_pixels
                palette.analyzed_pixels = analysis_result.metadata.analyzed_pixels
                palette.transparent_pixels = analysis_result.metadata.transparent_pixels
                palette.unique_colour_count = analysis_result.metadata.unique_colour_count
                palette.updated_at = utcnow()
                for old_entry in list(palette.entries):
                    palette.entries.remove(old_entry)
                    db.delete(old_entry)
                db.flush()
            else:
                palette = Palette(
                    organization_id=run.organization_id,
                    job_id=run.job_id,
                    revision_id=run.revision_id,
                    processing_run_id=run.id,
                    source_asset_id=source_asset.id,
                    name=palette_name,
                    analysis_mode=analysis_mode_enum,
                    algorithm_name=analysis_result.algorithm_name,
                    algorithm_version=analysis_result.algorithm_version,
                    settings_json=stored_settings,
                    source_checksum_sha256=source_asset.checksum_sha256,
                    target_colour_count=analysis_result.target_colour_count,
                    ignore_transparent=analysis_result.ignore_transparent,
                    total_pixels=analysis_result.metadata.total_pixels,
                    analyzed_pixels=analysis_result.metadata.analyzed_pixels,
                    transparent_pixels=analysis_result.metadata.transparent_pixels,
                    unique_colour_count=analysis_result.metadata.unique_colour_count,
                    is_confirmed=False,
                )
                db.add(palette)
                db.flush()

            for swatch in analysis_result.entries:
                preserved_name = locked_names.get(swatch.hex_value.upper())
                db.add(
                    PaletteEntry(
                        organization_id=run.organization_id,
                        palette_id=palette.id,
                        entry_key=swatch.entry_key,
                        display_name=(preserved_name or swatch.display_name)[:128],
                        hex_value=swatch.hex_value,
                        rgb_r=swatch.rgb_r,
                        rgb_g=swatch.rgb_g,
                        rgb_b=swatch.rgb_b,
                        pixel_count=swatch.pixel_count,
                        coverage_percent=swatch.coverage_percent,
                        origin_mode=analysis_mode_enum,
                        is_selected=True,
                        is_locked=swatch.is_locked,
                        sort_order=swatch.sort_order,
                    )
                )

            run.status = ProcessingStatus.SUCCEEDED
            run.progress_percent = 100
            run.progress_stage = "completed"
            run.completed_at = utcnow()
            db.flush()

            record_audit_event(
                db,
                organization_id=run.organization_id,
                actor_user_id=run.created_by_id,
                actor_type=AuditActorType.WORKER,
                action=AuditAction.ANALYSIS_SUCCEEDED,
                entity_type="processing_run",
                entity_id=run.id,
                metadata={
                    "job_id": str(run.job_id),
                    "palette_id": str(palette.id),
                    "analysis_mode": analysis_mode_enum.value,
                    "swatch_count": len(analysis_result.entries),
                    "unique_colour_count": analysis_result.metadata.unique_colour_count,
                    "algorithm_version": analysis_result.algorithm_version,
                },
            )
            db.commit()
        except PaletteEngineError as exc:
            db.rollback()
            _mark_run_failed(
                db,
                run_id=run_id,
                error_code=exc.code,
                error_message=exc.message,
            )
        except Exception as exc:
            logger.exception("Unexpected failure while executing colour analysis run %s", run_id)
            report_worker_exception(
                exc=exc,
                stage="colour_analysis",
                run_id=run_id,
                settings=settings,
                job_id=run_job_id,
                error_code="ANALYSIS_EXECUTION_FAILED",
                duration_ms=int((time.monotonic() - started_mono) * 1000),
            )
            db.rollback()
            _mark_run_failed(
                db,
                run_id=run_id,
                error_code="ANALYSIS_EXECUTION_FAILED",
                error_message="Colour analysis encountered an unexpected error. Please retry.",
            )
    trim_process_memory()


def _mark_run_failed(
    db: Session,
    *,
    run_id: uuid.UUID,
    error_code: str,
    error_message: str,
) -> None:
    run = db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
    if run is None:
        return
    run.status = ProcessingStatus.FAILED
    run.progress_stage = "failed"
    run.completed_at = utcnow()
    run.error_code = error_code[:64]
    run.error_message = error_message[:1000]
    record_audit_event(
        db,
        organization_id=run.organization_id,
        actor_user_id=run.created_by_id,
        actor_type=AuditActorType.WORKER,
        outcome=AuditOutcome.FAILURE,
        action=AuditAction.ANALYSIS_FAILED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={
            "job_id": str(run.job_id),
            "error_code": run.error_code,
            "error_message": run.error_message,
        },
    )
    db.commit()


def start_job_analysis(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    job_id: uuid.UUID,
    payload: AnalysisStartRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ProcessingRunRead:
    """Validate parameters, create a queued ProcessingRun, and schedule analysis work."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)

    if payload.idempotency_key is not None:
        existing = db.scalar(
            select(ProcessingRun).where(
                ProcessingRun.organization_id == tenant.organization.id,
                ProcessingRun.task_type == ProcessingTaskType.ANALYZE_PALETTE,
                ProcessingRun.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            return ProcessingRunRead.model_validate(existing)

    if payload.source_asset_id is not None:
        source_asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.organization_id == tenant.organization.id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.id == payload.source_asset_id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                ArtworkAsset.is_active.is_(True),
            )
        )
        if source_asset is None:
            raise BadRequestError(
                code="INVALID_SOURCE_ARTWORK",
                message="Referenced source artwork is missing or no longer active on this job.",
            )
    else:
        source_asset = _resolve_active_source_asset(
            db, organization_id=tenant.organization.id, job=job
        )
        if source_asset is None:
            raise BadRequestError(
                code="NO_SOURCE_ARTWORK",
                message="Upload source artwork to this job before running colour analysis.",
            )

    if (
        source_asset.width is not None
        and source_asset.height is not None
        and (
            source_asset.width <= 0
            or source_asset.height <= 0
            or (source_asset.width * source_asset.height) > settings.max_image_pixels
            or source_asset.width > settings.max_image_dimension_px
            or source_asset.height > settings.max_image_dimension_px
        )
    ):
        raise BadRequestError(
            code="ARTWORK_OUT_OF_BOUNDS",
            message="Source artwork exceeds configured pixel or dimension safety limits.",
        )

    if payload.revision_id is not None:
        revision = db.scalar(
            select(Revision).where(
                Revision.organization_id == tenant.organization.id,
                Revision.job_id == job.id,
                Revision.id == payload.revision_id,
            )
        )
        if revision is None:
            raise BadRequestError(
                code="INVALID_REVISION",
                message="Referenced revision does not belong to this job.",
            )

    ignore_transparent = (
        payload.ignore_transparent
        if payload.ignore_transparent is not None
        else settings.analysis_default_ignore_transparent
    )

    locked_hex_colours: list[str] = []
    locked_names: dict[str, str] = {}
    target_colour_count: int | None = None

    if payload.mode == AnalysisMode.QUANTIZED:
        if payload.auto_colour_count and payload.target_colour_count is None:
            target_colour_count = None
        else:
            target_colour_count = (
                payload.target_colour_count
                if payload.target_colour_count is not None
                else settings.analysis_default_target_colours
            )
            if (
                target_colour_count < settings.analysis_min_target_colours
                or target_colour_count > settings.analysis_max_target_colours
            ):
                raise BadRequestError(
                    code="INVALID_TARGET_COLOUR_COUNT",
                    message=(
                        f"Target palette size must be between "
                        f"{settings.analysis_min_target_colours} "
                        f"and {settings.analysis_max_target_colours} colours."
                    ),
                )
        if payload.respect_locked_colours:
            latest_palette = db.scalar(
                select(Palette)
                .options(selectinload(Palette.entries))
                .where(
                    Palette.organization_id == tenant.organization.id,
                    Palette.job_id == job.id,
                    Palette.source_asset_id == source_asset.id,
                    Palette.source_checksum_sha256 == source_asset.checksum_sha256,
                )
                .order_by(Palette.created_at.desc())
            )
            if latest_palette is not None:
                seen_hexes: set[str] = set()
                for entry in sorted(
                    latest_palette.entries, key=lambda item: (item.sort_order, item.entry_key)
                ):
                    if entry.is_locked:
                        upper_hex = entry.hex_value.upper()
                        if upper_hex not in seen_hexes:
                            seen_hexes.add(upper_hex)
                            locked_hex_colours.append(upper_hex)
                            locked_names[upper_hex] = entry.display_name

        max_allowed_for_locked = (
            target_colour_count
            if target_colour_count is not None
            else settings.analysis_max_target_colours
        )
        if len(locked_hex_colours) > max_allowed_for_locked:
            raise BadRequestError(
                code="TARGET_BELOW_LOCKED_COUNT",
                message=(
                    f"Target palette size ({max_allowed_for_locked}) cannot be smaller than the "
                    f"{len(locked_hex_colours)} locked swatch(es)."
                ),
            )
        algorithm_name = QUANTIZED_ALGORITHM_NAME
        algorithm_version = QUANTIZED_ALGORITHM_VERSION
    else:
        algorithm_name = EXACT_ALGORITHM_NAME
        algorithm_version = EXACT_ALGORITHM_VERSION

    run_settings: dict[str, Any] = {
        "mode": payload.mode.value,
        "strategy": payload.strategy,
        "auto_colour_count": payload.auto_colour_count,
        "perceptual_grouping": payload.perceptual_grouping,
        "exact_grouping_max_plates": payload.exact_grouping_max_plates,
        "target_colour_count": target_colour_count,
        "source_asset_id": str(source_asset.id),
        "max_exact_colours": settings.analysis_max_exact_colours,
        "min_target_colours": settings.analysis_min_target_colours,
        "max_target_colours": settings.analysis_max_target_colours,
        "ignore_transparent": ignore_transparent,
        "ignore_border_background": payload.ignore_border_background,
        "alpha_threshold": settings.analysis_alpha_threshold,
        "respect_locked_colours": payload.respect_locked_colours,
        "locked_hex_colours": locked_hex_colours,
        "locked_names": locked_names,
        "palette_name": payload.palette_name,
    }

    run = ProcessingRun(
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=payload.revision_id,
        source_asset_id=source_asset.id,
        task_type=ProcessingTaskType.ANALYZE_PALETTE,
        status=ProcessingStatus.QUEUED,
        algorithm_name=algorithm_name,
        algorithm_version=algorithm_version,
        settings_json=run_settings,
        progress_percent=0,
        progress_stage="queued",
        retry_count=0,
        idempotency_key=payload.idempotency_key,
        created_by_id=tenant.auth.user.id,
    )
    db.add(run)
    db.flush()

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.ANALYSIS_STARTED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={
            "job_id": str(job.id),
            "job_name": job.name,
            "analysis_mode": payload.mode.value,
            "target_colour_count": target_colour_count,
            "ignore_transparent": ignore_transparent,
            "source_asset_id": str(source_asset.id),
        },
    )
    response = ProcessingRunRead.model_validate(run)
    db.commit()

    dispatcher.dispatch_analysis_run(
        background_tasks,
        execute_analysis_run,
        run_id=run.id,
        db_bind=db.get_bind(),
        settings=settings,
        storage=storage,
    )
    return response


def get_processing_run(
    db: Session,
    *,
    tenant: TenantContext,
    run_id: uuid.UUID,
    settings: Settings | None = None,
) -> ProcessingRunRead:
    """Return status and progress metadata for an organization-scoped processing run."""
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=settings.stale_task_timeout_seconds if settings is not None else 1800,
    )
    run = _get_scoped_run(db, organization_id=tenant.organization.id, run_id=run_id)
    return ProcessingRunRead.model_validate(run)


def retry_analysis_run(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks | None = None,
) -> ProcessingRunRead:
    """Reset a failed colour analysis run back to queued and schedule execution."""
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=settings.stale_task_timeout_seconds,
        task_type=ProcessingTaskType.ANALYZE_PALETTE,
    )
    run = _get_scoped_run(db, organization_id=tenant.organization.id, run_id=run_id)
    if run.task_type != ProcessingTaskType.ANALYZE_PALETTE:
        raise BadRequestError(
            code="UNSUPPORTED_RETRY_TASK",
            message="Only colour analysis runs can be retried through this endpoint.",
        )
    if run.status not in (ProcessingStatus.FAILED, ProcessingStatus.CANCELLED):
        raise ConflictError(
            code="RUN_NOT_RETRYABLE",
            message=f"Processing run is '{run.status.value}'; only failed runs can be retried.",
        )

    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=run.job_id)
    source_asset = _resolve_active_source_asset(db, organization_id=tenant.organization.id, job=job)
    if source_asset is None:
        raise BadRequestError(
            code="NO_SOURCE_ARTWORK",
            message="Active source artwork is required to retry colour analysis.",
        )

    run.source_asset_id = source_asset.id
    run.retry_count += 1
    run.status = ProcessingStatus.QUEUED
    run.progress_percent = 0
    run.progress_stage = "queued"
    run.error_code = None
    run.error_message = None
    run.started_at = None
    run.completed_at = None

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.ANALYSIS_STARTED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={
            "job_id": str(job.id),
            "retry_count": run.retry_count,
            "analysis_mode": run.settings_json.get("mode", AnalysisMode.EXACT.value),
        },
    )
    response = ProcessingRunRead.model_validate(run)
    db.commit()

    dispatcher.dispatch_analysis_run(
        background_tasks,
        execute_analysis_run,
        run_id=run.id,
        db_bind=db.get_bind(),
        settings=settings,
        storage=storage,
    )
    return response


def get_palette_detail(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
) -> PaletteRead:
    """Fetch a single organization-scoped palette with sorted entries."""
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    return _serialize_palette(palette)


def update_palette(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
    payload: PaletteUpdateRequest,
) -> PaletteRead:
    """Rename a palette or confirm/unconfirm it for separation preparation."""
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    changed: list[str] = []

    if "name" in payload.model_fields_set and payload.name is not None:
        if payload.name != palette.name:
            palette.name = payload.name
            changed.append("name")

    if "is_confirmed" in payload.model_fields_set and payload.is_confirmed is not None:
        if payload.is_confirmed and not any(entry.is_selected for entry in palette.entries):
            raise BadRequestError(
                code="NO_SELECTED_COLOURS",
                message="Select at least one swatch colour before confirming the palette.",
            )
        if payload.is_confirmed != palette.is_confirmed:
            palette.is_confirmed = payload.is_confirmed
            palette.confirmed_at = utcnow() if payload.is_confirmed else None
            palette.confirmed_by_id = tenant.auth.user.id if payload.is_confirmed else None
            changed.append("is_confirmed")

    if changed:
        audit_metadata: dict[str, Any] = {
            "job_id": str(palette.job_id),
            "palette_name": palette.name,
            "changed_fields": changed,
            "is_confirmed": palette.is_confirmed,
        }
        if "is_confirmed" in changed and palette.is_confirmed:
            job = db.scalar(
                select(Job).where(
                    Job.id == palette.job_id,
                    Job.organization_id == tenant.organization.id,
                )
            )
            if job is not None:
                selected_count = sum(1 for entry in palette.entries if entry.is_selected)
                rev = allocate_next_revision(
                    db,
                    job=job,
                    actor_user_id=tenant.auth.user.id,
                    change_type="palette_confirmed",
                    change_summary=(
                        f"Confirmed palette '{palette.name}' ({selected_count} colours)"
                    ),
                    source_asset_id=palette.source_asset_id,
                    source_checksum_sha256=palette.source_checksum_sha256,
                    algorithm_name=palette.algorithm_name,
                    algorithm_version=palette.algorithm_version,
                    settings_json={"palette_id": str(palette.id)},
                )
                palette.revision_id = rev.id
                audit_metadata["revision_id"] = str(rev.id)
                audit_metadata["revision_number"] = rev.revision_number

        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.PALETTE_UPDATED,
            entity_type="palette",
            entity_id=palette.id,
            metadata=audit_metadata,
        )
        db.commit()
        db.refresh(palette)
        palette = _get_scoped_palette(
            db, organization_id=tenant.organization.id, palette_id=palette.id
        )

    return _serialize_palette(palette)


def update_palette_entry(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: PaletteEntryUpdateRequest,
) -> PaletteRead:
    """Update swatch name, RGB/HEX value, selection flag, or lock flag."""
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    entry = next((item for item in palette.entries if item.id == entry_id), None)
    if entry is None:
        raise NotFoundError(
            code="PALETTE_ENTRY_NOT_FOUND",
            message="Palette swatch not found in this palette.",
        )

    wants_colour_change = payload.hex_value is not None or payload.rgb_r is not None
    will_be_locked = payload.is_locked if payload.is_locked is not None else entry.is_locked
    if wants_colour_change and entry.is_locked and will_be_locked:
        raise ConflictError(
            code="ENTRY_LOCKED",
            message="Unlock this swatch before changing its HEX/RGB colour value.",
        )

    changed: list[str] = []
    if "display_name" in payload.model_fields_set and payload.display_name is not None:
        if payload.display_name != entry.display_name:
            entry.display_name = payload.display_name
            changed.append("display_name")

    if wants_colour_change:
        if payload.hex_value is not None and payload.rgb_r is None:
            try:
                r, g, b = parse_hex_color(payload.hex_value)
            except PaletteEngineError as exc:
                raise BadRequestError(code=exc.code, message=exc.message) from exc
            normalized_hex = payload.hex_value.upper()
        else:
            assert (
                payload.rgb_r is not None
                and payload.rgb_g is not None
                and payload.rgb_b is not None
            )
            r, g, b = payload.rgb_r, payload.rgb_g, payload.rgb_b
            normalized_hex = rgb_to_hex(r, g, b)

        if (entry.rgb_r, entry.rgb_g, entry.rgb_b) != (r, g, b):
            entry.rgb_r = r
            entry.rgb_g = g
            entry.rgb_b = b
            entry.hex_value = normalized_hex
            changed.append("colour_value")

    if "is_selected" in payload.model_fields_set and payload.is_selected is not None:
        if payload.is_selected != entry.is_selected:
            entry.is_selected = payload.is_selected
            changed.append("is_selected")

    if "is_locked" in payload.model_fields_set and payload.is_locked is not None:
        if payload.is_locked != entry.is_locked:
            entry.is_locked = payload.is_locked
            changed.append("is_locked")

    if changed:
        if any(field in changed for field in ("colour_value", "is_selected")):
            _reset_confirmation(palette)
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.PALETTE_UPDATED,
            entity_type="palette",
            entity_id=palette.id,
            metadata={
                "job_id": str(palette.job_id),
                "entry_id": str(entry.id),
                "changed_fields": changed,
            },
        )
        db.commit()
        palette = _get_scoped_palette(
            db, organization_id=tenant.organization.id, palette_id=palette.id
        )

    return _serialize_palette(palette)


def merge_palette_entries(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
    payload: PaletteEntriesMergeRequest,
) -> PaletteRead:
    """Combine two or more swatches into one swatch and recalculate coverage percentages."""
    if not payload.confirm:
        raise BadRequestError(
            code="CONFIRMATION_REQUIRED",
            message="Confirm merging these palette colours before updating the palette.",
        )

    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    entry_map = {item.id: item for item in palette.entries}
    deduped_ids = list(dict.fromkeys(payload.entry_ids))

    missing = [str(eid) for eid in deduped_ids if eid not in entry_map]
    if missing:
        raise NotFoundError(
            code="PALETTE_ENTRY_NOT_FOUND",
            message="One or more selected swatches were not found in this palette.",
        )

    merging_entries = sorted(
        [entry_map[eid] for eid in deduped_ids],
        key=lambda item: (item.sort_order, item.entry_key),
    )
    target = (
        entry_map[payload.target_entry_id]
        if payload.target_entry_id is not None
        else merging_entries[0]
    )
    absorbed = [item for item in merging_entries if item.id != target.id]

    locked_absorbed = [item for item in absorbed if item.is_locked]
    if locked_absorbed:
        raise ConflictError(
            code="ENTRY_LOCKED",
            message=(
                f"Unlock '{locked_absorbed[0].display_name}' before merging it into another swatch."
            ),
        )

    combined_pixels = sum(item.pixel_count for item in merging_entries)
    target.pixel_count = combined_pixels
    if payload.display_name is not None:
        target.display_name = payload.display_name

    for extra in absorbed:
        palette.entries.remove(extra)
        db.delete(extra)

    db.flush()
    remaining = list(palette.entries)
    _recompute_palette_coverage(palette, remaining)
    _reindex_entries(remaining)
    _reset_confirmation(palette)

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PALETTE_MERGED,
        entity_type="palette",
        entity_id=palette.id,
        metadata={
            "job_id": str(palette.job_id),
            "target_entry_id": str(target.id),
            "merged_count": len(merging_entries),
            "combined_pixels": combined_pixels,
        },
    )
    db.commit()
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette.id)
    return _serialize_palette(palette)


def remove_palette_entry(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
    entry_id: uuid.UUID,
    confirm: bool,
) -> PaletteRead:
    """Remove an unlocked swatch from a palette with explicit confirmation."""
    if not confirm:
        raise BadRequestError(
            code="CONFIRMATION_REQUIRED",
            message="Confirm removing this swatch colour before modifying the palette.",
        )

    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    entry = next((item for item in palette.entries if item.id == entry_id), None)
    if entry is None:
        raise NotFoundError(
            code="PALETTE_ENTRY_NOT_FOUND",
            message="Palette swatch not found in this palette.",
        )
    if entry.is_locked:
        raise ConflictError(
            code="ENTRY_LOCKED",
            message="Unlock this swatch before removing it from the palette.",
        )
    if len(palette.entries) <= 1:
        raise BadRequestError(
            code="LAST_ENTRY_CANNOT_REMOVE",
            message="A palette must keep at least one swatch colour.",
        )

    removed_name = entry.display_name
    removed_hex = entry.hex_value
    palette.entries.remove(entry)
    db.delete(entry)
    db.flush()

    remaining = list(palette.entries)
    _reindex_entries(remaining)
    _reset_confirmation(palette)

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PALETTE_UPDATED,
        entity_type="palette",
        entity_id=palette.id,
        metadata={
            "job_id": str(palette.job_id),
            "removed_entry_name": removed_name,
            "removed_hex": removed_hex,
        },
    )
    db.commit()
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette.id)
    return _serialize_palette(palette)


def reorder_palette_entries(
    db: Session,
    *,
    tenant: TenantContext,
    palette_id: uuid.UUID,
    payload: PaletteReorderRequest,
) -> PaletteRead:
    """Persist an explicit custom ordering across all palette swatches."""
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    entry_map = {item.id: item for item in palette.entries}

    if len(payload.entry_ids) != len(entry_map) or set(payload.entry_ids) != set(entry_map.keys()):
        raise BadRequestError(
            code="INVALID_REORDER_SET",
            message="Reorder request must include every swatch ID in the palette exactly once.",
        )

    for index, eid in enumerate(payload.entry_ids):
        entry_map[eid].sort_order = index

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PALETTE_UPDATED,
        entity_type="palette",
        entity_id=palette.id,
        metadata={
            "job_id": str(palette.job_id),
            "reordered_count": len(payload.entry_ids),
        },
    )
    db.commit()
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette.id)
    return _serialize_palette(palette)


def add_palette_entry(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    payload: PaletteEntryAddRequest,
) -> PaletteRead:
    """
    Pin an exact sampled or hotspot colour directly into an existing palette as a locked plate,
    recounting full-resolution pixel coverage across the preserved source asset.
    """
    job, palette, source_asset = _resolve_palette_and_source(
        db, tenant=tenant, job_id=job_id, palette_id=palette_id
    )
    r_val, g_val, b_val = parse_hex_color(payload.hex_value)
    if payload.rgb_r is not None and payload.rgb_g is not None and payload.rgb_b is not None:
        r_val, g_val, b_val = int(payload.rgb_r), int(payload.rgb_g), int(payload.rgb_b)
    canon_hex = rgb_to_hex(r_val, g_val, b_val)

    existing_match = next(
        (entry for entry in palette.entries if entry.hex_value.upper() == canon_hex),
        None,
    )
    if existing_match is not None:
        existing_match.is_selected = True
        existing_match.is_locked = payload.is_locked
        if payload.display_name:
            existing_match.display_name = payload.display_name.strip()[:128]
        target_entry_id = existing_match.id
    else:
        if len(palette.entries) >= settings.analysis_max_target_colours:
            raise BadRequestError(
                code="PALETTE_LIMIT_REACHED",
                message=(
                    f"Palette already has the maximum of "
                    f"{settings.analysis_max_target_colours} swatch plates."
                ),
            )
        existing_keys = {entry.entry_key for entry in palette.entries}
        next_num = len(palette.entries) + 1
        while f"c-{next_num:03d}" in existing_keys:
            next_num += 1
        ident = identify_colour((r_val, g_val, b_val))
        display_name = (
            payload.display_name.strip() if payload.display_name else ident.suggested_name
        )[:128]
        next_sort = max((entry.sort_order for entry in palette.entries), default=-1) + 1
        new_entry = PaletteEntry(
            organization_id=tenant.organization.id,
            palette_id=palette.id,
            entry_key=f"c-{next_num:03d}",
            display_name=display_name,
            hex_value=canon_hex,
            rgb_r=r_val,
            rgb_g=g_val,
            rgb_b=b_val,
            pixel_count=0,
            coverage_percent=0.0,
            origin_mode=palette.analysis_mode,
            is_selected=True,
            is_locked=payload.is_locked,
            sort_order=next_sort,
        )
        db.add(new_entry)
        palette.entries.append(new_entry)
        db.flush()
        target_entry_id = new_entry.id

    alpha_threshold = int(
        (palette.settings_json or {}).get("alpha_threshold", settings.analysis_alpha_threshold)
    )
    ignore_border_bg = bool((palette.settings_json or {}).get("ignore_border_background", False))
    swatches = _palette_entries_to_swatch_refs(palette)
    try:
        with storage.open_local_copy(source_asset.storage_key) as local_path:
            recounted, vis_count = recount_palette_swatches_from_file(
                local_path,
                swatches=swatches,
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                max_image_pixels=settings.max_image_pixels,
            )
            inv = inspect_palette_plates_from_file(
                local_path,
                swatches=swatches,
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                max_dim=480,
                max_image_pixels=settings.max_image_pixels,
                expected_plate_count=len(swatches),
            )
    except PaletteEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    counts_by_id = {sw_id: (px, cov) for sw_id, px, cov in recounted}
    for entry in palette.entries:
        px, cov = counts_by_id.get(str(entry.id), (entry.pixel_count, entry.coverage_percent))
        entry.pixel_count = px
        entry.coverage_percent = cov

    palette.analyzed_pixels = vis_count
    if palette.analysis_mode == AnalysisMode.QUANTIZED:
        palette.target_colour_count = len(palette.entries)
    if inv.validation is not None:
        updated_settings = dict(palette.settings_json or {})
        updated_settings["quality_status"] = inv.validation.quality_status
        updated_settings["mean_delta_e"] = inv.validation.mean_delta_e
        updated_settings["p95_delta_e"] = inv.validation.p95_delta_e
        updated_settings["max_delta_e"] = inv.validation.max_delta_e
        updated_settings["coverage_within_tolerance_percent"] = (
            inv.validation.coverage_within_tolerance_percent
        )
        updated_settings["recommended_target_colours"] = inv.validation.recommended_target_colours
        updated_settings["quality_warnings"] = [
            issue.message
            for issue in inv.validation.issues
            if issue.severity in ("warning", "error")
        ]
        palette.settings_json = updated_settings
    _reset_confirmation(palette)
    palette.updated_at = utcnow()

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PALETTE_UPDATED,
        entity_type="palette",
        entity_id=palette.id,
        metadata={
            "job_id": str(job.id),
            "added_or_pinned_entry_id": str(target_entry_id),
            "hex_value": canon_hex,
            "is_locked": payload.is_locked,
        },
    )
    db.commit()
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette.id)
    return _serialize_palette(palette)


def _palette_entries_to_swatch_refs(palette: Palette) -> list[SwatchMatchRef]:
    ordered = sorted(palette.entries, key=lambda item: (item.sort_order, item.entry_key))
    return [
        SwatchMatchRef(
            id=str(item.id),
            entry_key=item.entry_key,
            display_name=item.display_name,
            hex_value=item.hex_value,
            rgb_r=item.rgb_r,
            rgb_g=item.rgb_g,
            rgb_b=item.rgb_b,
            is_selected=item.is_selected,
        )
        for item in ordered
    ]


def _resolve_palette_and_source(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
) -> tuple[Job, Palette, ArtworkAsset]:
    """Verify scoped job + palette ownership and resolve its preserved source artwork."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    palette = _get_scoped_palette(db, organization_id=tenant.organization.id, palette_id=palette_id)
    if palette.job_id != job.id:
        raise NotFoundError(code="PALETTE_NOT_FOUND", message="Palette not found on this job.")

    source_asset: ArtworkAsset | None = None
    if palette.source_asset_id is not None:
        source_asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.organization_id == tenant.organization.id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.id == palette.source_asset_id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
            )
        )
    if source_asset is None:
        source_asset = _resolve_active_source_asset(
            db, organization_id=tenant.organization.id, job=job
        )
    if source_asset is None:
        raise NotFoundError(
            code="NO_SOURCE_ARTWORK",
            message="Source artwork asset could not be located for palette separation.",
        )
    return job, palette, source_asset


def sample_job_artwork_pixel(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    x_norm: float,
    y_norm: float,
    palette_id: uuid.UUID | None = None,
) -> PixelSampleRead:
    """Sample exact full-resolution pixel colour, 5x5 loupe, CMYK, ink ref & closest swatch."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.organization_id == tenant.organization.id,
            ArtworkAsset.job_id == job.id,
            ArtworkAsset.id == asset_id,
            ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
        )
    )
    if asset is None:
        raise NotFoundError(
            code="ASSET_NOT_FOUND",
            message="Source artwork asset not found on this job.",
        )

    swatches: list[SwatchMatchRef] | None = None
    if palette_id is not None:
        palette = _get_scoped_palette(
            db, organization_id=tenant.organization.id, palette_id=palette_id
        )
        if palette.job_id != job.id:
            raise NotFoundError(
                code="PALETTE_NOT_FOUND",
                message="Palette not found on this job.",
            )
        swatches = _palette_entries_to_swatch_refs(palette)

    try:
        with storage.open_local_copy(asset.storage_key) as local_path:
            sample = sample_pixel_from_file(
                local_path,
                x_norm=x_norm,
                y_norm=y_norm,
                swatches=swatches,
                max_image_pixels=settings.max_image_pixels,
            )
    except PaletteEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    return PixelSampleRead(
        pixel_x=sample.pixel_x,
        pixel_y=sample.pixel_y,
        image_width=sample.image_width,
        image_height=sample.image_height,
        hex_value=sample.hex_value,
        rgb_r=sample.rgb_r,
        rgb_g=sample.rgb_g,
        rgb_b=sample.rgb_b,
        cmyk=list(sample.cmyk),
        alpha=sample.alpha,
        suggested_name=sample.suggested_name,
        hue_family=sample.hue_family,
        lab_l=sample.lab_l,
        lab_a=sample.lab_a,
        lab_b=sample.lab_b,
        lch_c=sample.lch_c,
        lch_h=sample.lch_h,
        reference_code=sample.reference_code,
        reference_name=sample.reference_name,
        reference_delta_e=sample.reference_delta_e,
        loupe_grid=sample.loupe_grid,
        nearest_swatch_id=sample.nearest_swatch_id,
        nearest_swatch_key=sample.nearest_swatch_key,
        nearest_swatch_name=sample.nearest_swatch_name,
        nearest_swatch_hex=sample.nearest_swatch_hex,
        nearest_delta_e=sample.nearest_delta_e,
    )


def get_palette_plate_inventory(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    cleanup_px: int = 0,
    choke_px: int = 1,
) -> PalettePlateInventoryRead:
    """Compute aligned multi-plate separation statistics and optional underbase coverage."""
    _, palette, source_asset = _resolve_palette_and_source(
        db, tenant=tenant, job_id=job_id, palette_id=palette_id
    )
    alpha_threshold = int(
        (palette.settings_json or {}).get("alpha_threshold", settings.analysis_alpha_threshold)
    )
    ignore_border_bg = bool((palette.settings_json or {}).get("ignore_border_background", False))
    rec_raw = (palette.settings_json or {}).get("recommended_target_colours")
    rec_target = int(rec_raw) if rec_raw is not None else None
    expected_plate_count = (
        palette.target_colour_count if palette.analysis_mode == AnalysisMode.QUANTIZED else None
    )
    swatches = _palette_entries_to_swatch_refs(palette)
    try:
        with storage.open_local_copy(source_asset.storage_key) as local_path:
            inv = inspect_palette_plates_from_file(
                local_path,
                swatches=swatches,
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                cleanup_min_pixels=cleanup_px,
                choke_px=choke_px,
                max_dim=1280,
                max_image_pixels=settings.max_image_pixels,
                expected_plate_count=expected_plate_count,
                recommended_target_colours=rec_target,
            )
    except PaletteEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    validation_read: CompositeValidationRead | None = None
    if inv.validation is not None:
        v = inv.validation
        validation_read = CompositeValidationRead(
            is_valid=v.is_valid,
            quality_status=v.quality_status,
            active_plate_count=v.active_plate_count,
            expected_plate_count=v.expected_plate_count,
            opaque_source_pixels=v.opaque_source_pixels,
            covered_opaque_pixels=v.covered_opaque_pixels,
            missing_opaque_pixels=v.missing_opaque_pixels,
            unexpected_transparent_holes=v.unexpected_transparent_holes,
            unexpected_composite_colors=v.unexpected_composite_colors,
            invalid_alpha_pixels=v.invalid_alpha_pixels,
            plate_composite_desync_pixels=v.plate_composite_desync_pixels,
            total_speckle_count=v.total_speckle_count,
            excessive_speckles=v.excessive_speckles,
            fractured_plate_count=v.fractured_plate_count,
            mean_delta_e=v.mean_delta_e,
            p95_delta_e=v.p95_delta_e,
            max_delta_e=v.max_delta_e,
            coverage_within_tolerance_percent=v.coverage_within_tolerance_percent,
            recommended_target_colours=v.recommended_target_colours,
            issues=[
                QualityIssueRead(
                    code=issue.code,
                    severity=issue.severity,
                    message=issue.message,
                    recommendation=issue.recommendation,
                )
                for issue in v.issues
            ],
        )

    return PalettePlateInventoryRead(
        image_width=inv.image_width,
        image_height=inv.image_height,
        preview_width=inv.preview_width,
        preview_height=inv.preview_height,
        analyzed_pixels=inv.analyzed_pixels,
        underbase_pixel_count=inv.underbase_pixel_count,
        underbase_coverage_percent=inv.underbase_coverage_percent,
        plates=[
            PlateMetricRead(
                plate_index=item.plate_index,
                swatch_id=item.swatch_id,
                entry_key=item.entry_key,
                display_name=item.display_name,
                hex_value=item.hex_value,
                rgb_r=item.rgb_r,
                rgb_g=item.rgb_g,
                rgb_b=item.rgb_b,
                cmyk=list(item.cmyk),
                hue_family=item.hue_family,
                reference_code=item.reference_code,
                reference_name=item.reference_name,
                reference_delta_e=item.reference_delta_e,
                is_selected=item.is_selected,
                pixel_count=item.pixel_count,
                coverage_percent=item.coverage_percent,
                island_count=item.island_count,
                speckle_count=item.speckle_count,
                bounding_box=list(item.bounding_box) if item.bounding_box else None,
            )
            for item in inv.plates
        ],
        mean_delta_e=inv.mean_delta_e,
        p95_delta_e=inv.p95_delta_e,
        coverage_within_tolerance_percent=inv.coverage_within_tolerance_percent,
        worst_hotspot_x_norm=inv.worst_hotspot_x_norm,
        worst_hotspot_y_norm=inv.worst_hotspot_y_norm,
        worst_hotspot_hex=inv.worst_hotspot_hex,
        worst_hotspot_delta_e=inv.worst_hotspot_delta_e,
        validation=validation_read,
    )


def render_palette_visual_preview(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    mode: Literal["composite", "plate"],
    view_mode: PlateViewMode = "overlay",
    entry_id: uuid.UUID | None = None,
    cleanup_px: int = 0,
    choke_px: int = 1,
    halftone: bool = False,
    halftone_lpi: int = 45,
) -> tuple[bytes, float | None]:
    """Render composite print, plate overlay, halftone film positive, cutout, or ΔE heatmap."""
    _, palette, source_asset = _resolve_palette_and_source(
        db, tenant=tenant, job_id=job_id, palette_id=palette_id
    )
    alpha_threshold = int(
        (palette.settings_json or {}).get("alpha_threshold", settings.analysis_alpha_threshold)
    )
    ignore_border_bg = bool((palette.settings_json or {}).get("ignore_border_background", False))
    swatches = _palette_entries_to_swatch_refs(palette)
    try:
        with storage.open_local_copy(source_asset.storage_key) as local_path:
            return render_palette_preview_png(
                local_path,
                swatches=swatches,
                mode=mode,
                view_mode=view_mode,
                target_swatch_id=str(entry_id) if entry_id is not None else None,
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                cleanup_min_pixels=cleanup_px,
                choke_px=choke_px,
                halftone=halftone,
                halftone_lpi=halftone_lpi,
                max_dim=1280,
                max_image_pixels=settings.max_image_pixels,
            )
    except PaletteEngineError as exc:
        if exc.code == "PALETTE_ENTRY_NOT_FOUND":
            raise NotFoundError(code=exc.code, message=exc.message) from exc
        raise BadRequestError(code=exc.code, message=exc.message) from exc


def render_palette_plate_svg(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    entry_id: uuid.UUID,
    cleanup_px: int = 0,
) -> str:
    """Vectorize one isolated colour plate cleanly into hole-aware SVG paths."""
    _, palette, source_asset = _resolve_palette_and_source(
        db, tenant=tenant, job_id=job_id, palette_id=palette_id
    )
    alpha_threshold = int(
        (palette.settings_json or {}).get("alpha_threshold", settings.analysis_alpha_threshold)
    )
    ignore_border_bg = bool((palette.settings_json or {}).get("ignore_border_background", False))
    swatches = _palette_entries_to_swatch_refs(palette)
    try:
        with storage.open_local_copy(source_asset.storage_key) as local_path:
            return render_plate_svg_from_file(
                local_path,
                swatches=swatches,
                target_swatch_id=str(entry_id),
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                cleanup_min_pixels=cleanup_px,
                max_dim=1280,
                max_image_pixels=settings.max_image_pixels,
            )
    except PaletteEngineError as exc:
        if exc.code == "PALETTE_ENTRY_NOT_FOUND":
            raise NotFoundError(code=exc.code, message=exc.message) from exc
        raise BadRequestError(code=exc.code, message=exc.message) from exc


def export_palette_separation_zip(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    cleanup_px: int = 0,
    choke_px: int = 1,
    include_underbase: bool = True,
    include_vectors: bool = True,
) -> tuple[bytes, str]:
    """Build complete multi-plate PNG + SVG + manifest separation archive for download."""
    job, palette, source_asset = _resolve_palette_and_source(
        db, tenant=tenant, job_id=job_id, palette_id=palette_id
    )
    alpha_threshold = int(
        (palette.settings_json or {}).get("alpha_threshold", settings.analysis_alpha_threshold)
    )
    ignore_border_bg = bool((palette.settings_json or {}).get("ignore_border_background", False))
    swatches = _palette_entries_to_swatch_refs(palette)
    try:
        with storage.open_local_copy(source_asset.storage_key) as local_path:
            zip_bytes = build_separation_export_zip_from_file(
                local_path,
                swatches=swatches,
                palette_name=palette.name,
                source_checksum_sha256=source_asset.checksum_sha256,
                ignore_transparent=palette.ignore_transparent,
                alpha_threshold=alpha_threshold,
                ignore_border_background=ignore_border_bg,
                cleanup_min_pixels=cleanup_px,
                choke_px=choke_px,
                include_underbase=include_underbase,
                include_vectors=include_vectors,
                max_export_dim=2400,
                max_image_pixels=settings.max_image_pixels,
            )
    except PaletteEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    safe_job = re.sub(r"[^a-zA-Z0-9_-]+", "_", job.name.strip().lower()).strip("_")[:40] or "job"
    filename = f"{safe_job}_separations.zip"

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.EXPORT_CREATED,
        entity_type="palette",
        entity_id=palette.id,
        metadata={
            "job_id": str(job.id),
            "cleanup_px": cleanup_px,
            "include_underbase": include_underbase,
            "include_vectors": include_vectors,
            "plate_count": len(swatches),
        },
    )
    db.commit()
    return zip_bytes, filename
