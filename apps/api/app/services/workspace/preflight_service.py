"""Domain services for revision preflight validation (`SRS FR-PF-001..010`)."""

import uuid
from typing import Any

from engines.separation.preflight import (
    PreflightEvaluationInput,
    PreflightPaletteEntryInput,
    PreflightPlateInput,
    evaluate_revision_preflight,
)
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import AssetType, AuditAction, PreflightStatus
from app.core.errors import NotFoundError
from app.models.processing import Palette, Revision
from app.models.quality import PreflightReport
from app.models.separation import SeparationSet
from app.models.workspace import ArtworkAsset, Job
from app.schemas.quality import PreflightCheckItem, PreflightReportRead, PreflightRunRequest
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend


def _get_scoped_job(db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.organization_id == organization_id))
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
        raise NotFoundError(code="REVISION_NOT_FOUND", message="Job revision not found.")
    return rev


def serialize_preflight_report(report: PreflightReport) -> PreflightReportRead:
    """Serialize a stored PreflightReport row into a non-leaky schema."""
    raw_json = dict(report.checks_json or {})
    raw_items = raw_json.get("checks", [])
    parsed_items: list[PreflightCheckItem] = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            raw_pid = entry.get("plate_id")
            parsed_pid = uuid.UUID(str(raw_pid)) if raw_pid else None
            parsed_items.append(
                PreflightCheckItem(
                    check_id=str(entry.get("check_id", "PF-CHECK")),
                    status=PreflightStatus(str(entry.get("status", "pass"))),
                    message=str(entry.get("message", "")),
                    plate_id=parsed_pid,
                    affected_asset=(
                        str(entry["affected_asset"])
                        if entry.get("affected_asset") is not None
                        else None
                    ),
                    recommended_action=(
                        str(entry["recommended_action"])
                        if entry.get("recommended_action") is not None
                        else None
                    ),
                    blocks_export=bool(entry.get("blocks_export", False)),
                )
            )
    rev_num = report.revision.revision_number if getattr(report, "revision", None) else None
    if rev_num is None and isinstance(raw_json.get("summary"), dict):
        raw_num = raw_json["summary"].get("revision_number")
        rev_num = int(raw_num) if raw_num is not None else None

    return PreflightReportRead(
        id=report.id,
        organization_id=report.organization_id,
        job_id=report.job_id,
        revision_id=report.revision_id,
        revision_number=rev_num,
        processing_run_id=report.processing_run_id,
        overall_status=report.overall_status,
        error_count=report.error_count,
        warning_count=report.warning_count,
        has_blocking_errors=report.has_blocking_errors,
        checks_json=raw_json,
        checks=parsed_items,
        disclaimer=str(
            raw_json.get(
                "disclaimer",
                "Generic structural preflight checks only; not press-quality certification.",
            )
        ),
        report_asset_id=report.report_asset_id,
        created_by_id=report.created_by_id,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


def _read_mask_bytes_safe(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    asset_id: uuid.UUID | None,
) -> bytes | None:
    if asset_id is None:
        return None
    asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == asset_id,
            ArtworkAsset.organization_id == organization_id,
            ArtworkAsset.job_id == job_id,
        )
    )
    if asset is None:
        return None
    try:
        return storage.read_bytes(asset.storage_key)
    except Exception:
        return None


