"""Request-independent domain services for Phase 11 export deliverables (`SRS FR-EXP-001..012`)."""

import hashlib
import logging
import os
import tempfile
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from engines.palette.analyzer import load_normalized_srgb_from_file
from engines.separation import SeparationEngineError, SpotChannelMode
from engines.separation.exporter import (
    EXPORT_ENGINE_NAME,
    EXPORT_ENGINE_VERSION,
    ExportEstimate,
    ExportPlateInput,
    RevisionExportRequestData,
    build_validated_revision_export,
    estimate_export_requirements,
    get_export_format_capabilities,
)
from engines.separation.psd_exporter import PSD_MAX_DIMENSION_PX
from engines.separation.resolution import (
    ASSUMED_SOURCE_DPI,
    ResolutionPlan,
    ResolutionPlanError,
    plan_output_resolution,
    working_scale,
)
from engines.separation.rotary import TiffCompression, TiffPolarity
from engines.separation.spot_separation import (
    detect_chroma_subsampling,
    restore_subsampled_chroma,
)
from fastapi import BackgroundTasks
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import (
    ROLE_PERMISSION_MATRIX,
    AssetType,
    AuditAction,
    AuditActorType,
    AuditOutcome,
    ExportFormat,
    MembershipStatus,
    OrganizationStatus,
    PermissionCode,
    PreviewStatus,
    ProcessingStatus,
    ProcessingTaskType,
)
from app.core.errors import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    UnprocessableEntityError,
)
from app.core.monitoring import report_worker_exception, trim_process_memory
from app.core.security import create_signed_download_token, verify_signed_download_token
from app.db.base import utcnow
from app.models.identity import Organization, OrganizationMembership, Role, User
from app.models.processing import ProcessingRun, Revision
from app.models.quality import Export, PreflightReport
from app.models.separation import SeparationSet
from app.models.workspace import ArtworkAsset, Job
from app.schemas.processing import RevisionRead
from app.schemas.quality import (
    ExportCreate,
    ExportDownloadLinkRead,
    ExportFormatCapabilityRead,
    ExportRead,
    ExportResolutionInputsRead,
    ExportSizeEstimateRead,
    ExportSizePreviewRead,
    JobExportStateRead,
)
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend, build_private_storage_key
from app.services.tasks.dispatcher import TaskDispatcher
from app.services.tasks.reconciliation import reconcile_stale_tasks
from app.services.workspace.preflight_service import list_job_preflight_reports

logger = logging.getLogger(__name__)


def _export_stale_timeout(settings: Settings | None) -> int:
    """Seconds without a heartbeat after which a queued / running export counts as lost."""
    if settings is None:
        return 600
    return max(1, min(settings.stale_task_timeout_seconds, settings.export_stale_after_seconds))


