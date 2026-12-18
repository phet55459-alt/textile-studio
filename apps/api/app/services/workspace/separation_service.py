"""Request-independent domain services for Phase 8 colour separation and plate generation."""

import logging
import time
import uuid
from typing import Any, Literal, cast

from engines.palette.quantizer import StructuralRegionProvider
from engines.palette.validator import validation_report_to_dict
from engines.separation import (
    SEPARATION_ALGORITHM_NAME,
    SEPARATION_ALGORITHM_VERSION,
    CompositeMaskLayer,
    MatchingRule,
    SeparationCancelledError,
    SeparationEngineError,
    SeparationPaletteEntry,
    generate_separation_plates_from_file,
    reconstruct_composite_from_mask_pngs,
    render_tinted_plate_preview_from_mask_png,
)
from fastapi import BackgroundTasks
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import (
    AnalysisMode,
    AssetType,
    AuditAction,
    AuditActorType,
    AuditOutcome,
    MaskRepresentation,
    PreviewStatus,
    ProcessingStatus,
    ProcessingTaskType,
    RevisionStatus,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.monitoring import report_worker_exception, trim_process_memory
from app.db.base import utcnow
from app.models.processing import Palette, ProcessingRun, Revision
from app.models.separation import Plate, SeparationSet
from app.models.workspace import ArtworkAsset, Job
from app.schemas.processing import ProcessingRunRead, RevisionRead
from app.schemas.separation import (
    JobSeparationStateRead,
    PlateRead,
    PlateUpdateRequest,
    SeparationConfigRead,
    SeparationSetRead,
    SeparationSetSummaryRead,
    SeparationStartRequest,
)
from app.schemas.workspace import ArtworkAssetRead
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend, build_private_storage_key
from app.services.tasks.dispatcher import TaskDispatcher
from app.services.tasks.reconciliation import reconcile_stale_tasks

logger = logging.getLogger(__name__)

# Minimum engravable feature (px): connected screen regions smaller than this are merged into
# their surround unless the colour evidence says they are deliberate (accent dots, hairlines).
DEFAULT_MIN_FEATURE_PX = 4
SUPPORTED_MIN_FEATURE_PX = (0, 2, 4, 8, 16)


def get_separation_config(settings: Settings) -> SeparationConfigRead:
    """Return configured limits and documented Phase 8/9 separation & editor options."""
    return SeparationConfigRead(
        matching_rules=["exact_rgb", "nearest_cielab"],
        default_alpha_threshold=settings.analysis_alpha_threshold,
        max_image_pixels=settings.max_image_pixels,
        max_image_dimension_px=settings.max_image_dimension_px,
        # Rotary screens are engraved from 1-bit masks: binary is the production default and
        # grayscale remains available for soft-edge previews / tonal (halftone) workflows.
        supported_mask_representation=MaskRepresentation.BINARY,
        supported_mask_representations=[MaskRepresentation.BINARY, MaskRepresentation.GRAYSCALE],
        supported_min_speckle_px=list(SUPPORTED_MIN_FEATURE_PX),
        default_min_speckle_px=DEFAULT_MIN_FEATURE_PX,
        limits_provisional=True,
        max_brush_size_px=settings.edit_max_brush_size_px,
        max_morph_radius_px=settings.edit_max_morph_radius_px,
        enable_production_sensitive_ops=settings.enable_production_sensitive_plate_ops,
        snapshot_interval=settings.edit_snapshot_interval,
        max_working_megapixels=settings.separation_max_working_megapixels,
    )


def _coerce_processing_scale(value: object) -> int | Literal["auto"]:
    """Stored run settings carry "auto" or 1-4; anything else falls back to automatic."""
    if isinstance(value, bool):
        return "auto"
    if isinstance(value, int) and 1 <= value <= 4:
        return value
    return "auto"


def _get_scoped_job(db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.organization_id == organization_id))
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job not found.")
    return job


def _resolve_active_source_asset(
    db: Session, *, organization_id: uuid.UUID, job: Job
) -> ArtworkAsset | None:
    if job.source_asset_id is not None:
        asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.organization_id == organization_id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.id == job.source_asset_id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                ArtworkAsset.is_active.is_(True),
            )
        )
        if asset is not None:
            return asset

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


def _get_scoped_palette(
    db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID, palette_id: uuid.UUID
) -> Palette:
    palette = db.scalar(
        select(Palette)
        .options(selectinload(Palette.entries))
        .where(
            Palette.id == palette_id,
            Palette.organization_id == organization_id,
            Palette.job_id == job_id,
        )
    )
    if palette is None:
        raise NotFoundError(code="PALETTE_NOT_FOUND", message="Palette not found on this job.")
    return palette