def run_revision_preflight(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    payload: PreflightRunRequest | None = None,
) -> PreflightReportRead:
    """
    Evaluate all SRS structural preflight rules for the specified revision and persist an
    immutable PreflightReport snapshot tied strictly to that revision (`FR-PF-008`).
    """
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    revision = _get_scoped_revision(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=revision_id,
    )

    sep_set = max(
        revision.separation_sets,
        key=lambda s: s.created_at,
        default=None,
    )
    cfg = dict(sep_set.settings_json or {}) if sep_set is not None else {}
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

    source_asset: ArtworkAsset | None = revision.source_asset
    if source_asset is None and job.source_asset_id is not None:
        source_asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.id == job.source_asset_id,
                ArtworkAsset.organization_id == tenant.organization.id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
            )
        )

    palette_entries_in: list[PreflightPaletteEntryInput] = []
    if sep_set is not None and sep_set.palette_id is not None:
        palette = db.scalar(
            select(Palette)
            .options(selectinload(Palette.entries))
            .where(
                Palette.id == sep_set.palette_id,
                Palette.organization_id == tenant.organization.id,
                Palette.job_id == job.id,
            )
        )
        if palette is not None:
            palette_entries_in = [
                PreflightPaletteEntryInput(
                    entry_id=str(e.id),
                    display_name=e.display_name,
                    hex_value=e.hex_value,
                    is_selected=e.is_selected,
                )
                for e in sorted(palette.entries, key=lambda item: item.sort_order)
            ]

    plate_inputs: list[PreflightPlateInput] = []
    if sep_set is not None:
        for plate in sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at)):
            mask_bytes = _read_mask_bytes_safe(
                db,
                storage=storage,
                organization_id=tenant.organization.id,
                job_id=job.id,
                asset_id=plate.mask_asset_id,
            )
            plate_inputs.append(
                PreflightPlateInput(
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
                    palette_entry_id=str(plate.palette_entry_id)
                    if plate.palette_entry_id
                    else None,
                )
            )

    configured_target_dpi = (
        payload.target_dpi
        if payload is not None and payload.target_dpi is not None
        else settings.preflight_target_dpi
    )

    eval_result = evaluate_revision_preflight(
        PreflightEvaluationInput(
            job_id=str(job.id),
            revision_id=str(revision.id),
            revision_number=revision.revision_number,
            revision_status=revision.status.value,
            is_working_draft=is_working_draft,
            has_unsaved_edits=has_unsaved,
            source_present=source_asset is not None,
            source_format=source_asset.mime_type if source_asset is not None else None,
            source_width=source_asset.width if source_asset is not None else None,
            source_height=source_asset.height if source_asset is not None else None,
            source_checksum_sha256=revision.source_checksum_sha256
            or (source_asset.checksum_sha256 if source_asset is not None else None),
            embedded_dpi_x=source_asset.embedded_dpi_x if source_asset is not None else None,
            embedded_dpi_y=source_asset.embedded_dpi_y if source_asset is not None else None,
            separation_set_id=str(sep_set.id) if sep_set is not None else None,
            canvas_width=sep_set.canvas_width if sep_set is not None else None,
            canvas_height=sep_set.canvas_height if sep_set is not None else None,
            origin_x=sep_set.origin_x if sep_set is not None else None,
            origin_y=sep_set.origin_y if sep_set is not None else None,
            algorithm_version=revision.algorithm_version
            or (sep_set.algorithm_version if sep_set is not None else None),
            plates=plate_inputs,
            palette_entries=palette_entries_in,
            target_dpi=configured_target_dpi,
            strict_dpi_blocking=settings.preflight_strict_dpi_blocking,
            mask_representation=(
                "grayscale"
                if (sep_set is not None and sep_set.mask_representation.value == "grayscale")
                else "binary"
            ),
            check_repeat_seams=(
                payload.check_repeat_seams
                if payload is not None and payload.check_repeat_seams is not None
                else settings.preflight_check_repeat_seams
            ),
            screen_circumference_mm=(
                payload.screen_circumference_mm
                if payload is not None and payload.screen_circumference_mm is not None
                else settings.preflight_screen_circumference_mm
            ),
        )
    )

    checks_payload: dict[str, Any] = {
        "algorithm_name": eval_result.algorithm_name,
        "algorithm_version": eval_result.algorithm_version,
        "disclaimer": eval_result.disclaimer,
        "summary": eval_result.summary_json,
        "separation_set_updated_at": sep_set.updated_at.isoformat() if sep_set else None,
        "checks": [
            {
                "check_id": item.check_id,
                "status": item.severity,
                "message": item.message,
                "plate_id": item.plate_id,
                "affected_asset": item.affected_asset,
                "recommended_action": item.suggested_action,
                "blocks_export": item.blocks_export,
            }
            for item in eval_result.checks
        ],
    }

    report = PreflightReport(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=revision.id,
        overall_status=PreflightStatus(eval_result.overall_status),
        error_count=eval_result.error_count,
        warning_count=eval_result.warning_count,
        has_blocking_errors=eval_result.has_blocking_errors,
        checks_json=checks_payload,
        created_by_id=tenant.auth.user.id,
    )
    db.add(report)
    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PREFLIGHT_RUN,
        entity_type="preflight_report",
        entity_id=report.id,
        metadata={
            "project_id": str(job.project_id),
            "job_id": str(job.id),
            "job_name": job.name,
            "revision_id": str(revision.id),
            "revision_number": revision.revision_number,
            "overall_status": eval_result.overall_status,
            "error_count": eval_result.error_count,
            "warning_count": eval_result.warning_count,
        },
    )
    db.commit()
    db.refresh(report)
    return serialize_preflight_report(report)


def list_job_preflight_reports(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    revision_id: uuid.UUID | None = None,
) -> list[PreflightReportRead]:
    """List saved preflight reports for a scoped job (optionally filtered to one revision)."""
    _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    stmt = (
        select(PreflightReport)
        .options(selectinload(PreflightReport.revision))
        .where(
            PreflightReport.organization_id == tenant.organization.id,
            PreflightReport.job_id == job_id,
        )
        .order_by(PreflightReport.created_at.desc())
    )
    if revision_id is not None:
        stmt = stmt.where(PreflightReport.revision_id == revision_id)
    reports = db.scalars(stmt).all()
    return [serialize_preflight_report(r) for r in reports]


def get_preflight_report(
    db: Session,
    *,
    tenant: TenantContext,
    report_id: uuid.UUID,
) -> PreflightReportRead:
    """Return one tenant-scoped PreflightReport record."""
    report = db.scalar(
        select(PreflightReport)
        .options(selectinload(PreflightReport.revision))
        .where(
            PreflightReport.id == report_id,
            PreflightReport.organization_id == tenant.organization.id,
        )
    )
    if report is None:
        raise NotFoundError(
            code="PREFLIGHT_REPORT_NOT_FOUND",
            message="Preflight report not found.",
        )
    return serialize_preflight_report(report)