def _get_scoped_job(db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalar(
        select(Job)
        .options(selectinload(Job.project))
        .where(Job.id == job_id, Job.organization_id == organization_id)
    )
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job not found.")
    return job


def _get_scoped_revision(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Revision:
    rev = db.scalar(
        select(Revision)
        .options(
            selectinload(Revision.separation_sets).selectinload(SeparationSet.plates),
            selectinload(Revision.edit_operations),
            selectinload(Revision.source_asset),
        )
        .where(
            Revision.id == revision_id,
            Revision.organization_id == organization_id,
            Revision.job_id == job_id,
        )
    )
    if rev is None:
        raise NotFoundError(code="REVISION_NOT_FOUND", message="Target job revision not found.")
    return rev


def _serialize_export(exp: Export) -> ExportRead:
    run = getattr(exp, "processing_run", None)
    pkg = getattr(exp, "package_asset", None)
    rev = getattr(exp, "revision", None)
    cfg = dict(exp.settings_json or {})
    raw_deliverable = cfg.get("deliverable")
    deliverable_meta: dict[str, Any] = raw_deliverable if isinstance(raw_deliverable, dict) else {}

    return ExportRead(
        id=exp.id,
        organization_id=exp.organization_id,
        job_id=exp.job_id,
        revision_id=exp.revision_id,
        revision_number=rev.revision_number if rev is not None else None,
        preflight_report_id=exp.preflight_report_id,
        processing_run_id=exp.processing_run_id,
        export_format=exp.export_format,
        status=exp.status,
        package_asset_id=exp.package_asset_id,
        manifest_asset_id=exp.manifest_asset_id,
        algorithm_version=exp.algorithm_version,
        settings_json=cfg,
        warning_acknowledged=exp.warning_acknowledged,
        created_by_id=exp.created_by_id,
        completed_at=exp.completed_at,
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        progress_percent=run.progress_percent if run is not None else None,
        progress_stage=run.progress_stage if run is not None else None,
        error_code=run.error_code if run is not None else deliverable_meta.get("error_code"),
        error_message=(
            run.error_message if run is not None else deliverable_meta.get("error_message")
        ),
        retry_count=run.retry_count if run is not None else int(cfg.get("retry_count", 0)),
        primary_filename=(
            pkg.original_filename
            if pkg is not None
            else (
                str(deliverable_meta["filename"])
                if deliverable_meta.get("filename") is not None
                else None
            )
        ),
        mime_type=(
            pkg.mime_type
            if pkg is not None
            else (
                str(deliverable_meta["mime_type"])
                if deliverable_meta.get("mime_type") is not None
                else None
            )
        ),
        file_size_bytes=(
            pkg.file_size_bytes
            if pkg is not None
            else (
                int(deliverable_meta["byte_size"])
                if deliverable_meta.get("byte_size") is not None
                else None
            )
        ),
        checksum_sha256=(
            pkg.checksum_sha256
            if pkg is not None
            else (
                str(deliverable_meta["checksum_sha256"])
                if deliverable_meta.get("checksum_sha256") is not None
                else None
            )
        ),
        deliverable_files_count=(
            int(deliverable_meta["deliverable_files_count"])
            if deliverable_meta.get("deliverable_files_count") is not None
            else None
        ),
        manifest_summary=(
            deliverable_meta.get("manifest_summary")
            if isinstance(deliverable_meta.get("manifest_summary"), dict)
            else None
        ),
        download_available=(
            exp.status == ProcessingStatus.SUCCEEDED and exp.package_asset_id is not None
        ),
        retryable=exp.status == ProcessingStatus.FAILED,
    )


def _compute_revision_draft_flags(
    revision: Revision, sep_set: SeparationSet | None
) -> tuple[bool, bool]:
    if sep_set is None:
        return False, False
    cfg = dict(sep_set.settings_json or {})
    is_working_draft = bool(cfg.get("is_working_draft", False))
    ops = sorted(revision.edit_operations, key=lambda op: op.sequence_number)
    active_ops = [op for op in ops if not op.is_undone]
    saved_seq = int(cfg.get("saved_sequence", 0))
    active_seq = active_ops[-1].sequence_number if active_ops else 0
    has_unsaved = bool(cfg.get("has_unsaved_edits", is_working_draft)) and (
        is_working_draft or active_seq != saved_seq
    )
    if is_working_draft and active_seq > saved_seq:
        has_unsaved = True
    elif is_working_draft and active_seq == saved_seq and saved_seq == 0 and not ops:
        has_unsaved = False
    return is_working_draft, has_unsaved


def _validate_export_preconditions(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job: Job,
    revision: Revision,
    export_format: ExportFormat,
    requested_report_id: uuid.UUID | None,
    warning_acknowledged: bool,
    settings: Settings | None = None,
    include_psd_layered: bool = False,
    include_psd_multichannel: bool = False,
    include_tiff_screens: bool = False,
) -> tuple[SeparationSet, PreflightReport]:
    """Enforce format capability, immutable saved revision, and revision preflight gate."""
    enable_psd = settings.enable_psd_export if settings is not None else True
    enable_psd_mc = settings.enable_psd_multichannel_export if settings is not None else True
    enable_tiff = settings.enable_tiff_export if settings is not None else True
    caps = {
        c.format_key: c
        for c in get_export_format_capabilities(
            enable_psd_export=enable_psd,
            enable_psd_multichannel_export=enable_psd_mc,
            enable_tiff_export=enable_tiff,
        )
    }
    cap = caps.get(export_format.value)
    if cap is None or not cap.enabled:
        raise BadRequestError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                cap.disabled_reason
                if cap and cap.disabled_reason
                else f"Export format '{export_format.value}' is not currently enabled."
            ),
        )
    if include_psd_layered and not caps["psd_layered"].enabled:
        raise BadRequestError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                caps["psd_layered"].disabled_reason
                or "Layered PSD export is not currently enabled."
            ),
        )
    if include_psd_multichannel and not caps["psd_multichannel"].enabled:
        raise BadRequestError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                caps["psd_multichannel"].disabled_reason
                or "Multichannel spot-channel PSD export is not currently enabled."
            ),
        )
    if include_tiff_screens and not caps["tiff_plates"].enabled:
        raise BadRequestError(
            code="UNSUPPORTED_EXPORT_FORMAT",
            message=(
                caps["tiff_plates"].disabled_reason
                or "TIFF screen export is not currently enabled."
            ),
        )

    sep_set = max(
        revision.separation_sets,
        key=lambda s: s.created_at,
        default=None,
    )
    if sep_set is None or not sep_set.plates:
        raise ConflictError(
            code="REVISION_MISSING_SEPARATIONS",
            message="Target revision has no separation plates to export.",
        )

    is_working_draft, has_unsaved = _compute_revision_draft_flags(revision, sep_set)
    if is_working_draft or has_unsaved:
        raise ConflictError(
            code="UNSAVED_WORKING_DRAFT",
            message=(
                "Cannot export directly from an unsaved editor working draft. "
                "Save edits as an immutable revision first."
            ),
        )

    report: PreflightReport | None = None
    if requested_report_id is not None:
        report = db.scalar(
            select(PreflightReport).where(
                PreflightReport.id == requested_report_id,
                PreflightReport.organization_id == organization_id,
                PreflightReport.job_id == job.id,
                PreflightReport.revision_id == revision.id,
            )
        )
        if report is None:
            raise NotFoundError(
                code="PREFLIGHT_REPORT_NOT_FOUND",
                message="Referenced preflight report does not belong to this revision.",
            )
    else:
        report = db.scalar(
            select(PreflightReport)
            .where(
                PreflightReport.organization_id == organization_id,
                PreflightReport.job_id == job.id,
                PreflightReport.revision_id == revision.id,
            )
            .order_by(PreflightReport.created_at.desc())
        )

    if report is None:
        raise ConflictError(
            code="PREFLIGHT_REQUIRED",
            message="Run structural preflight on this revision before starting export.",
        )

    rep_created = (
        report.created_at.replace(tzinfo=UTC)
        if report.created_at.tzinfo is None
        else report.created_at
    )
    sep_updated = (
        sep_set.updated_at.replace(tzinfo=UTC)
        if sep_set.updated_at.tzinfo is None
        else sep_set.updated_at
    )
    if rep_created < sep_updated:
        raise ConflictError(
            code="PREFLIGHT_STALE",
            message=(
                "Revision changed after the last preflight report. "
                "Rerun preflight before exporting."
            ),
        )

    if report.has_blocking_errors:
        raise ConflictError(
            code="PREFLIGHT_BLOCKING_ERRORS",
            message=(
                f"Export blocked by {report.error_count} preflight error(s). "
                "Resolve all blocking errors and rerun preflight."
            ),
        )

    if report.warning_count > 0 and not warning_acknowledged:
        raise ConflictError(
            code="PREFLIGHT_WARNINGS_UNACKNOWLEDGED",
            message=(
                f"Revision preflight reported {report.warning_count} warning(s). "
                "Acknowledge warnings explicitly to proceed with export."
            ),
        )

    return sep_set, report