def _get_scoped_separation_set(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> SeparationSet:
    sep_set = db.scalar(
        select(SeparationSet)
        .options(
            selectinload(SeparationSet.plates),
            selectinload(SeparationSet.revision).selectinload(Revision.edit_operations),
        )
        .execution_options(populate_existing=True)
        .where(
            SeparationSet.id == separation_set_id,
            SeparationSet.organization_id == organization_id,
            SeparationSet.job_id == job_id,
        )
    )
    if sep_set is None:
        raise NotFoundError(
            code="SEPARATION_SET_NOT_FOUND",
            message="Separation set not found on this job.",
        )
    return sep_set


def _get_scoped_run(
    db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID, run_id: uuid.UUID
) -> ProcessingRun:
    run = db.scalar(
        select(ProcessingRun).where(
            ProcessingRun.id == run_id,
            ProcessingRun.organization_id == organization_id,
            ProcessingRun.job_id == job_id,
            ProcessingRun.task_type == ProcessingTaskType.GENERATE_SEPARATIONS,
        )
    )
    if run is None:
        raise NotFoundError(
            code="SEPARATION_RUN_NOT_FOUND",
            message="Separation processing run not found.",
        )
    return run


def _serialize_plate(plate: Plate) -> PlateRead:
    return PlateRead(
        id=plate.id,
        organization_id=plate.organization_id,
        separation_set_id=plate.separation_set_id,
        palette_entry_id=plate.palette_entry_id,
        mask_asset_id=plate.mask_asset_id,
        name=plate.name,
        colour_hex=plate.colour_hex,
        rgb_r=plate.rgb_r,
        rgb_g=plate.rgb_g,
        rgb_b=plate.rgb_b,
        canvas_width=plate.canvas_width,
        canvas_height=plate.canvas_height,
        origin_x=plate.origin_x,
        origin_y=plate.origin_y,
        is_visible=plate.is_visible,
        sort_order=plate.sort_order,
        swatch_metadata_json=dict(plate.swatch_metadata_json or {}),
        created_at=plate.created_at,
        updated_at=plate.updated_at,
    )


def _serialize_separation_summary(sep_set: SeparationSet) -> SeparationSetSummaryRead:
    ordered_plates = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
    visible_count = sum(1 for plate in ordered_plates if plate.is_visible)
    rev = sep_set.revision
    cfg = dict(sep_set.settings_json or {})
    is_working_draft = bool(cfg.get("is_working_draft", False))
    ops = sorted(rev.edit_operations, key=lambda op: op.sequence_number) if rev is not None else []
    active_ops = [op for op in ops if not op.is_undone]
    undone_ops = [op for op in ops if op.is_undone]
    saved_seq = int(cfg.get("saved_sequence", 0))
    active_seq = active_ops[-1].sequence_number if active_ops else 0
    has_unsaved = bool(cfg.get("has_unsaved_edits", is_working_draft)) and (
        is_working_draft or active_seq != saved_seq
    )
    unsaved_count = len([op for op in active_ops if op.sequence_number > saved_seq])
    if is_working_draft and active_seq > saved_seq:
        has_unsaved = True
    elif is_working_draft and active_seq == saved_seq and saved_seq == 0 and not ops:
        has_unsaved = False
    raw_base_rev = cfg.get("baseline_revision_id")
    baseline_revision_id = uuid.UUID(str(raw_base_rev)) if raw_base_rev else None
    is_baseline = baseline_revision_id is None and not is_working_draft

    return SeparationSetSummaryRead(
        id=sep_set.id,
        organization_id=sep_set.organization_id,
        job_id=sep_set.job_id,
        revision_id=sep_set.revision_id,
        revision_number=rev.revision_number if rev is not None else None,
        revision_status=rev.status if rev is not None else None,
        palette_id=sep_set.palette_id,
        processing_run_id=sep_set.processing_run_id,
        composite_preview_asset_id=sep_set.composite_preview_asset_id,
        canvas_width=sep_set.canvas_width,
        canvas_height=sep_set.canvas_height,
        origin_x=sep_set.origin_x,
        origin_y=sep_set.origin_y,
        mask_representation=sep_set.mask_representation,
        algorithm_name=sep_set.algorithm_name,
        algorithm_version=sep_set.algorithm_version,
        settings_json=cfg,
        plate_count=len(ordered_plates),
        visible_plate_count=visible_count,
        is_working_draft=is_working_draft,
        is_baseline=is_baseline,
        has_unsaved_edits=has_unsaved,
        unsaved_edit_count=unsaved_count,
        can_undo=len(active_ops) > 0,
        can_redo=len(undone_ops) > 0,
        baseline_revision_id=baseline_revision_id,
        validation_summary=(
            cfg.get("validation") if isinstance(cfg.get("validation"), dict) else None
        ),
        created_at=sep_set.created_at,
        updated_at=sep_set.updated_at,
    )


def _serialize_separation_set(sep_set: SeparationSet) -> SeparationSetRead:
    ordered_plates = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
    summary = _serialize_separation_summary(sep_set)
    return SeparationSetRead(
        **summary.model_dump(),
        plates=[_serialize_plate(plate) for plate in ordered_plates],
    )


def _validate_separation_source_and_palette(
    *,
    settings: Settings,
    source_asset: ArtworkAsset | None,
    palette: Palette | None,
    has_unconfirmed_palette: bool,
) -> tuple[ArtworkAsset, Palette, list[SeparationPaletteEntry]]:
    """Enforce SRS source + confirmed palette integrity before separation starts."""
    if source_asset is None:
        raise BadRequestError(
            code="NO_SOURCE_ARTWORK",
            message="Upload active source artwork to this job before generating separation plates.",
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

    if palette is None:
        if has_unconfirmed_palette:
            raise BadRequestError(
                code="PALETTE_NOT_CONFIRMED",
                message=(
                    "Confirm the palette before generating authoritative colour separation plates."
                ),
            )
        raise BadRequestError(
            code="NO_PALETTE_AVAILABLE",
            message="Analyze and confirm an artwork palette before starting separation.",
        )

    if not palette.is_confirmed:
        raise BadRequestError(
            code="PALETTE_NOT_CONFIRMED",
            message="Confirm the selected palette before generating colour separation plates.",
        )

    if (
        palette.source_checksum_sha256
        and source_asset.checksum_sha256 != palette.source_checksum_sha256
    ):
        raise BadRequestError(
            code="PALETTE_ARTWORK_MISMATCH",
            message=(
                "Active source artwork does not match this confirmed palette's source file. "
                "Re-analyze and confirm a palette for the current artwork."
            ),
        )

    selected_entries = sorted(
        (entry for entry in palette.entries if entry.is_selected),
        key=lambda e: (e.sort_order, e.entry_key, str(e.id)),
    )
    if not selected_entries:
        raise BadRequestError(
            code="NO_SELECTED_PALETTE_ENTRIES",
            message="Select at least one colour entry in the confirmed palette before separating.",
        )

    engine_entries = [
        SeparationPaletteEntry(
            palette_entry_id=str(entry.id),
            entry_key=entry.entry_key,
            name=entry.display_name,
            hex_value=entry.hex_value,
            rgb_r=entry.rgb_r,
            rgb_g=entry.rgb_g,
            rgb_b=entry.rgb_b,
            sort_order=entry.sort_order,
            is_selected=entry.is_selected,
        )
        for entry in selected_entries
    ]
    return source_asset, palette, engine_entries


def get_job_separation_state(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    job_id: uuid.UUID,
) -> JobSeparationStateRead:
    """Hydrate separation runs, revision history, active separation set, and config."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=settings.stale_task_timeout_seconds,
        job_id=job.id,
        task_type=ProcessingTaskType.GENERATE_SEPARATIONS,
    )
    source_asset = _resolve_active_source_asset(db, organization_id=tenant.organization.id, job=job)

    confirmed_palette = db.scalar(
        select(Palette)
        .where(
            Palette.organization_id == tenant.organization.id,
            Palette.job_id == job.id,
            Palette.is_confirmed.is_(True),
        )
        .order_by(Palette.confirmed_at.desc(), Palette.created_at.desc())
    )

    recent_runs = list(
        db.scalars(
            select(ProcessingRun)
            .where(
                ProcessingRun.organization_id == tenant.organization.id,
                ProcessingRun.job_id == job.id,
                ProcessingRun.task_type == ProcessingTaskType.GENERATE_SEPARATIONS,
            )
            .order_by(ProcessingRun.created_at.desc())
            .limit(12)
        ).all()
    )

    separation_sets = list(
        db.scalars(
            select(SeparationSet)
            .options(
                selectinload(SeparationSet.plates),
                selectinload(SeparationSet.revision).selectinload(Revision.edit_operations),
            )
            .execution_options(populate_existing=True)
            .where(
                SeparationSet.organization_id == tenant.organization.id,
                SeparationSet.job_id == job.id,
            )
            .order_by(SeparationSet.created_at.desc())
        ).all()
    )

    revisions = list(
        db.scalars(
            select(Revision)
            .where(
                Revision.organization_id == tenant.organization.id,
                Revision.job_id == job.id,
            )
            .order_by(Revision.revision_number.desc())
        ).all()
    )

    active_set = separation_sets[0] if separation_sets else None

    return JobSeparationStateRead(
        job_id=job.id,
        source_asset=ArtworkAssetRead.model_validate(source_asset) if source_asset else None,
        confirmed_palette_id=confirmed_palette.id if confirmed_palette else None,
        confirmed_palette_analysis_mode=(
            confirmed_palette.analysis_mode if confirmed_palette else None
        ),
        latest_run=ProcessingRunRead.model_validate(recent_runs[0]) if recent_runs else None,
        recent_runs=[ProcessingRunRead.model_validate(item) for item in recent_runs],
        active_separation_set=_serialize_separation_set(active_set) if active_set else None,
        separation_sets=[_serialize_separation_summary(item) for item in separation_sets],
        revisions=[RevisionRead.model_validate(rev) for rev in revisions],
        config=get_separation_config(settings),
    )


def start_job_separation(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    job_id: uuid.UUID,
    payload: SeparationStartRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ProcessingRunRead:
    """Validate source + confirmed palette, enqueue ProcessingRun, and schedule execution."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)

    if payload.idempotency_key is not None:
        existing = db.scalar(
            select(ProcessingRun).where(
                ProcessingRun.organization_id == tenant.organization.id,
                ProcessingRun.task_type == ProcessingTaskType.GENERATE_SEPARATIONS,
                ProcessingRun.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            if existing.job_id != job.id:
                raise ConflictError(
                    code="IDEMPOTENCY_KEY_REUSED",
                    message="Idempotency key has already been used for another separation job.",
                )
            return ProcessingRunRead.model_validate(existing)

    raw_source = _resolve_active_source_asset(db, organization_id=tenant.organization.id, job=job)
    palette: Palette | None = None
    if payload.palette_id is not None:
        palette = _get_scoped_palette(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            palette_id=payload.palette_id,
        )
        has_unconfirmed = not palette.is_confirmed
    else:
        palette = db.scalar(
            select(Palette)
            .options(selectinload(Palette.entries))
            .where(
                Palette.organization_id == tenant.organization.id,
                Palette.job_id == job.id,
                Palette.is_confirmed.is_(True),
            )
            .order_by(Palette.confirmed_at.desc(), Palette.created_at.desc())
        )
        has_unconfirmed = (
            palette is None
            and db.scalar(
                select(Palette.id).where(
                    Palette.organization_id == tenant.organization.id,
                    Palette.job_id == job.id,
                )
            )
            is not None
        )

    source_asset, confirmed_palette, _ = _validate_separation_source_and_palette(
        settings=settings,
        source_asset=raw_source,
        palette=palette,
        has_unconfirmed_palette=has_unconfirmed,
    )

    matching_rule: MatchingRule = (
        payload.matching_rule
        if payload.matching_rule is not None
        else (
            "exact_rgb"
            if confirmed_palette.analysis_mode == AnalysisMode.EXACT
            else "nearest_cielab"
        )
    )
    ignore_transparent = (
        payload.ignore_transparent
        if payload.ignore_transparent is not None
        else confirmed_palette.ignore_transparent
    )
    default_alpha_thresh = int(
        (confirmed_palette.settings_json or {}).get(
            "alpha_threshold", settings.analysis_alpha_threshold
        )
    )
    alpha_threshold = (
        int(payload.alpha_threshold)
        if payload.alpha_threshold is not None
        else default_alpha_thresh
    )

    if matching_rule == "exact_rgb":
        mask_representation = MaskRepresentation.BINARY
        min_speckle_px = 0
    else:
        mask_representation = (
            payload.mask_representation
            if payload.mask_representation is not None
            else MaskRepresentation.BINARY
        )
        min_speckle_px = (
            int(payload.min_speckle_px)
            if payload.min_speckle_px is not None
            else DEFAULT_MIN_FEATURE_PX
        )

    run_settings: dict[str, Any] = {
        "palette_id": str(confirmed_palette.id),
        "palette_name": confirmed_palette.name,
        "source_asset_id": str(source_asset.id),
        "source_checksum_sha256": source_asset.checksum_sha256,
        "matching_rule": matching_rule,
        "mask_representation": mask_representation.value,
        "min_speckle_px": min_speckle_px,
        "tolerance_delta_e": payload.tolerance_delta_e,
        "ignore_transparent": ignore_transparent,
        "alpha_threshold": alpha_threshold,
        "selected_entry_count": sum(1 for e in confirmed_palette.entries if e.is_selected),
        "denoise": payload.denoise or "auto",
        "jpeg_repair": payload.jpeg_repair or "auto",
        "smoothing": float(payload.smoothing) if payload.smoothing is not None else 1.0,
        "detail_recovery": (
            bool(payload.detail_recovery) if payload.detail_recovery is not None else True
        ),
        "processing_scale": (
            payload.processing_scale if payload.processing_scale is not None else "auto"
        ),
    }

    run = ProcessingRun(
        organization_id=tenant.organization.id,
        job_id=job.id,
        source_asset_id=source_asset.id,
        task_type=ProcessingTaskType.GENERATE_SEPARATIONS,
        status=ProcessingStatus.QUEUED,
        algorithm_name=SEPARATION_ALGORITHM_NAME,
        algorithm_version=SEPARATION_ALGORITHM_VERSION,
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
        action=AuditAction.SEPARATION_STARTED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={
            "job_id": str(job.id),
            "palette_id": str(confirmed_palette.id),
            "matching_rule": matching_rule,
            "mask_representation": mask_representation.value,
            "min_speckle_px": min_speckle_px,
            "selected_entry_count": run_settings["selected_entry_count"],
        },
    )
    db.commit()

    dispatcher.dispatch_separation_run(
        background_tasks,
        execute_separation_run,
        run_id=run.id,
        db_bind=db.get_bind(),
        settings=settings,
        storage=storage,
    )

    db.refresh(run)
    return ProcessingRunRead.model_validate(run)


def _cleanup_created_keys(storage: PrivateStorageBackend, keys: list[str]) -> None:
    for key in keys:
        try:
            storage.delete_object(key)
        except Exception:
            logger.warning("Failed to clean up staged derived separation asset %s", key)


def _mark_separation_terminal_state(
    db: Session,
    *,
    run_id: uuid.UUID,
    status: Literal[ProcessingStatus.FAILED, ProcessingStatus.CANCELLED],
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    run = db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
    if run is None:
        return
    run.status = status
    run.progress_stage = "cancelled" if status == ProcessingStatus.CANCELLED else "failed"
    run.completed_at = utcnow()
    if status == ProcessingStatus.FAILED:
        run.error_code = (error_code or "SEPARATION_EXECUTION_FAILED")[:64]
        run.error_message = (error_message or "Separation failed unexpectedly.")[:1000]
    else:
        run.error_code = None
        run.error_message = None

    record_audit_event(
        db,
        organization_id=run.organization_id,
        actor_user_id=run.created_by_id,
        actor_type=AuditActorType.WORKER,
        outcome=AuditOutcome.FAILURE if status == ProcessingStatus.FAILED else AuditOutcome.SUCCESS,
        action=(
            AuditAction.SEPARATION_FAILED
            if status == ProcessingStatus.FAILED
            else AuditAction.SEPARATION_CANCELLED
        ),
        entity_type="processing_run",
        entity_id=run.id,
        metadata={
            "job_id": str(run.job_id),
            "error_code": run.error_code,
            "error_message": run.error_message,
        },
    )
    db.commit()


def execute_separation_run(
    *,
    run_id: uuid.UUID,
    session_factory: sessionmaker[Session],
    settings: Settings,
    storage: PrivateStorageBackend,
) -> None:
    """Worker generating immutable binary plate masks and composite cleanly off-thread."""
    created_keys: list[str] = []
    started_mono = time.monotonic()
    run_job_id: uuid.UUID | None = None
    with session_factory() as db:
        try:
            run = db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
            if run is None or run.status == ProcessingStatus.CANCELLED:
                return
            run_job_id = run.job_id

            run.status = ProcessingStatus.RUNNING
            run.started_at = run.started_at or utcnow()
            run.completed_at = None
            run.error_code = None
            run.error_message = None
            run.progress_percent = 5
            run.progress_stage = "validating_inputs"
            db.commit()

            job = _get_scoped_job(db, organization_id=run.organization_id, job_id=run.job_id)
            run_settings: dict[str, Any] = dict(run.settings_json or {})

            source_asset: ArtworkAsset | None = None
            if run.source_asset_id is not None:
                source_asset = db.scalar(
                    select(ArtworkAsset).where(
                        ArtworkAsset.organization_id == run.organization_id,
                        ArtworkAsset.job_id == run.job_id,
                        ArtworkAsset.id == run.source_asset_id,
                        ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                    )
                )
            if source_asset is None:
                source_asset = _resolve_active_source_asset(
                    db, organization_id=run.organization_id, job=job
                )

            raw_pal_id = run_settings.get("palette_id")
            palette_uuid = uuid.UUID(str(raw_pal_id)) if raw_pal_id else None
            palette = (
                _get_scoped_palette(
                    db,
                    organization_id=run.organization_id,
                    job_id=run.job_id,
                    palette_id=palette_uuid,
                )
                if palette_uuid is not None
                else None
            )

            source_asset, confirmed_palette, engine_entries = (
                _validate_separation_source_and_palette(
                    settings=settings,
                    source_asset=source_asset,
                    palette=palette,
                    has_unconfirmed_palette=bool(palette is not None and not palette.is_confirmed),
                )
            )

            # Allocate a fresh sequential Revision without overwriting previous revisions.
            max_rev = (
                db.scalar(
                    select(func.max(Revision.revision_number)).where(Revision.job_id == job.id)
                )
                or 0
            )
            matching_rule_raw = str(run_settings.get("matching_rule", "nearest_cielab"))
            matching_rule: MatchingRule = (
                cast(MatchingRule, matching_rule_raw)
                if matching_rule_raw in ("exact_rgb", "nearest_cielab")
                else "nearest_cielab"
            )
            tol_raw = run_settings.get("tolerance_delta_e")
            tolerance_delta_e = float(tol_raw) if tol_raw is not None else None
            ignore_transparent = bool(
                run_settings.get("ignore_transparent", confirmed_palette.ignore_transparent)
            )
            ignore_border_background = bool(
                run_settings.get(
                    "ignore_border_background",
                    (confirmed_palette.settings_json or {}).get("ignore_border_background", False),
                )
            )
            alpha_threshold = int(
                run_settings.get("alpha_threshold", settings.analysis_alpha_threshold)
            )

            rev_settings = {
                **dict(run_settings),
                "change_type": "separation_generated",
                "change_summary": f"Generated {matching_rule} separation plates",
                "palette_id": str(confirmed_palette.id),
            }
            revision = Revision(
                id=uuid.uuid4(),
                organization_id=run.organization_id,
                job_id=job.id,
                revision_number=int(max_rev) + 1,
                parent_revision_id=job.current_revision_id,
                source_asset_id=source_asset.id,
                source_checksum_sha256=source_asset.checksum_sha256,
                status=RevisionStatus.DRAFT,
                algorithm_name=SEPARATION_ALGORITHM_NAME,
                algorithm_version=SEPARATION_ALGORITHM_VERSION,
                settings_json=rev_settings,
                created_by_id=run.created_by_id,
            )

            last_pct = [5]

            def on_progress(pct: int, stage: str) -> None:
                if pct <= last_pct[0]:
                    return
                last_pct[0] = pct
                with session_factory() as prog_db:
                    prog_run = prog_db.scalar(
                        select(ProcessingRun).where(ProcessingRun.id == run_id)
                    )
                    if prog_run is not None and prog_run.status == ProcessingStatus.RUNNING:
                        prog_run.progress_percent = pct
                        prog_run.progress_stage = stage[:128]
                        prog_db.commit()

            def check_cancelled() -> bool:
                with session_factory() as check_db:
                    current_status = check_db.scalar(
                        select(ProcessingRun.status).where(ProcessingRun.id == run_id)
                    )
                    return current_status == ProcessingStatus.CANCELLED

            mask_repr_str = str(run_settings.get("mask_representation", "binary"))
            mask_repr_mode: Literal["binary", "grayscale"] = (
                "grayscale"
                if (
                    matching_rule == "nearest_cielab"
                    and mask_repr_str == MaskRepresentation.GRAYSCALE.value
                )
                else "binary"
            )
            raw_min_speckle = run_settings.get("min_speckle_px")
            min_speckle_arg = (
                0
                if matching_rule == "exact_rgb"
                else (int(raw_min_speckle) if raw_min_speckle is not None else None)
            )
            region_provider = (
                StructuralRegionProvider() if matching_rule == "nearest_cielab" else None
            )
            with storage.open_local_copy(source_asset.storage_key) as local_path:
                sep_result = generate_separation_plates_from_file(
                    local_path,
                    entries=engine_entries,
                    matching_rule=matching_rule,
                    tolerance_delta_e=tolerance_delta_e,
                    ignore_transparent=ignore_transparent,
                    ignore_border_background=ignore_border_background,
                    alpha_threshold=alpha_threshold,
                    mask_representation=mask_repr_mode,
                    min_speckle_px=min_speckle_arg,
                    region_provider=region_provider,
                    denoise=str(run_settings.get("denoise") or "auto"),  # type: ignore[arg-type]
                    jpeg_repair=str(run_settings.get("jpeg_repair") or "auto"),  # type: ignore[arg-type]
                    smoothing=float(run_settings.get("smoothing", 1.0)),
                    detail_recovery=bool(run_settings.get("detail_recovery", True)),
                    processing_scale=_coerce_processing_scale(
                        run_settings.get("processing_scale", "auto")
                    ),
                    max_working_megapixels=settings.separation_max_working_megapixels,
                    source_dpi=source_asset.embedded_dpi_x,
                    target_dpi=settings.export_default_output_dpi,
                    source_revision_id=str(revision.id),
                    max_image_pixels=settings.max_image_pixels,
                    max_image_dimension_px=settings.max_image_dimension_px,
                    progress_callback=on_progress,
                    cancel_check=check_cancelled,
                )

            if check_cancelled():
                raise SeparationCancelledError(
                    code="SEPARATION_CANCELLED",
                    message="Separation run was cancelled before persisting output assets.",
                )

            on_progress(90, "storing_private_assets")

            db.add(revision)
            db.flush()

            comp_asset_id = uuid.uuid4()
            comp_key = build_private_storage_key(
                organization_id=run.organization_id,
                job_id=job.id,
                folder="derived",
                asset_uuid=comp_asset_id,
                extension="png",
            )
            storage.put_bytes(comp_key, sep_result.composite_png_bytes)
            created_keys.append(comp_key)

            comp_asset = ArtworkAsset(
                id=comp_asset_id,
                organization_id=run.organization_id,
                job_id=job.id,
                asset_type=AssetType.COMPOSITE_PREVIEW,
                storage_backend=storage.backend_type,
                storage_key=comp_key,
                original_filename=f"composite_rev_{revision.revision_number}.png",
                mime_type="image/png",
                file_size_bytes=len(sep_result.composite_png_bytes),
                width=sep_result.canvas_width,
                height=sep_result.canvas_height,
                colour_mode="RGBA",
                has_alpha=True,
                checksum_sha256=sep_result.composite_checksum_sha256,
                is_immutable=False,
                preview_status=PreviewStatus.NOT_APPLICABLE,
                is_active=True,
                created_by_id=run.created_by_id,
            )
            db.add(comp_asset)
            db.flush()

            sep_set_settings: dict[str, Any] = {
                **run_settings,
                "mask_representation": sep_result.mask_representation,
                "min_speckle_px": sep_result.min_speckle_px,
                "origin": "separation_run",
                "is_working_draft": False,
                "has_unsaved_edits": False,
                "ignore_border_background": ignore_border_background,
                "total_pixels": sep_result.total_pixels,
                "analyzed_pixels": sep_result.analyzed_pixels,
                "transparent_pixels": sep_result.transparent_pixels,
                "unassigned_pixels": sep_result.unassigned_pixels,
                "generated_at": sep_result.generated_at_iso,
                "input_report": sep_result.input_report,
                "validation": (
                    validation_report_to_dict(sep_result.validation)
                    if sep_result.validation is not None
                    else None
                ),
            }
            sep_set = SeparationSet(
                id=uuid.uuid4(),
                organization_id=run.organization_id,
                job_id=job.id,
                revision_id=revision.id,
                palette_id=confirmed_palette.id,
                processing_run_id=run.id,
                composite_preview_asset_id=comp_asset.id,
                canvas_width=sep_result.canvas_width,
                canvas_height=sep_result.canvas_height,
                origin_x=sep_result.origin_x,
                origin_y=sep_result.origin_y,
                mask_representation=(
                    MaskRepresentation.GRAYSCALE
                    if sep_result.mask_representation == "grayscale"
                    else MaskRepresentation.BINARY
                ),
                algorithm_name=sep_result.algorithm_name,
                algorithm_version=sep_result.algorithm_version,
                settings_json=sep_set_settings,
            )
            db.add(sep_set)
            db.flush()

            for plate_art in sep_result.plates:
                mask_asset_id = uuid.uuid4()
                mask_key = build_private_storage_key(
                    organization_id=run.organization_id,
                    job_id=job.id,
                    folder="derived",
                    asset_uuid=mask_asset_id,
                    extension="png",
                )
                storage.put_bytes(mask_key, plate_art.mask_png_bytes)
                created_keys.append(mask_key)

                mask_asset = ArtworkAsset(
                    id=mask_asset_id,
                    organization_id=run.organization_id,
                    job_id=job.id,
                    asset_type=AssetType.PLATE_MASK,
                    storage_backend=storage.backend_type,
                    storage_key=mask_key,
                    original_filename=(
                        f"plate_{plate_art.sort_order + 1:02d}_rev_{revision.revision_number}.png"
                    ),
                    mime_type="image/png",
                    file_size_bytes=len(plate_art.mask_png_bytes),
                    width=plate_art.canvas_width,
                    height=plate_art.canvas_height,
                    colour_mode="L",
                    has_alpha=False,
                    checksum_sha256=plate_art.mask_checksum_sha256,
                    is_immutable=True,
                    preview_status=PreviewStatus.NOT_APPLICABLE,
                    is_active=True,
                    created_by_id=run.created_by_id,
                )
                db.add(mask_asset)
                db.flush()

                plate_id = uuid.uuid4()
                plate_row = Plate(
                    id=plate_id,
                    organization_id=run.organization_id,
                    separation_set_id=sep_set.id,
                    palette_entry_id=uuid.UUID(plate_art.palette_entry_id),
                    mask_asset_id=mask_asset.id,
                    name=plate_art.name[:128],
                    colour_hex=plate_art.colour_hex,
                    rgb_r=plate_art.rgb_r,
                    rgb_g=plate_art.rgb_g,
                    rgb_b=plate_art.rgb_b,
                    canvas_width=plate_art.canvas_width,
                    canvas_height=plate_art.canvas_height,
                    origin_x=plate_art.origin_x,
                    origin_y=plate_art.origin_y,
                    is_visible=True,
                    sort_order=plate_art.sort_order,
                    swatch_metadata_json={
                        "plate_id": str(plate_id),
                        "palette_entry_id": plate_art.palette_entry_id,
                        "entry_key": plate_art.entry_key,
                        "pixel_count": plate_art.pixel_count,
                        "coverage_percent": plate_art.coverage_percent,
                        "mask_checksum_sha256": plate_art.mask_checksum_sha256,
                        "generated_at": plate_art.generated_at_iso,
                        "algorithm_name": plate_art.algorithm_name,
                        "algorithm_version": plate_art.algorithm_version,
                        "source_revision_id": str(revision.id),
                        "source_asset_id": str(source_asset.id),
                        "source_checksum_sha256": source_asset.checksum_sha256,
                        "matching_rule": matching_rule,
                        "mask_representation": sep_result.mask_representation,
                        "min_speckle_px": sep_result.min_speckle_px,
                        "tolerance_delta_e": tolerance_delta_e,
                    },
                )
                db.add(plate_row)

            # Final race check against external cancel before committing new revision
            if check_cancelled():
                raise SeparationCancelledError(
                    code="SEPARATION_CANCELLED",
                    message="Separation run was cancelled prior to finalizing plates.",
                )

            revision.settings_json = {
                **dict(revision.settings_json or {}),
                "change_summary": (
                    f"Generated {len(sep_result.plates)} separation plates ({matching_rule})"
                ),
                "separation_set_id": str(sep_set.id),
            }
            job.current_revision_id = revision.id
            run.revision_id = revision.id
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
                action=AuditAction.SEPARATION_SUCCEEDED,
                entity_type="separation_set",
                entity_id=sep_set.id,
                metadata={
                    "job_id": str(job.id),
                    "processing_run_id": str(run.id),
                    "revision_id": str(revision.id),
                    "revision_number": revision.revision_number,
                    "plate_count": len(sep_result.plates),
                    "canvas_width": sep_result.canvas_width,
                    "canvas_height": sep_result.canvas_height,
                    "algorithm_version": sep_result.algorithm_version,
                },
            )
            db.commit()
        except SeparationCancelledError:
            db.rollback()
            _cleanup_created_keys(storage, created_keys)
            _mark_separation_terminal_state(db, run_id=run_id, status=ProcessingStatus.CANCELLED)
        except SeparationEngineError as exc:
            db.rollback()
            _cleanup_created_keys(storage, created_keys)
            _mark_separation_terminal_state(
                db,
                run_id=run_id,
                status=ProcessingStatus.FAILED,
                error_code=exc.code,
                error_message=exc.message,
            )
        except BadRequestError as exc:
            db.rollback()
            _cleanup_created_keys(storage, created_keys)
            _mark_separation_terminal_state(
                db,
                run_id=run_id,
                status=ProcessingStatus.FAILED,
                error_code=exc.code,
                error_message=exc.message,
            )
        except Exception as exc:
            logger.exception("Unexpected error during colour separation run %s", run_id)
            report_worker_exception(
                exc=exc,
                stage="colour_separation",
                run_id=run_id,
                settings=settings,
                job_id=run_job_id,
                error_code="SEPARATION_EXECUTION_FAILED",
                duration_ms=int((time.monotonic() - started_mono) * 1000),
            )
            db.rollback()
            _cleanup_created_keys(storage, created_keys)
            _mark_separation_terminal_state(
                db,
                run_id=run_id,
                status=ProcessingStatus.FAILED,
                error_code="SEPARATION_EXECUTION_FAILED",
                error_message="Separation plate generation encountered an unexpected error. Retry.",
            )
    trim_process_memory()


def cancel_separation_run(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    run_id: uuid.UUID,
) -> ProcessingRunRead:
    """Request cancellation on a queued or running separation run cleanly."""
    run = _get_scoped_run(db, organization_id=tenant.organization.id, job_id=job_id, run_id=run_id)
    if run.status not in (ProcessingStatus.QUEUED, ProcessingStatus.RUNNING):
        raise ConflictError(
            code="SEPARATION_RUN_TERMINAL",
            message=f"Cannot cancel a separation run that is already {run.status.value}.",
        )
    run.status = ProcessingStatus.CANCELLED
    run.progress_stage = "cancelled"
    run.completed_at = utcnow()
    run.error_code = None
    run.error_message = None

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.SEPARATION_CANCELLED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={"job_id": str(job_id)},
    )
    db.commit()
    db.refresh(run)
    return ProcessingRunRead.model_validate(run)


def retry_separation_run(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    job_id: uuid.UUID,
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks | None = None,
) -> ProcessingRunRead:
    """Retry a failed or cancelled separation run safely preserving prior artifacts."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=settings.stale_task_timeout_seconds,
        job_id=job.id,
        task_type=ProcessingTaskType.GENERATE_SEPARATIONS,
    )
    run = _get_scoped_run(db, organization_id=tenant.organization.id, job_id=job.id, run_id=run_id)
    if run.status not in (ProcessingStatus.FAILED, ProcessingStatus.CANCELLED):
        raise ConflictError(
            code="SEPARATION_RETRY_NOT_ALLOWED",
            message="Only failed or cancelled separation runs can be retried cleanly.",
        )

    raw_source = _resolve_active_source_asset(db, organization_id=tenant.organization.id, job=job)
    raw_pal_id = (run.settings_json or {}).get("palette_id")
    palette = (
        _get_scoped_palette(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            palette_id=uuid.UUID(str(raw_pal_id)),
        )
        if raw_pal_id
        else None
    )
    source_asset, _, _ = _validate_separation_source_and_palette(
        settings=settings,
        source_asset=raw_source,
        palette=palette,
        has_unconfirmed_palette=bool(palette is not None and not palette.is_confirmed),
    )

    run.source_asset_id = source_asset.id
    run.status = ProcessingStatus.QUEUED
    run.progress_percent = 0
    run.progress_stage = "queued_retry"
    run.retry_count += 1
    run.error_code = None
    run.error_message = None
    run.started_at = None
    run.completed_at = None

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.SEPARATION_STARTED,
        entity_type="processing_run",
        entity_id=run.id,
        metadata={"job_id": str(job.id), "retry_count": run.retry_count},
    )
    db.commit()

    dispatcher.dispatch_separation_run(
        background_tasks,
        execute_separation_run,
        run_id=run.id,
        db_bind=db.get_bind(),
        settings=settings,
        storage=storage,
    )
    db.refresh(run)
    return ProcessingRunRead.model_validate(run)


def get_separation_set_detail(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> SeparationSetRead:
    """Fetch complete separation set and aligned plate metadata scoped to tenant."""
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    return _serialize_separation_set(sep_set)


def update_separation_plate(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    plate_id: uuid.UUID,
    payload: PlateUpdateRequest,
) -> SeparationSetRead:
    """
    Update plate visibility or name within an unlocked draft revision and reconstruct the
    composite preview cleanly from stored private plate mask assets (`SRS FR-SEP-004/006`).
    """
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    if sep_set.revision is not None and (
        sep_set.revision.status == RevisionStatus.APPROVED or sep_set.revision.is_locked
    ):
        raise ConflictError(
            code="REVISION_LOCKED",
            message="Approved or locked separation revisions cannot be modified in place.",
        )

    target_plate = next((p for p in sep_set.plates if p.id == plate_id), None)
    if target_plate is None:
        raise NotFoundError(
            code="PLATE_NOT_FOUND", message="Plate not found in this separation set."
        )

    visibility_changed = (
        payload.is_visible is not None and payload.is_visible != target_plate.is_visible
    )
    if payload.is_visible is not None:
        target_plate.is_visible = payload.is_visible
    if payload.name is not None:
        target_plate.name = payload.name.strip()[:128]
    db.flush()

    if visibility_changed:
        ordered = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
        asset_ids = [p.mask_asset_id for p in ordered if p.mask_asset_id is not None]
        assets_by_id = {
            asset.id: asset
            for asset in db.scalars(
                select(ArtworkAsset).where(
                    ArtworkAsset.id.in_(asset_ids),
                    ArtworkAsset.organization_id == tenant.organization.id,
                )
            ).all()
        }
        layers: list[CompositeMaskLayer] = []
        for plate in ordered:
            if plate.mask_asset_id is None or plate.mask_asset_id not in assets_by_id:
                raise BadRequestError(
                    code="MISSING_PLATE_MASK_ASSET",
                    message=(
                        "Plate mask asset missing in private storage for composite reconstruction."
                    ),
                )
            mask_bytes = storage.read_bytes(assets_by_id[plate.mask_asset_id].storage_key)
            layers.append(
                CompositeMaskLayer(
                    is_visible=plate.is_visible,
                    rgb_r=plate.rgb_r,
                    rgb_g=plate.rgb_g,
                    rgb_b=plate.rgb_b,
                    mask_png_bytes=mask_bytes,
                )
            )

        comp_png, comp_sha = reconstruct_composite_from_mask_pngs(
            canvas_width=sep_set.canvas_width,
            canvas_height=sep_set.canvas_height,
            layers=layers,
        )
        new_comp_id = uuid.uuid4()
        new_comp_key = build_private_storage_key(
            organization_id=tenant.organization.id,
            job_id=sep_set.job_id,
            folder="derived",
            asset_uuid=new_comp_id,
            extension="png",
        )
        storage.put_bytes(new_comp_key, comp_png)
        new_comp_asset = ArtworkAsset(
            id=new_comp_id,
            organization_id=tenant.organization.id,
            job_id=sep_set.job_id,
            asset_type=AssetType.COMPOSITE_PREVIEW,
            storage_backend=storage.backend_type,
            storage_key=new_comp_key,
            original_filename=f"composite_{sep_set.id}.png",
            mime_type="image/png",
            file_size_bytes=len(comp_png),
            width=sep_set.canvas_width,
            height=sep_set.canvas_height,
            colour_mode="RGBA",
            has_alpha=True,
            checksum_sha256=comp_sha,
            is_immutable=False,
            preview_status=PreviewStatus.NOT_APPLICABLE,
            is_active=True,
            created_by_id=tenant.auth.user.id,
        )
        db.add(new_comp_asset)
        db.flush()
        sep_set.composite_preview_asset_id = new_comp_asset.id

    sep_set.updated_at = utcnow()
    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PLATE_UPDATED,
        entity_type="plate",
        entity_id=target_plate.id,
        metadata={
            "job_id": str(sep_set.job_id),
            "separation_set_id": str(sep_set.id),
            "is_visible": target_plate.is_visible,
            "plate_name": target_plate.name,
        },
    )
    db.commit()

    refreshed = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    return _serialize_separation_set(refreshed)


def render_separation_composite_bytes(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> bytes:
    """Return authorized composite PNG bytes reconstructed strictly from stored plate masks."""
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    if sep_set.composite_preview_asset_id is not None:
        comp_asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.id == sep_set.composite_preview_asset_id,
                ArtworkAsset.organization_id == tenant.organization.id,
            )
        )
        if comp_asset is not None:
            return storage.read_bytes(comp_asset.storage_key)

    ordered = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
    layers: list[CompositeMaskLayer] = []
    for plate in ordered:
        if plate.mask_asset_id is None:
            continue
        asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.id == plate.mask_asset_id,
                ArtworkAsset.organization_id == tenant.organization.id,
            )
        )
        if asset is None:
            continue
        layers.append(
            CompositeMaskLayer(
                is_visible=plate.is_visible,
                rgb_r=plate.rgb_r,
                rgb_g=plate.rgb_g,
                rgb_b=plate.rgb_b,
                mask_png_bytes=storage.read_bytes(asset.storage_key),
            )
        )
    png_bytes, _ = reconstruct_composite_from_mask_pngs(
        canvas_width=sep_set.canvas_width,
        canvas_height=sep_set.canvas_height,
        layers=layers,
    )
    return png_bytes


def render_separation_plate_mask_bytes(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    plate_id: uuid.UUID,
    preview_mode: Literal["mask", "tinted"] = "mask",
) -> bytes:
    """
    Stream raw binary grayscale plate mask PNG or ink-tinted RGBA isolation from private store.
    """
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    plate = next((p for p in sep_set.plates if p.id == plate_id), None)
    if plate is None:
        raise NotFoundError(
            code="PLATE_NOT_FOUND", message="Plate not found in this separation set."
        )
    if plate.mask_asset_id is None:
        raise NotFoundError(
            code="PLATE_MASK_ASSET_MISSING",
            message="Plate mask asset is unavailable for this plate.",
        )
    mask_asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == plate.mask_asset_id,
            ArtworkAsset.organization_id == tenant.organization.id,
        )
    )
    if mask_asset is None:
        raise NotFoundError(
            code="PLATE_MASK_ASSET_MISSING",
            message="Plate mask asset could not be located in private storage.",
        )

    mask_bytes = storage.read_bytes(mask_asset.storage_key)
    if preview_mode == "tinted":
        return render_tinted_plate_preview_from_mask_png(
            mask_bytes,
            canvas_width=plate.canvas_width,
            canvas_height=plate.canvas_height,
            rgb_r=plate.rgb_r,
            rgb_g=plate.rgb_g,
            rgb_b=plate.rgb_b,
        )
    return mask_bytes