def get_job_export_state(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    settings: Settings | None = None,
) -> JobExportStateRead:
    """Return complete preflight, saved revision, format capability, and export list state."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=_export_stale_timeout(settings),
        job_id=job.id,
        task_type=ProcessingTaskType.BUILD_EXPORT,
    )
    revisions = db.scalars(
        select(Revision)
        .options(
            selectinload(Revision.separation_sets),
            selectinload(Revision.edit_operations),
        )
        .where(Revision.organization_id == tenant.organization.id, Revision.job_id == job.id)
        .order_by(Revision.revision_number.desc())
    ).all()

    active_sep = db.scalar(
        select(SeparationSet)
        .where(
            SeparationSet.organization_id == tenant.organization.id,
            SeparationSet.job_id == job.id,
        )
        .order_by(SeparationSet.updated_at.desc())
    )
    active_rev = next(
        (r for r in revisions if active_sep and r.id == active_sep.revision_id), None
    ) or (revisions[0] if revisions else None)
    is_draft, has_unsaved = (
        _compute_revision_draft_flags(active_rev, active_sep)
        if active_rev is not None
        else (False, False)
    )

    preflight_reports = list_job_preflight_reports(db, tenant=tenant, job_id=job.id)
    target_rev_id = job.current_revision_id or (revisions[0].id if revisions else None)
    latest_pf = next(
        (r for r in preflight_reports if target_rev_id and r.revision_id == target_rev_id),
        preflight_reports[0] if preflight_reports else None,
    )

    exports = db.scalars(
        select(Export)
        .options(
            selectinload(Export.processing_run),
            selectinload(Export.package_asset),
            selectinload(Export.revision),
        )
        .where(Export.organization_id == tenant.organization.id, Export.job_id == job.id)
        .order_by(Export.created_at.desc())
    ).all()

    capabilities = [
        ExportFormatCapabilityRead(
            format_key=c.format_key,
            label=c.label,
            description=c.description,
            enabled=c.enabled,
            disabled_reason=c.disabled_reason,
        )
        for c in get_export_format_capabilities(
            enable_psd_export=settings.enable_psd_export if settings is not None else True,
            enable_psd_multichannel_export=(
                settings.enable_psd_multichannel_export if settings is not None else True
            ),
            enable_tiff_export=settings.enable_tiff_export if settings is not None else True,
        )
    ]

    return JobExportStateRead(
        job_id=job.id,
        current_revision_id=target_rev_id,
        revisions=[RevisionRead.model_validate(r) for r in revisions],
        active_separation_set_id=active_sep.id if active_sep else None,
        has_unsaved_editor_changes=has_unsaved,
        is_working_draft=is_draft,
        latest_preflight=latest_pf,
        preflight_reports=preflight_reports,
        capabilities=capabilities,
        exports=[_serialize_export(item) for item in exports],
        resolution_inputs=_resolution_inputs(
            next((r for r in revisions if r.id == target_rev_id), None), settings
        ),
    )


def _resolution_inputs(
    revision: Revision | None, settings: Settings | None
) -> ExportResolutionInputsRead | None:
    """The numbers an export of `revision` sizes its output from (see the schema)."""
    if revision is None:
        return None
    sep_set = max(revision.separation_sets, key=lambda s: s.created_at, default=None)
    if sep_set is None or sep_set.canvas_width <= 0 or sep_set.canvas_height <= 0:
        return None
    src = revision.source_asset
    scale = working_scale(
        sep_set.canvas_width,
        sep_set.canvas_height,
        src.width if src is not None else None,
        src.height if src is not None else None,
    )
    return ExportResolutionInputsRead(
        revision_id=revision.id,
        canvas_width=sep_set.canvas_width,
        canvas_height=sep_set.canvas_height,
        source_pixel_scale=float(scale or 1),
        embedded_dpi_x=src.embedded_dpi_x if src is not None else None,
        embedded_dpi_y=src.embedded_dpi_y if src is not None else None,
        assumed_source_dpi=ASSUMED_SOURCE_DPI,
        max_output_megapixels=(
            settings.export_max_output_megapixels if settings is not None else 200.0
        ),
        max_output_bytes=(
            settings.export_max_output_bytes if settings is not None else 2_000_000_000
        ),
        worker_memory_mb=(
            settings.export_worker_memory_mb if settings is not None else 1024
        ),
        psd_max_dimension_px=PSD_MAX_DIMENSION_PX,
        export_enable_psb=(settings.export_enable_psb if settings is not None else False),
        default_output_dpi=(settings.export_default_output_dpi if settings is not None else 300.0),
    )


def _plan_and_estimate_export(
    *,
    revision: Revision,
    sep_set: SeparationSet,
    settings: Settings,
    export_format: str,
    include_psd_layered: bool,
    include_psd_multichannel: bool,
    include_tiff_screens: bool,
    include_png_plates: bool,
    output_dpi: float | None,
    source_dpi_override: float | None,
) -> ExportEstimate:
    """Compute exact output geometry and pre-enqueue memory/format safety check."""
    src = revision.source_asset
    scale = float(
        working_scale(
            sep_set.canvas_width,
            sep_set.canvas_height,
            src.width if src is not None else None,
            src.height if src is not None else None,
        )
        or 1
    )
    embedded_x = src.embedded_dpi_x if src is not None else None
    embedded_y = src.embedded_dpi_y if src is not None else None
    if output_dpi is None:
        base_dpi_x = float(source_dpi_override or embedded_x or ASSUMED_SOURCE_DPI) * (
            1.0 if source_dpi_override else scale
        )
        base_dpi_y = float(source_dpi_override or embedded_y or ASSUMED_SOURCE_DPI) * (
            1.0 if source_dpi_override else scale
        )
        plan = ResolutionPlan(
            source_width=sep_set.canvas_width,
            source_height=sep_set.canvas_height,
            source_dpi_x=base_dpi_x,
            source_dpi_y=base_dpi_y,
            source_dpi_origin=(
                "override"
                if source_dpi_override
                else ("embedded" if embedded_x or embedded_y else "assumed")
            ),
            target_dpi=base_dpi_x,
            output_width=sep_set.canvas_width,
            output_height=sep_set.canvas_height,
            output_dpi_x=base_dpi_x,
            output_dpi_y=base_dpi_y,
        )
    else:
        try:
            plan = plan_output_resolution(
                sep_set.canvas_width,
                sep_set.canvas_height,
                target_dpi=float(output_dpi),
                embedded_dpi_x=embedded_x,
                embedded_dpi_y=embedded_y,
                source_dpi_override=source_dpi_override,
                # Check raw target size before megapixel cap so estimate gives exact dimensions.
                max_output_megapixels=max(settings.export_max_output_megapixels, 100_000.0),
                source_pixel_scale=scale,
            )
        except ResolutionPlanError as exc:
            raise UnprocessableEntityError(
                code=exc.code,
                message=exc.message,
            ) from exc
    return estimate_export_requirements(
        plan,
        plate_count=max(1, len(sep_set.plates)),
        export_format=export_format,
        include_psd_layered=include_psd_layered,
        include_psd_multichannel=include_psd_multichannel,
        include_tiff_screens=include_tiff_screens,
        include_png_plates=include_png_plates,
        max_output_megapixels=settings.export_max_output_megapixels,
        max_output_bytes=settings.export_max_output_bytes,
        worker_memory_mb=settings.export_worker_memory_mb,
        enable_psb=settings.export_enable_psb,
    )


def get_export_size_preview(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    export_format: ExportFormat = ExportFormat.PSD_LAYERED,
    source_dpi_override: float | None = None,
    include_psd_layered: bool = False,
    include_psd_multichannel: bool = False,
    include_tiff_screens: bool = False,
    include_png_plates: bool = False,
) -> ExportSizePreviewRead:
    """Return exact calculated dimensions and limits for Original, 300, 600, and 1200 dpi."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    revision = _get_scoped_revision(
        db, organization_id=tenant.organization.id, job_id=job.id, revision_id=revision_id
    )
    sep_set = max(revision.separation_sets, key=lambda s: s.created_at, default=None)
    if sep_set is None or sep_set.canvas_width <= 0 or sep_set.canvas_height <= 0:
        raise BadRequestError(
            code="REVISION_MISSING_SEPARATIONS",
            message="Revision has no generated separation plates to size.",
        )
    estimates: list[ExportSizeEstimateRead] = []
    for candidate_dpi in (None, 300.0, 600.0, 1200.0):
        est = _plan_and_estimate_export(
            revision=revision,
            sep_set=sep_set,
            settings=settings,
            export_format=export_format.value,
            include_psd_layered=include_psd_layered,
            include_psd_multichannel=include_psd_multichannel,
            include_tiff_screens=include_tiff_screens,
            include_png_plates=include_png_plates,
            output_dpi=candidate_dpi,
            source_dpi_override=source_dpi_override,
        )
        estimates.append(
            ExportSizeEstimateRead(
                output_dpi=candidate_dpi,
                native_resolution=(candidate_dpi is None),
                source_dpi_override=source_dpi_override,
                output_width=est.output_width,
                output_height=est.output_height,
                output_dpi_x=est.output_dpi_x,
                output_dpi_y=est.output_dpi_y,
                megapixels=est.megapixels,
                estimated_peak_ram_mb=est.estimated_peak_ram_mb,
                estimated_file_bytes=est.estimated_file_bytes,
                fits_psd_v1=est.fits_psd_v1,
                allowed=est.allowed,
                error_code=est.error_code,
                blocking_reason=est.blocking_reason,
                recommendation=est.recommendation,
            )
        )
    return ExportSizePreviewRead(
        revision_id=revision.id,
        plate_count=len(sep_set.plates),
        export_format=export_format,
        source_dpi_override=source_dpi_override,
        estimates=estimates,
    )


def _store_export_asset_from_bytes_streaming(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID | None,
    asset_type: AssetType,
    filename: str,
    mime_type: str,
    payload_bytes: bytes,
) -> ArtworkAsset:
    """Persist large exports via disk temp file + chunked commit so upload never duplicates RAM."""
    if len(payload_bytes) <= 8 * 1024 * 1024:
        return _store_export_asset(
            db,
            storage=storage,
            created_keys=created_keys,
            organization_id=organization_id,
            job_id=job_id,
            user_id=user_id,
            asset_type=asset_type,
            filename=filename,
            mime_type=mime_type,
            payload_bytes=payload_bytes,
        )
    asset_id = uuid.uuid4()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    key = build_private_storage_key(
        organization_id=organization_id,
        job_id=job_id,
        folder="derived",
        asset_uuid=asset_id,
        extension=ext,
    )
    fd, raw_name = tempfile.mkstemp(prefix="ts_exp_", suffix=f".{ext}")
    tmp_path = Path(raw_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload_bytes)
        with tmp_path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        byte_size = tmp_path.stat().st_size
        storage.commit_temp_file(tmp_path, key)
    finally:
        tmp_path.unlink(missing_ok=True)
    created_keys.append(key)
    asset = ArtworkAsset(
        id=asset_id,
        organization_id=organization_id,
        job_id=job_id,
        asset_type=asset_type,
        storage_backend=storage.backend_type,
        storage_key=key,
        original_filename=filename[:255],
        mime_type=mime_type,
        file_size_bytes=byte_size,
        checksum_sha256=digest,
        is_immutable=True,
        preview_status=PreviewStatus.NOT_APPLICABLE,
        is_active=True,
        created_by_id=user_id,
    )
    db.add(asset)
    db.flush()
    return asset


def _store_export_asset(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID | None,
    asset_type: AssetType,
    filename: str,
    mime_type: str,
    payload_bytes: bytes,
) -> ArtworkAsset:
    asset_id = uuid.uuid4()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    key = build_private_storage_key(
        organization_id=organization_id,
        job_id=job_id,
        folder="derived",
        asset_uuid=asset_id,
        extension=ext,
    )
    storage.put_bytes(key, payload_bytes)
    created_keys.append(key)
    asset = ArtworkAsset(
        id=asset_id,
        organization_id=organization_id,
        job_id=job_id,
        asset_type=asset_type,
        storage_backend=storage.backend_type,
        storage_key=key,
        original_filename=filename[:255],
        mime_type=mime_type,
        file_size_bytes=len(payload_bytes),
        checksum_sha256=hashlib.sha256(payload_bytes).hexdigest(),
        is_immutable=True,
        preview_status=PreviewStatus.NOT_APPLICABLE,
        is_active=True,
        created_by_id=user_id,
    )
    db.add(asset)
    db.flush()
    return asset


def _coerce_dpi(raw: Any) -> float | None:
    try:
        value = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and value > 0 else None


def _load_resampling_guide(
    storage: PrivateStorageBackend,
    src_asset: ArtworkAsset | None,
    *,
    canvas_width: int,
    canvas_height: int,
) -> NDArray[np.uint8] | None:
    """
    Decode the source artwork so resampled screen edges follow its anti-aliasing.

    Optional: any failure (missing file, other size, decode error) falls back to smooth
    label resampling without guidance.
    """
    if src_asset is None or not src_asset.storage_key:
        return None
    try:
        with storage.open_local_copy(src_asset.storage_key) as local_path:
            _w, _h, rgb, _alpha = load_normalized_srgb_from_file(
                local_path, error_context="export resampling"
            )
            if rgb.shape[:2] != (canvas_height, canvas_width):
                return None
            if detect_chroma_subsampling(local_path):
                rgb = restore_subsampled_chroma(rgb)
            return np.ascontiguousarray(rgb, dtype=np.uint8)
    except Exception:
        logger.warning(
            "Source artwork unavailable for guided export resampling; using smooth resampling.",
            exc_info=True,
        )
        return None


def _cleanup_created_keys(storage: PrivateStorageBackend, keys: list[str]) -> None:
    for key in keys:
        try:
            storage.delete_object(key)
        except Exception:
            logger.warning("Failed to clean up orphaned export storage key cleanly.", exc_info=True)


def execute_export_run(
    *,
    run_id: uuid.UUID,
    session_factory: sessionmaker[Session],
    settings: Settings,
    storage: PrivateStorageBackend,
) -> None:
    """Worker generating, validating, and privately storing Phase 11 deliverables cleanly."""
    created_keys: list[str] = []
    started_mono = time.monotonic()
    run_job_id: uuid.UUID | None = None
    with session_factory() as db:
        exp: Export | None = None
        run: ProcessingRun | None = None
        try:
            run = db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
            exp = db.scalar(select(Export).where(Export.processing_run_id == run_id))
            if run is None or exp is None or run.status == ProcessingStatus.CANCELLED:
                return
            run_job_id = exp.job_id

            run.status = ProcessingStatus.RUNNING
            run.started_at = run.started_at or utcnow()
            run.completed_at = None
            run.error_code = None
            run.error_message = None
            run.progress_percent = 15
            run.progress_stage = "loading_revision_plates"
            exp.status = ProcessingStatus.RUNNING
            db.commit()

            job = _get_scoped_job(db, organization_id=exp.organization_id, job_id=exp.job_id)
            revision = _get_scoped_revision(
                db,
                organization_id=exp.organization_id,
                job_id=job.id,
                revision_id=exp.revision_id,
            )
            sep_set = max(revision.separation_sets, key=lambda s: s.created_at, default=None)
            if sep_set is None or not sep_set.plates:
                raise SeparationEngineError(
                    code="REVISION_MISSING_SEPARATIONS",
                    message="Revision contains no plates for export.",
                )

            is_draft, has_unsaved = _compute_revision_draft_flags(revision, sep_set)
            if is_draft or has_unsaved:
                raise SeparationEngineError(
                    code="UNSAVED_WORKING_DRAFT",
                    message="Revision has unsaved edits and cannot be exported.",
                )

            ordered_plates = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
            plate_inputs: list[ExportPlateInput] = []
            for plate in ordered_plates:
                if plate.mask_asset_id is None:
                    raise SeparationEngineError(
                        code="PLATE_MASK_MISSING",
                        message=f"Plate '{plate.name}' mask asset is missing.",
                    )
                mask_asset = db.scalar(
                    select(ArtworkAsset).where(
                        ArtworkAsset.id == plate.mask_asset_id,
                        ArtworkAsset.organization_id == exp.organization_id,
                        ArtworkAsset.job_id == job.id,
                    )
                )
                if mask_asset is None:
                    raise SeparationEngineError(
                        code="PLATE_MASK_MISSING",
                        message=f"Plate '{plate.name}' storage reference missing.",
                    )
                mask_bytes = storage.read_bytes(mask_asset.storage_key)
                plate_inputs.append(
                    ExportPlateInput(
                        plate_id=str(plate.id),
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
                        mask_png_bytes=mask_bytes,
                    )
                )

            run.progress_percent = 50
            run.progress_stage = "rendering_and_verifying_deliverables"
            db.commit()

            cfg = dict(exp.settings_json or {})
            src_asset = revision.source_asset
            source_sha = revision.source_checksum_sha256 or (
                src_asset.checksum_sha256 if src_asset is not None else ""
            )
            project_name = (
                job.project.name if getattr(job, "project", None) else "Workspace Project"
            )
            raw_spot_mode = str(cfg.get("psd_spot_channel_mode", "multichannel"))
            spot_channel_mode: SpotChannelMode = (
                "rgb_plus_spot" if raw_spot_mode == "rgb_plus_spot" else "multichannel"
            )
            raw_tiff_comp = str(cfg.get("tiff_compression", "group4"))
            tiff_compression: TiffCompression = (
                "lzw"
                if raw_tiff_comp == "lzw"
                else ("none" if raw_tiff_comp == "none" else "group4")
            )
            raw_polarity = str(cfg.get("tiff_polarity", "ink_black"))
            tiff_polarity: TiffPolarity = (
                "ink_white" if raw_polarity == "ink_white" else "ink_black"
            )
            # A stored None means "native resolution"; exports created before output
            # resolution existed get the server default.
            output_dpi = _coerce_dpi(
                cfg["output_dpi"] if "output_dpi" in cfg else settings.export_default_output_dpi
            )
            source_dpi_override = _coerce_dpi(cfg.get("source_dpi_override"))
            guide_rgb = (
                _load_resampling_guide(
                    storage,
                    src_asset,
                    canvas_width=sep_set.canvas_width,
                    canvas_height=sep_set.canvas_height,
                )
                if output_dpi is not None
                else None
            )
            req_data = RevisionExportRequestData(
                job_id=str(job.id),
                project_name=project_name,
                job_name=job.name,
                revision_id=str(revision.id),
                revision_number=revision.revision_number,
                source_checksum_sha256=source_sha,
                preflight_report_id=(
                    str(exp.preflight_report_id) if exp.preflight_report_id else None
                ),
                canvas_width=sep_set.canvas_width,
                canvas_height=sep_set.canvas_height,
                origin_x=sep_set.origin_x,
                origin_y=sep_set.origin_y,
                dpi_x=src_asset.embedded_dpi_x if src_asset is not None else None,
                dpi_y=src_asset.embedded_dpi_y if src_asset is not None else None,
                algorithm_name=sep_set.algorithm_name,
                algorithm_version=sep_set.algorithm_version,
                processing_settings=dict(sep_set.settings_json or {}),
                plates=plate_inputs,
                export_format=exp.export_format.value,
                include_png_plates=bool(cfg.get("include_png_plates", True)),
                include_composite=bool(cfg.get("include_composite", True)),
                include_psd_layered=bool(cfg.get("include_psd_layered", False)),
                include_psd_multichannel=bool(cfg.get("include_psd_multichannel", False)),
                psd_include_background=bool(cfg.get("psd_include_background", False)),
                psd_spot_channels=bool(cfg.get("psd_spot_channels", False)),
                psd_spot_solidity=int(cfg.get("psd_spot_solidity", 85)),
                psd_spot_channel_mode=spot_channel_mode,
                psd_soft_layer_edges=bool(cfg.get("psd_soft_layer_edges", True)),
                include_tiff_screens=bool(cfg.get("include_tiff_screens", False)),
                tiff_compression=tiff_compression,
                tiff_polarity=tiff_polarity,
                trap_px=max(0, min(16, int(cfg.get("trap_px", 0) or 0))),
                include_json_manifest=bool(cfg.get("include_json_manifest", True)),
                include_csv_manifest=bool(cfg.get("include_csv_manifest", True)),
                include_zip_bundle=bool(cfg.get("include_zip_bundle", True)),
                enable_psd_export=settings.enable_psd_export,
                enable_psd_multichannel_export=settings.enable_psd_multichannel_export,
                enable_tiff_export=settings.enable_tiff_export,
                output_dpi=output_dpi,
                source_dpi_override=source_dpi_override,
                max_output_megapixels=settings.export_max_output_megapixels,
                guide_rgb=guide_rgb,
                source_pixel_scale=float(
                    working_scale(
                        sep_set.canvas_width,
                        sep_set.canvas_height,
                        src_asset.width if src_asset is not None else None,
                        src_asset.height if src_asset is not None else None,
                    )
                    or 1
                ),
            )

            # Real progress for long print-size exports: the engine's share of the work maps
            # onto 50..85 %, written at most every 2 s. Each write also refreshes the run's
            # updated_at, the heartbeat that tells a live export from an orphaned one.
            last_write = [0.0]

            def _on_progress(stage: str, fraction: float) -> None:
                now = time.monotonic()
                pct = 50 + int(round(fraction * 35))
                if now - last_write[0] < 2.0 and pct < 85:
                    return
                last_write[0] = now
                run.progress_percent = max(run.progress_percent or 0, min(85, pct))
                run.progress_stage = stage[:64]
                db.commit()

            bundle = build_validated_revision_export(req_data, progress=_on_progress)

            run.progress_percent = 85
            run.progress_stage = "storing_private_deliverables"
            db.commit()

            pkg_asset = _store_export_asset_from_bytes_streaming(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=exp.organization_id,
                job_id=job.id,
                user_id=exp.created_by_id,
                asset_type=AssetType.EXPORT_PACKAGE,
                filename=bundle.primary_filename,
                mime_type=bundle.primary_mime_type,
                payload_bytes=bundle.primary_bytes,
            )
            manifest_asset = _store_export_asset(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=exp.organization_id,
                job_id=job.id,
                user_id=exp.created_by_id,
                asset_type=AssetType.EXPORT_MANIFEST,
                filename=f"manifest_rev_{revision.revision_number}_{exp.id}.json",
                mime_type="application/json",
                payload_bytes=bundle.json_manifest_bytes,
            )

            now = utcnow()
            manifest_summary_payload: dict[str, Any] = {
                "revision_id": str(revision.id),
                "revision_number": revision.revision_number,
                "canvas": bundle.manifest_summary.get("canvas"),
                "plate_count": len(ordered_plates),
                "algorithm_version": bundle.algorithm_version,
                "disclaimer": bundle.manifest_summary.get("disclaimer"),
            }
            if bundle.manifest_summary.get("psd_spot_workflow") is not None:
                manifest_summary_payload["psd_spot_workflow"] = bundle.manifest_summary[
                    "psd_spot_workflow"
                ]

            cfg["deliverable"] = {
                "filename": bundle.primary_filename,
                "mime_type": bundle.primary_mime_type,
                "byte_size": len(bundle.primary_bytes),
                "checksum_sha256": bundle.primary_checksum_sha256,
                "deliverable_files_count": bundle.deliverable_files_count,
                "exported_at": bundle.exported_at_iso,
                "manifest_summary": manifest_summary_payload,
            }
            exp.settings_json = cfg
            exp.package_asset_id = pkg_asset.id
            exp.manifest_asset_id = manifest_asset.id
            exp.algorithm_version = bundle.algorithm_version
            exp.status = ProcessingStatus.SUCCEEDED
            exp.completed_at = now

            run.status = ProcessingStatus.SUCCEEDED
            run.progress_percent = 100
            run.progress_stage = "completed"
            run.completed_at = now
            db.commit()
        except Exception as exc:
            db.rollback()
            _cleanup_created_keys(storage, created_keys)
            if isinstance(exc, SeparationEngineError | AppError):
                err_code = exc.code
                err_msg = exc.message
            else:
                err_code = "EXPORT_BUILD_FAILED"
                err_msg = "Export packaging failed due to a server processing error."
                report_worker_exception(
                    exc=exc,
                    stage="export_build",
                    run_id=run_id,
                    settings=settings,
                    job_id=run_job_id,
                    error_code=err_code,
                    duration_ms=int((time.monotonic() - started_mono) * 1000),
                )
            logger.exception("Phase 11 export run %s failed (%s)", run_id, err_code)
            with session_factory() as err_db:
                err_run = err_db.scalar(select(ProcessingRun).where(ProcessingRun.id == run_id))
                err_exp = err_db.scalar(select(Export).where(Export.processing_run_id == run_id))
                now = utcnow()
                if err_run is not None:
                    err_run.status = ProcessingStatus.FAILED
                    err_run.error_code = err_code[:64]
                    err_run.error_message = err_msg[:1000]
                    err_run.progress_stage = "failed"
                    err_run.completed_at = now
                if err_exp is not None:
                    ecfg = dict(err_exp.settings_json or {})
                    ecfg["deliverable"] = {
                        "error_code": err_code[:64],
                        "error_message": err_msg[:1000],
                    }
                    err_exp.settings_json = ecfg
                    err_exp.status = ProcessingStatus.FAILED
                    err_exp.completed_at = now
                err_db.commit()
    trim_process_memory()


def _enqueue_export_record(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    job: Job,
    revision: Revision,
    report: PreflightReport,
    sep_set: SeparationSet,
    export_format: ExportFormat,
    warning_acknowledged: bool,
    export_settings: dict[str, Any],
    retry_count: int = 0,
    idempotency_key: str | None = None,
    extra_audit_meta: dict[str, Any] | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> ExportRead:
    run = ProcessingRun(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=revision.id,
        source_asset_id=revision.source_asset_id,
        task_type=ProcessingTaskType.BUILD_EXPORT,
        status=ProcessingStatus.QUEUED,
        algorithm_name=EXPORT_ENGINE_NAME,
        algorithm_version=EXPORT_ENGINE_VERSION,
        settings_json=export_settings,
        retry_count=retry_count,
        idempotency_key=idempotency_key,
        progress_percent=0,
        progress_stage="queued",
        created_by_id=tenant.auth.user.id,
    )
    db.add(run)
    db.flush()

    exp = Export(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=revision.id,
        preflight_report_id=report.id,
        processing_run_id=run.id,
        export_format=export_format,
        status=ProcessingStatus.QUEUED,
        algorithm_version=sep_set.algorithm_version,
        settings_json=export_settings,
        warning_acknowledged=warning_acknowledged,
        created_by_id=tenant.auth.user.id,
    )
    db.add(exp)
    db.flush()

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.EXPORT_CREATED,
        entity_type="export",
        entity_id=exp.id,
        metadata={
            "job_id": str(job.id),
            "revision_id": str(revision.id),
            "revision_number": revision.revision_number,
            "preflight_report_id": str(report.id),
            "export_format": export_format.value,
            **(extra_audit_meta or {}),
        },
    )
    db.commit()

    dispatcher.dispatch_export_run(
        background_tasks,
        execute_export_run,
        run_id=run.id,
        db_bind=db.get_bind(),
        settings=settings,
        storage=storage,
    )

    refreshed = db.scalar(
        select(Export)
        .options(
            selectinload(Export.processing_run),
            selectinload(Export.package_asset),
            selectinload(Export.revision),
        )
        .where(Export.id == exp.id)
    )
    assert refreshed is not None
    return _serialize_export(refreshed)


_IGNORED_FOR_DEDUPE = frozenset({"retry_count", "deliverable", "retry_of_export_id"})


def _same_export_settings(a: dict[str, Any] | None, b: dict[str, Any]) -> bool:
    """Whether two exports of one revision would produce the same files."""

    def strip(d: dict[str, Any] | None) -> dict[str, Any]:
        return {k: v for k, v in (d or {}).items() if k not in _IGNORED_FOR_DEDUPE}

    return strip(a) == strip(b)


def create_revision_export(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    job_id: uuid.UUID,
    payload: ExportCreate,
    background_tasks: BackgroundTasks | None = None,
) -> ExportRead:
    """Validate permissions, immutable revision, and preflight gate, then enqueue export."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    revision = _get_scoped_revision(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=payload.revision_id,
    )

    if payload.idempotency_key:
        existing_run = db.scalar(
            select(ProcessingRun).where(
                ProcessingRun.organization_id == tenant.organization.id,
                ProcessingRun.job_id == job.id,
                ProcessingRun.task_type == ProcessingTaskType.BUILD_EXPORT,
                ProcessingRun.idempotency_key == payload.idempotency_key,
            )
        )
        if existing_run is not None:
            existing_exp = db.scalar(
                select(Export)
                .options(
                    selectinload(Export.processing_run),
                    selectinload(Export.package_asset),
                    selectinload(Export.revision),
                )
                .where(Export.processing_run_id == existing_run.id)
            )
            if existing_exp is not None:
                return _serialize_export(existing_exp)

    sep_set, report = _validate_export_preconditions(
        db,
        organization_id=tenant.organization.id,
        job=job,
        revision=revision,
        export_format=payload.export_format,
        requested_report_id=payload.preflight_report_id,
        warning_acknowledged=payload.warning_acknowledged,
        settings=settings,
        include_psd_layered=payload.include_psd_layered,
        include_psd_multichannel=payload.include_psd_multichannel,
        include_tiff_screens=payload.include_tiff_screens,
    )

    export_settings: dict[str, Any] = {
        **dict(payload.settings_json or {}),
        "include_png_plates": payload.include_png_plates,
        "include_composite": payload.include_composite,
        "include_psd_layered": payload.include_psd_layered,
        "psd_include_background": payload.psd_include_background,
        "psd_spot_channels": payload.psd_spot_channels,
        "include_psd_multichannel": payload.include_psd_multichannel,
        "psd_spot_solidity": payload.psd_spot_solidity,
        "psd_spot_channel_mode": payload.psd_spot_channel_mode,
        "psd_soft_layer_edges": payload.psd_soft_layer_edges,
        "include_tiff_screens": payload.include_tiff_screens,
        "tiff_compression": payload.tiff_compression,
        "tiff_polarity": payload.tiff_polarity,
        "trap_px": payload.trap_px,
        "output_dpi": (
            None
            if payload.native_resolution
            else (payload.output_dpi or settings.export_default_output_dpi)
        ),
        "source_dpi_override": payload.source_dpi_override,
        "include_json_manifest": payload.include_json_manifest,
        "include_csv_manifest": payload.include_csv_manifest,
        "include_zip_bundle": payload.include_zip_bundle,
        "retry_count": 0,
    }

    # Pre-enqueue safety guard: fail cleanly with HTTP 422 before creating a DB job if the
    # requested DPI/format violates classic PSD limits (30,000 px / 2 GB) or worker RAM budget.
    resolved_dpi = _coerce_dpi(export_settings["output_dpi"])
    estimate = _plan_and_estimate_export(
        revision=revision,
        sep_set=sep_set,
        settings=settings,
        export_format=payload.export_format.value,
        include_psd_layered=payload.include_psd_layered,
        include_psd_multichannel=payload.include_psd_multichannel,
        include_tiff_screens=payload.include_tiff_screens,
        include_png_plates=payload.include_png_plates,
        output_dpi=resolved_dpi,
        source_dpi_override=payload.source_dpi_override,
    )
    if not estimate.allowed:
        msg = estimate.blocking_reason or "Requested export exceeds safe server limits."
        if estimate.recommendation:
            msg = f"{msg} {estimate.recommendation}"
        raise UnprocessableEntityError(
            code=estimate.error_code or "EXPORT_LIMIT_EXCEEDED",
            message=msg,
            details={
                "output_width": estimate.output_width,
                "output_height": estimate.output_height,
                "megapixels": estimate.megapixels,
                "estimated_peak_ram_mb": estimate.estimated_peak_ram_mb,
                "estimated_file_bytes": estimate.estimated_file_bytes,
                "fits_psd_v1": estimate.fits_psd_v1,
                "recommendation": estimate.recommendation,
            },
        )

    # The same file already being made (a double click, or a second tab): hand back that
    # export instead of rendering it twice. Lost runs are failed first, so they never block.
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=_export_stale_timeout(settings),
        job_id=job.id,
        task_type=ProcessingTaskType.BUILD_EXPORT,
    )
    in_flight = db.scalars(
        select(Export)
        .options(
            selectinload(Export.processing_run),
            selectinload(Export.package_asset),
            selectinload(Export.revision),
        )
        .where(
            Export.organization_id == tenant.organization.id,
            Export.job_id == job.id,
            Export.revision_id == revision.id,
            Export.export_format == payload.export_format,
            Export.status.in_([ProcessingStatus.QUEUED, ProcessingStatus.RUNNING]),
        )
        .order_by(Export.created_at.desc())
    ).all()
    for other in in_flight:
        if _same_export_settings(other.settings_json, export_settings):
            return _serialize_export(other)

    return _enqueue_export_record(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        job=job,
        revision=revision,
        report=report,
        sep_set=sep_set,
        export_format=payload.export_format,
        warning_acknowledged=payload.warning_acknowledged,
        export_settings=export_settings,
        retry_count=0,
        idempotency_key=payload.idempotency_key,
        background_tasks=background_tasks,
    )


def get_export_detail(
    db: Session,
    *,
    tenant: TenantContext,
    export_id: uuid.UUID,
    settings: Settings | None = None,
) -> ExportRead:
    """Return tenant-scoped Export status and deliverable metadata."""
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=_export_stale_timeout(settings),
        task_type=ProcessingTaskType.BUILD_EXPORT,
    )
    exp = db.scalar(
        select(Export)
        .options(
            selectinload(Export.processing_run),
            selectinload(Export.package_asset),
            selectinload(Export.revision),
        )
        .where(Export.id == export_id, Export.organization_id == tenant.organization.id)
    )
    if exp is None:
        raise NotFoundError(code="EXPORT_NOT_FOUND", message="Export record not found.")
    return _serialize_export(exp)


def retry_failed_export(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    dispatcher: TaskDispatcher,
    export_id: uuid.UUID,
    background_tasks: BackgroundTasks | None = None,
) -> ExportRead:
    """Retry a failed export safely by creating a new run/export record preserving prior history."""
    reconcile_stale_tasks(
        db,
        organization_id=tenant.organization.id,
        timeout_seconds=_export_stale_timeout(settings),
        task_type=ProcessingTaskType.BUILD_EXPORT,
    )
    failed_exp = db.scalar(
        select(Export)
        .options(selectinload(Export.processing_run))
        .where(Export.id == export_id, Export.organization_id == tenant.organization.id)
    )
    if failed_exp is None:
        raise NotFoundError(code="EXPORT_NOT_FOUND", message="Export record not found.")
    if failed_exp.status != ProcessingStatus.FAILED:
        raise ConflictError(
            code="EXPORT_NOT_RETRYABLE",
            message="Only failed exports can be retried.",
        )

    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=failed_exp.job_id)
    revision = _get_scoped_revision(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=failed_exp.revision_id,
    )
    prev_cfg = dict(failed_exp.settings_json or {})
    sep_set, report = _validate_export_preconditions(
        db,
        organization_id=tenant.organization.id,
        job=job,
        revision=revision,
        export_format=failed_exp.export_format,
        requested_report_id=failed_exp.preflight_report_id,
        warning_acknowledged=failed_exp.warning_acknowledged,
        settings=settings,
        include_psd_layered=bool(prev_cfg.get("include_psd_layered", False)),
    )

    next_retry = int(prev_cfg.get("retry_count", 0)) + 1
    retry_settings: dict[str, Any] = {
        **{k: v for k, v in prev_cfg.items() if k != "deliverable"},
        "retried_from_export_id": str(failed_exp.id),
        "retry_count": next_retry,
    }
    return _enqueue_export_record(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        job=job,
        revision=revision,
        report=report,
        sep_set=sep_set,
        export_format=failed_exp.export_format,
        warning_acknowledged=failed_exp.warning_acknowledged,
        export_settings=retry_settings,
        retry_count=next_retry,
        extra_audit_meta={
            "retried_from_export_id": str(failed_exp.id),
            "retry_count": next_retry,
        },
        background_tasks=background_tasks,
    )


def _require_ready_export_and_asset(
    db: Session,
    *,
    organization_id: uuid.UUID,
    export_id: uuid.UUID,
) -> tuple[Export, ArtworkAsset]:
    exp = db.scalar(
        select(Export)
        .options(selectinload(Export.package_asset))
        .where(Export.id == export_id, Export.organization_id == organization_id)
    )
    if exp is None:
        raise NotFoundError(code="EXPORT_NOT_FOUND", message="Export record not found.")
    if exp.status != ProcessingStatus.SUCCEEDED or exp.package_asset is None:
        raise ConflictError(
            code="EXPORT_NOT_READY",
            message=(
                "Export deliverables can only be downloaded after export completes successfully."
            ),
        )
    return exp, exp.package_asset


def issue_export_download_link(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    export_id: uuid.UUID,
) -> ExportDownloadLinkRead:
    """Issue a short-lived signed download URL scoped strictly to org, export, asset, and user."""
    exp, asset = _require_ready_export_and_asset(
        db, organization_id=tenant.organization.id, export_id=export_id
    )
    ttl = int(settings.export_download_ttl_seconds)
    token, exp_ts = create_signed_download_token(
        secret=settings.auth_secret.get_secret_value(),
        organization_id=str(tenant.organization.id),
        export_id=str(exp.id),
        asset_id=str(asset.id),
        user_id=str(tenant.auth.user.id),
        ttl_seconds=ttl,
    )
    download_url = (
        f"{settings.api_v1_prefix}/organizations/{tenant.organization.id}"
        f"/exports/{exp.id}/download?token={token}"
    )
    return ExportDownloadLinkRead(
        export_id=exp.id,
        download_url=download_url,
        filename=asset.original_filename,
        mime_type=asset.mime_type,
        file_size_bytes=asset.file_size_bytes,
        checksum_sha256=asset.checksum_sha256,
        expires_at=datetime.fromtimestamp(exp_ts, tz=UTC),
        expires_in_seconds=ttl,
    )


def resolve_authorized_export_download(
    db: Session,
    *,
    settings: Settings,
    storage: PrivateStorageBackend,
    organization_id: uuid.UUID,
    export_id: uuid.UUID,
    tenant: TenantContext | None,
    signed_token: str | None,
) -> tuple[Iterator[bytes], str, str, int]:
    """
    Validate authorized download (active EXPORT_DOWNLOAD session OR valid expiring signed token
    plus verified active membership) and stream deliverable privately with audit trail.
    """
    exp, asset = _require_ready_export_and_asset(
        db, organization_id=organization_id, export_id=export_id
    )
    if asset.organization_id != organization_id or asset.job_id != exp.job_id:
        raise ForbiddenError(
            code="DOWNLOAD_FORBIDDEN",
            message="Export deliverable asset does not match target workspace.",
        )
    actor_user_id: uuid.UUID | None = None

    def _audit_denied_download(reason: str, denied_user_id: uuid.UUID | None = None) -> None:
        record_audit_event(
            db,
            organization_id=organization_id,
            actor_user_id=denied_user_id,
            actor_type=AuditActorType.USER if denied_user_id else AuditActorType.SYSTEM,
            action=AuditAction.SECURITY_EVENT,
            outcome=AuditOutcome.DENIED,
            entity_type="export",
            entity_id=exp.id,
            metadata={"event": "export_download_denied", "reason": reason},
        )
        db.commit()

    if signed_token is not None:
        token_user_id = verify_signed_download_token(
            signed_token,
            secret=settings.auth_secret.get_secret_value(),
            expected_organization_id=str(organization_id),
            expected_export_id=str(exp.id),
            expected_asset_id=str(asset.id),
        )
        if token_user_id is None:
            _audit_denied_download("invalid_or_expired_token")
            raise UnauthorizedError(
                code="DOWNLOAD_TOKEN_INVALID_OR_EXPIRED",
                message="Download link is invalid or has expired.",
            )
        try:
            actor_user_id = uuid.UUID(token_user_id)
        except ValueError as exc:
            _audit_denied_download("malformed_token_subject")
            raise UnauthorizedError(
                code="DOWNLOAD_TOKEN_INVALID_OR_EXPIRED",
                message="Download link is invalid or has expired.",
            ) from exc

        user = db.get(User, actor_user_id)
        membership = db.scalar(
            select(OrganizationMembership)
            .join(Organization, OrganizationMembership.organization_id == Organization.id)
            .where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == actor_user_id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
                Organization.status == OrganizationStatus.ACTIVE,
            )
            .options(selectinload(OrganizationMembership.role).selectinload(Role.permissions))
        )
        if user is None or not user.is_active or membership is None:
            _audit_denied_download("inactive_or_revoked_membership", actor_user_id)
            raise ForbiddenError(
                code="DOWNLOAD_FORBIDDEN",
                message="Organization membership no longer permits export download.",
            )
        role_perms = frozenset(p.permission for p in membership.role.permissions)
        if not role_perms:
            role_perms = frozenset(ROLE_PERMISSION_MATRIX.get(membership.role.key, ()))
        if PermissionCode.EXPORT_DOWNLOAD not in role_perms:
            _audit_denied_download("missing_export_download_permission", actor_user_id)
            raise ForbiddenError(
                code="DOWNLOAD_FORBIDDEN",
                message="Your role is not permitted to download export packages.",
            )
    elif tenant is not None:
        if PermissionCode.EXPORT_DOWNLOAD not in tenant.permissions:
            _audit_denied_download("missing_export_download_permission", tenant.auth.user.id)
            raise ForbiddenError(
                code="DOWNLOAD_FORBIDDEN",
                message="Your role is not permitted to download export packages.",
            )
        actor_user_id = tenant.auth.user.id
    else:
        raise UnauthorizedError(
            code="UNAUTHORIZED",
            message="Authentication or valid signed download link is required.",
        )

    # Opened before the success is recorded: a lost file is a 404, not a logged download.
    chunks = storage.iter_chunks(asset.storage_key)
    record_audit_event(
        db,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        actor_type=AuditActorType.USER,
        action=AuditAction.EXPORT_DOWNLOADED,
        outcome=AuditOutcome.SUCCESS,
        entity_type="export",
        entity_id=exp.id,
        metadata={
            "job_id": str(exp.job_id),
            "revision_id": str(exp.revision_id),
            "package_asset_id": str(asset.id),
            "via_signed_token": signed_token is not None,
        },
    )
    db.commit()

    safe_filename = asset.original_filename.replace('"', "").replace("\r", "").replace("\n", "")
    return chunks, asset.mime_type, safe_filename, asset.file_size_bytes
