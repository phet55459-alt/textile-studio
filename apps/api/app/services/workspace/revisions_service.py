"""Domain services for Phase 12 revision lifecycle, history, detail & restoration."""

import hashlib
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import TenantContext
from app.core.enums import (
    AssetType,
    AuditAction,
    JobStatus,
    PreviewStatus,
    ProjectStatus,
    RevisionStatus,
)
from app.core.errors import ConflictError, NotFoundError
from app.models.audit import AuditEvent
from app.models.processing import Palette, PaletteEntry, Revision
from app.models.quality import Export, PreflightReport
from app.models.separation import EditOperation, Plate, SeparationSet
from app.models.workspace import ArtworkAsset, Job
from app.schemas.revision import (
    JobRevisionsStateRead,
    RevisionDetailRead,
    RevisionHistoryItemRead,
    RevisionPaletteSummaryRead,
    RevisionRestoreRequest,
    RevisionRestoreResponse,
)
from app.schemas.separation import EditOperationRead, PlateRead
from app.schemas.workspace import ActivityEventRead, ArtworkAssetRead, UserSummaryRead
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend, build_private_storage_key
from app.services.workspace.export_service import _serialize_export
from app.services.workspace.preflight_service import serialize_preflight_report


def allocate_next_revision(
    db: Session,
    *,
    job: Job,
    actor_user_id: uuid.UUID | None,
    change_type: str,
    change_summary: str,
    source_asset_id: uuid.UUID | None = None,
    source_checksum_sha256: str | None = None,
    parent_revision_id: uuid.UUID | None = None,
    algorithm_name: str | None = None,
    algorithm_version: str | None = None,
    settings_json: dict[str, Any] | None = None,
    notes: str | None = None,
    update_current: bool = True,
) -> Revision:
    """
    Append an immutable-sequence Revision (`max(revision_number) + 1`) cleanly without mutating
    prior versions (`SRS FR-REV-001/003`). Caller commits transaction.
    """
    max_num = (
        db.scalar(select(func.max(Revision.revision_number)).where(Revision.job_id == job.id))
        or 0
    )
    resolved_parent = (
        parent_revision_id if parent_revision_id is not None else job.current_revision_id
    )
    merged_settings: dict[str, Any] = {
        **dict(settings_json or {}),
        "change_type": change_type,
        "change_summary": change_summary[:500],
    }
    rev = Revision(
        id=uuid.uuid4(),
        organization_id=job.organization_id,
        job_id=job.id,
        revision_number=int(max_num) + 1,
        parent_revision_id=resolved_parent,
        source_asset_id=source_asset_id,
        source_checksum_sha256=source_checksum_sha256,
        status=RevisionStatus.DRAFT,
        algorithm_name=algorithm_name,
        algorithm_version=algorithm_version,
        settings_json=merged_settings,
        notes=notes,
        created_by_id=actor_user_id,
    )
    db.add(rev)
    db.flush()
    if update_current:
        job.current_revision_id = rev.id
    return rev


def _compute_sep_draft_flags(
    rev: Revision, sep_set: SeparationSet | None
) -> tuple[bool, bool]:
    if sep_set is None:
        return False, False
    cfg = dict(sep_set.settings_json or {})
    is_working_draft = bool(cfg.get("is_working_draft", False))
    ops = sorted(rev.edit_operations, key=lambda op: op.sequence_number)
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


def _derive_change_type_and_summary(
    rev: Revision,
    *,
    sep_set: SeparationSet | None,
    is_working_draft: bool,
) -> tuple[str, str]:
    cfg = dict(rev.settings_json or {})
    raw_type = cfg.get("change_type")
    raw_summary = cfg.get("change_summary")
    if isinstance(raw_type, str) and raw_type.strip() and isinstance(raw_summary, str):
        return raw_type.strip(), raw_summary.strip()

    if is_working_draft:
        return "edit_draft", f"Working edit draft (Rev #{rev.revision_number})"

    if sep_set is not None:
        sep_cfg = dict(sep_set.settings_json or {})
        origin = str(sep_cfg.get("origin", ""))
        if origin == "restored_revision":
            src_num = sep_cfg.get("restored_from_revision_number", "?")
            return "revision_restored", f"Restored from Rev #{src_num}"
        if origin == "edited_revision" or rev.edit_operations:
            active_cnt = len([o for o in rev.edit_operations if not o.is_undone])
            return (
                "plate_edits_saved",
                f"Saved plate edits ({active_cnt} operation{'s' if active_cnt == 1 else 's'})",
            )
        plate_cnt = len(sep_set.plates)
        return "separation_generated", f"Generated {plate_cnt} separation plates"

    if rev.source_asset_id is not None:
        fname = rev.source_asset.original_filename if rev.source_asset is not None else "artwork"
        return "artwork_uploaded", f"Attached source artwork '{fname}'"

    if rev.revision_number == 1:
        return "job_created", "Initial job revision created"

    if isinstance(rev.notes, str) and rev.notes.strip():
        return "revision_saved", rev.notes.strip()[:160]

    return "revision_updated", f"Saved revision #{rev.revision_number}"


def _serialize_user_summary(user: Any) -> UserSummaryRead | None:
    if user is None:
        return None
    return UserSummaryRead(id=user.id, full_name=user.full_name, email=user.email)


def _get_scoped_job(db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalar(
        select(Job)
        .options(selectinload(Job.project))
        .where(Job.id == job_id, Job.organization_id == organization_id)
    )
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job not found.")
    return job


def _load_ordered_revisions(
    db: Session, *, organization_id: uuid.UUID, job_id: uuid.UUID
) -> list[Revision]:
    return list(
        db.scalars(
            select(Revision)
            .options(
                selectinload(Revision.created_by),
                selectinload(Revision.approved_by),
                selectinload(Revision.source_asset),
                selectinload(Revision.separation_sets).selectinload(SeparationSet.plates),
                selectinload(Revision.edit_operations).selectinload(EditOperation.created_by),
                selectinload(Revision.preflight_reports).selectinload(PreflightReport.revision),
                selectinload(Revision.exports).selectinload(Export.processing_run),
                selectinload(Revision.exports).selectinload(Export.package_asset),
                selectinload(Revision.exports).selectinload(Export.revision),
            )
            .execution_options(populate_existing=True)
            .where(Revision.organization_id == organization_id, Revision.job_id == job_id)
            .order_by(Revision.revision_number.desc())
        ).all()
    )


def _serialize_revision_item(
    rev: Revision,
    *,
    job: Job,
    latest_saved_rev_id: uuid.UUID | None,
    palette_id_by_rev: dict[uuid.UUID, uuid.UUID],
) -> RevisionHistoryItemRead:
    sep_set = max(rev.separation_sets, key=lambda s: s.created_at, default=None)
    is_working_draft, has_unsaved = _compute_sep_draft_flags(rev, sep_set)
    change_type, change_summary = _derive_change_type_and_summary(
        rev, sep_set=sep_set, is_working_draft=is_working_draft
    )
    sorted_pf = sorted(rev.preflight_reports, key=lambda r: r.created_at, reverse=True)
    sorted_exp = sorted(rev.exports, key=lambda e: e.created_at, reverse=True)
    raw_pal = (rev.settings_json or {}).get("palette_id")
    palette_uuid = (
        uuid.UUID(str(raw_pal))
        if raw_pal
        else (
            sep_set.palette_id
            if sep_set and sep_set.palette_id
            else palette_id_by_rev.get(rev.id)
        )
    )
    job_allows_restore = (
        job.status != JobStatus.ARCHIVED
        and (job.project is None or job.project.status != ProjectStatus.ARCHIVED)
    )

    return RevisionHistoryItemRead(
        id=rev.id,
        organization_id=rev.organization_id,
        job_id=rev.job_id,
        revision_number=rev.revision_number,
        parent_revision_id=rev.parent_revision_id,
        source_asset_id=rev.source_asset_id,
        source_filename=(
            rev.source_asset.original_filename if rev.source_asset is not None else None
        ),
        source_checksum_sha256=rev.source_checksum_sha256,
        palette_id=palette_uuid,
        separation_set_id=sep_set.id if sep_set is not None else None,
        status=rev.status,
        algorithm_name=rev.algorithm_name
        or (sep_set.algorithm_name if sep_set is not None else None),
        algorithm_version=rev.algorithm_version
        or (sep_set.algorithm_version if sep_set is not None else None),
        settings_json=dict(rev.settings_json or {}),
        change_type=change_type,
        change_summary=change_summary,
        notes=rev.notes,
        is_locked=rev.is_locked,
        is_current=(rev.id == job.current_revision_id),
        is_latest=(rev.id == latest_saved_rev_id),
        is_working_draft=is_working_draft,
        has_unsaved_edits=has_unsaved,
        can_restore=bool(job_allows_restore and not is_working_draft),
        created_by=_serialize_user_summary(rev.created_by),
        approved_by=_serialize_user_summary(rev.approved_by),
        approved_at=rev.approved_at,
        plate_count=len(sep_set.plates) if sep_set is not None else 0,
        edit_operation_count=len([op for op in rev.edit_operations if not op.is_undone]),
        preflight_count=len(sorted_pf),
        latest_preflight_status=sorted_pf[0].overall_status if sorted_pf else None,
        export_count=len(sorted_exp),
        latest_export_format=sorted_exp[0].export_format if sorted_exp else None,
        latest_export_status=sorted_exp[0].status if sorted_exp else None,
        created_at=rev.created_at,
        updated_at=rev.updated_at,
    )


def list_job_revisions(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
) -> JobRevisionsStateRead:
    """Return all revisions for a job in deterministic descending order (`FR-REV-004`)."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    revs = _load_ordered_revisions(db, organization_id=tenant.organization.id, job_id=job.id)
    palettes = db.scalars(
        select(Palette).where(
            Palette.organization_id == tenant.organization.id,
            Palette.job_id == job.id,
            Palette.revision_id.is_not(None),
        )
    ).all()
    palette_id_by_rev: dict[uuid.UUID, uuid.UUID] = {
        pal.revision_id: pal.id for pal in palettes if pal.revision_id is not None
    }

    latest_saved = next(
        (
            r
            for r in revs
            if not _compute_sep_draft_flags(
                r, max(r.separation_sets, key=lambda s: s.created_at, default=None)
            )[0]
        ),
        None,
    )
    has_draft = any(
        _compute_sep_draft_flags(
            r, max(r.separation_sets, key=lambda s: s.created_at, default=None)
        )[0]
        for r in revs
    )
    items = [
        _serialize_revision_item(
            rev,
            job=job,
            latest_saved_rev_id=latest_saved.id if latest_saved is not None else None,
            palette_id_by_rev=palette_id_by_rev,
        )
        for rev in revs
    ]
    return JobRevisionsStateRead(
        job_id=job.id,
        current_revision_id=job.current_revision_id,
        latest_revision_id=latest_saved.id if latest_saved is not None else None,
        has_working_draft=has_draft,
        revisions=items,
    )


def get_revision_detail(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> RevisionDetailRead:
    """Return full provenance, source, palette, plates, edits, preflights & exports."""
    state = list_job_revisions(db, tenant=tenant, job_id=job_id)
    summary_item = next((item for item in state.revisions if item.id == revision_id), None)
    if summary_item is None:
        raise NotFoundError(code="REVISION_NOT_FOUND", message="Job revision not found.")

    rev = db.scalar(
        select(Revision)
        .options(
            selectinload(Revision.source_asset),
            selectinload(Revision.separation_sets).selectinload(SeparationSet.plates),
            selectinload(Revision.edit_operations),
            selectinload(Revision.preflight_reports).selectinload(PreflightReport.revision),
            selectinload(Revision.exports).selectinload(Export.processing_run),
            selectinload(Revision.exports).selectinload(Export.package_asset),
            selectinload(Revision.exports).selectinload(Export.revision),
        )
        .where(
            Revision.id == revision_id,
            Revision.organization_id == tenant.organization.id,
            Revision.job_id == job_id,
        )
    )
    assert rev is not None

    sep_set = max(rev.separation_sets, key=lambda s: s.created_at, default=None)
    ordered_plates = (
        sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
        if sep_set is not None
        else []
    )
    palette_summary: RevisionPaletteSummaryRead | None = None
    if summary_item.palette_id is not None:
        palette = db.scalar(
            select(Palette)
            .options(selectinload(Palette.entries))
            .where(
                Palette.id == summary_item.palette_id,
                Palette.organization_id == tenant.organization.id,
            )
        )
        if palette is not None:
            palette_summary = RevisionPaletteSummaryRead(
                id=palette.id,
                name=palette.name,
                analysis_mode=palette.analysis_mode.value,
                is_confirmed=palette.is_confirmed,
                colour_count=len([e for e in palette.entries if e.is_selected]),
                algorithm_version=palette.algorithm_version,
            )

    ordered_ops = sorted(rev.edit_operations, key=lambda op: op.sequence_number)
    sorted_pf = sorted(rev.preflight_reports, key=lambda r: r.created_at, reverse=True)
    sorted_exp = sorted(rev.exports, key=lambda e: e.created_at, reverse=True)

    rev_id_str = str(rev.id)
    all_job_events = db.scalars(
        select(AuditEvent)
        .options(selectinload(AuditEvent.actor_user))
        .where(AuditEvent.organization_id == tenant.organization.id)
        .order_by(AuditEvent.created_at.desc())
        .limit(120)
    ).all()
    matching_events: list[ActivityEventRead] = []
    for ev in all_job_events:
        meta = dict(ev.metadata_json or {})
        if ev.entity_id == rev.id or str(meta.get("revision_id", "")) == rev_id_str:
            matching_events.append(
                ActivityEventRead(
                    id=ev.id,
                    organization_id=ev.organization_id,
                    actor_user_id=ev.actor_user_id,
                    actor_name=ev.actor_user.full_name if ev.actor_user else None,
                    actor_email=ev.actor_user.email if ev.actor_user else None,
                    actor_type=ev.actor_type.value,
                    action=ev.action.value,
                    outcome=ev.outcome.value,
                    entity_type=ev.entity_type,
                    entity_id=ev.entity_id,
                    metadata_json=meta,
                    created_at=ev.created_at,
                )
            )

    return RevisionDetailRead(
        revision=summary_item,
        source_asset=(
            ArtworkAssetRead.model_validate(rev.source_asset)
            if rev.source_asset is not None
            else None
        ),
        palette=palette_summary,
        separation_set_id=sep_set.id if sep_set is not None else None,
        canvas_width=sep_set.canvas_width if sep_set is not None else None,
        canvas_height=sep_set.canvas_height if sep_set is not None else None,
        plates=[
            PlateRead(
                id=p.id,
                organization_id=p.organization_id,
                separation_set_id=p.separation_set_id,
                palette_entry_id=p.palette_entry_id,
                mask_asset_id=p.mask_asset_id,
                name=p.name,
                colour_hex=p.colour_hex,
                rgb_r=p.rgb_r,
                rgb_g=p.rgb_g,
                rgb_b=p.rgb_b,
                canvas_width=p.canvas_width,
                canvas_height=p.canvas_height,
                origin_x=p.origin_x,
                origin_y=p.origin_y,
                is_visible=p.is_visible,
                sort_order=p.sort_order,
                swatch_metadata_json=dict(p.swatch_metadata_json or {}),
                created_at=p.created_at,
                updated_at=p.updated_at,
            )
            for p in ordered_plates
        ],
        edit_operations=[EditOperationRead.model_validate(op) for op in ordered_ops],
        preflight_reports=[serialize_preflight_report(r) for r in sorted_pf],
        exports=[_serialize_export(e) for e in sorted_exp],
        activity_events=matching_events,
    )


def _clone_private_png_asset(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    source_asset_id: uuid.UUID | None,
    asset_type: AssetType,
    filename: str,
    width: int,
    height: int,
    colour_mode: str,
    has_alpha: bool,
) -> uuid.UUID | None:
    if source_asset_id is None:
        return None
    src_asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == source_asset_id,
            ArtworkAsset.organization_id == organization_id,
            ArtworkAsset.job_id == job_id,
        )
    )
    if src_asset is None:
        return None

    payload_bytes = storage.read_bytes(src_asset.storage_key)
    new_id = uuid.uuid4()
    new_key = build_private_storage_key(
        organization_id=organization_id,
        job_id=job_id,
        folder="derived",
        asset_uuid=new_id,
        extension="png",
    )
    storage.put_bytes(new_key, payload_bytes)
    created_keys.append(new_key)

    cloned = ArtworkAsset(
        id=new_id,
        organization_id=organization_id,
        job_id=job_id,
        asset_type=asset_type,
        storage_backend=storage.backend_type,
        storage_key=new_key,
        original_filename=filename[:255],
        mime_type="image/png",
        file_size_bytes=len(payload_bytes),
        width=width,
        height=height,
        colour_mode=colour_mode,
        has_alpha=has_alpha,
        checksum_sha256=hashlib.sha256(payload_bytes).hexdigest(),
        is_immutable=(asset_type == AssetType.PLATE_MASK),
        preview_status=PreviewStatus.NOT_APPLICABLE,
        is_active=True,
        created_by_id=user_id,
    )
    db.add(cloned)
    db.flush()
    return cloned.id


def _cleanup_created_keys(storage: PrivateStorageBackend, keys: list[str]) -> None:
    for key in keys:
        try:
            storage.delete_object(key)
        except Exception:
            pass


def restore_job_revision(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    payload: RevisionRestoreRequest | None = None,
) -> RevisionRestoreResponse:
    """
    Non-destructively restore a saved historical revision by creating a brand-new sequential
    Revision (`max + 1`) and preserving prior & subsequent versions intact (`FR-REV-004..006`).
    """
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    if job.project is not None and job.project.status == ProjectStatus.ARCHIVED:
        raise ConflictError(
            code="PROJECT_ARCHIVED",
            message="Restore the parent project before restoring a job revision.",
        )
    if job.status == JobStatus.ARCHIVED:
        raise ConflictError(
            code="JOB_ARCHIVED",
            message="Unarchive the job before restoring a revision.",
        )

    source_rev = db.scalar(
        select(Revision)
        .options(
            selectinload(Revision.source_asset),
            selectinload(Revision.separation_sets).selectinload(SeparationSet.plates),
            selectinload(Revision.edit_operations),
        )
        .where(
            Revision.id == revision_id,
            Revision.organization_id == tenant.organization.id,
            Revision.job_id == job.id,
        )
    )
    if source_rev is None:
        raise NotFoundError(code="REVISION_NOT_FOUND", message="Target job revision not found.")

    src_sep_set = max(source_rev.separation_sets, key=lambda s: s.created_at, default=None)
    is_working_draft, _ = _compute_sep_draft_flags(source_rev, src_sep_set)
    if is_working_draft:
        raise ConflictError(
            code="CANNOT_RESTORE_WORKING_DRAFT",
            message="Uncommitted working drafts cannot be restored cleanly; save or discard first.",
        )

    created_keys: list[str] = []
    try:
        raw_src_pal = (source_rev.settings_json or {}).get("palette_id")
        src_palette_id = (
            uuid.UUID(str(raw_src_pal))
            if raw_src_pal
            else (src_sep_set.palette_id if src_sep_set else None)
        )
        src_palette: Palette | None = None
        if src_palette_id is not None:
            src_palette = db.scalar(
                select(Palette)
                .options(selectinload(Palette.entries))
                .where(
                    Palette.id == src_palette_id,
                    Palette.organization_id == tenant.organization.id,
                    Palette.job_id == job.id,
                )
            )
        else:
            src_palette = db.scalar(
                select(Palette)
                .options(selectinload(Palette.entries))
                .where(
                    Palette.organization_id == tenant.organization.id,
                    Palette.job_id == job.id,
                    Palette.revision_id == source_rev.id,
                )
            )

        summary_msg = f"Restored from Rev #{source_rev.revision_number}"
        extra_notes = payload.notes.strip() if payload and payload.notes else None
        new_rev = allocate_next_revision(
            db,
            job=job,
            actor_user_id=tenant.auth.user.id,
            change_type="revision_restored",
            change_summary=summary_msg,
            source_asset_id=source_rev.source_asset_id,
            source_checksum_sha256=source_rev.source_checksum_sha256,
            parent_revision_id=source_rev.id,
            algorithm_name=source_rev.algorithm_name,
            algorithm_version=source_rev.algorithm_version,
            settings_json={
                "restored_from_revision_id": str(source_rev.id),
                "restored_from_revision_number": source_rev.revision_number,
            },
            notes=extra_notes or summary_msg,
            update_current=True,
        )

        if source_rev.source_asset_id is not None:
            src_assets = db.scalars(
                select(ArtworkAsset).where(
                    ArtworkAsset.organization_id == tenant.organization.id,
                    ArtworkAsset.job_id == job.id,
                    ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                )
            ).all()
            for asset in src_assets:
                asset.is_active = asset.id == source_rev.source_asset_id
            job.source_asset_id = source_rev.source_asset_id
        else:
            src_assets = db.scalars(
                select(ArtworkAsset).where(
                    ArtworkAsset.organization_id == tenant.organization.id,
                    ArtworkAsset.job_id == job.id,
                    ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                    ArtworkAsset.is_active.is_(True),
                )
            ).all()
            for asset in src_assets:
                asset.is_active = False
            job.source_asset_id = None

        cloned_palette_id: uuid.UUID | None = None
        entry_id_map: dict[uuid.UUID, uuid.UUID] = {}
        if src_palette is not None:
            cloned_palette = Palette(
                id=uuid.uuid4(),
                organization_id=tenant.organization.id,
                job_id=job.id,
                revision_id=new_rev.id,
                processing_run_id=src_palette.processing_run_id,
                source_asset_id=src_palette.source_asset_id,
                name=src_palette.name,
                analysis_mode=src_palette.analysis_mode,
                algorithm_name=src_palette.algorithm_name,
                algorithm_version=src_palette.algorithm_version,
                settings_json=dict(src_palette.settings_json or {}),
                source_checksum_sha256=src_palette.source_checksum_sha256,
                target_colour_count=src_palette.target_colour_count,
                ignore_transparent=src_palette.ignore_transparent,
                total_pixels=src_palette.total_pixels,
                analyzed_pixels=src_palette.analyzed_pixels,
                transparent_pixels=src_palette.transparent_pixels,
                unique_colour_count=src_palette.unique_colour_count,
                is_confirmed=src_palette.is_confirmed,
                confirmed_at=src_palette.confirmed_at,
                confirmed_by_id=src_palette.confirmed_by_id,
            )
            db.add(cloned_palette)
            db.flush()
            cloned_palette_id = cloned_palette.id
            for src_entry in sorted(src_palette.entries, key=lambda e: e.sort_order):
                new_entry = PaletteEntry(
                    id=uuid.uuid4(),
                    organization_id=tenant.organization.id,
                    palette_id=cloned_palette.id,
                    entry_key=src_entry.entry_key,
                    display_name=src_entry.display_name,
                    hex_value=src_entry.hex_value,
                    rgb_r=src_entry.rgb_r,
                    rgb_g=src_entry.rgb_g,
                    rgb_b=src_entry.rgb_b,
                    pixel_count=src_entry.pixel_count,
                    coverage_percent=src_entry.coverage_percent,
                    origin_mode=src_entry.origin_mode,
                    is_selected=src_entry.is_selected,
                    is_locked=src_entry.is_locked,
                    sort_order=src_entry.sort_order,
                )
                db.add(new_entry)
                entry_id_map[src_entry.id] = new_entry.id
            db.flush()
            new_rev.settings_json = {
                **dict(new_rev.settings_json or {}),
                "palette_id": str(cloned_palette.id),
            }

        cloned_sep_set_id: uuid.UUID | None = None
        if src_sep_set is not None:
            comp_asset_id = _clone_private_png_asset(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=tenant.organization.id,
                job_id=job.id,
                user_id=tenant.auth.user.id,
                source_asset_id=src_sep_set.composite_preview_asset_id,
                asset_type=AssetType.COMPOSITE_PREVIEW,
                filename=f"composite_rev_{new_rev.revision_number}.png",
                width=src_sep_set.canvas_width,
                height=src_sep_set.canvas_height,
                colour_mode="RGBA",
                has_alpha=True,
            )
            sep_cfg = dict(src_sep_set.settings_json or {})
            sep_cfg["is_working_draft"] = False
            sep_cfg["has_unsaved_edits"] = False
            sep_cfg["saved_sequence"] = 0
            sep_cfg["origin"] = "restored_revision"
            sep_cfg["restored_from_revision_id"] = str(source_rev.id)
            sep_cfg["restored_from_revision_number"] = source_rev.revision_number
            sep_cfg["baseline_revision_id"] = str(source_rev.id)

            new_sep_set = SeparationSet(
                id=uuid.uuid4(),
                organization_id=tenant.organization.id,
                job_id=job.id,
                revision_id=new_rev.id,
                palette_id=cloned_palette_id or src_sep_set.palette_id,
                processing_run_id=src_sep_set.processing_run_id,
                composite_preview_asset_id=comp_asset_id,
                canvas_width=src_sep_set.canvas_width,
                canvas_height=src_sep_set.canvas_height,
                origin_x=src_sep_set.origin_x,
                origin_y=src_sep_set.origin_y,
                mask_representation=src_sep_set.mask_representation,
                algorithm_name=src_sep_set.algorithm_name,
                algorithm_version=src_sep_set.algorithm_version,
                settings_json=sep_cfg,
            )
            db.add(new_sep_set)
            db.flush()
            cloned_sep_set_id = new_sep_set.id

            for src_plate in sorted(src_sep_set.plates, key=lambda p: (p.sort_order, p.created_at)):
                plate_num = src_plate.sort_order + 1
                new_mask_id = _clone_private_png_asset(
                    db,
                    storage=storage,
                    created_keys=created_keys,
                    organization_id=tenant.organization.id,
                    job_id=job.id,
                    user_id=tenant.auth.user.id,
                    source_asset_id=src_plate.mask_asset_id,
                    asset_type=AssetType.PLATE_MASK,
                    filename=f"plate_{plate_num:02d}_rev_{new_rev.revision_number}.png",
                    width=src_plate.canvas_width,
                    height=src_plate.canvas_height,
                    colour_mode="L",
                    has_alpha=False,
                )
                mapped_entry_id = (
                    entry_id_map.get(src_plate.palette_entry_id, src_plate.palette_entry_id)
                    if src_plate.palette_entry_id is not None
                    else None
                )
                new_plate = Plate(
                    id=uuid.uuid4(),
                    organization_id=tenant.organization.id,
                    separation_set_id=new_sep_set.id,
                    palette_entry_id=mapped_entry_id,
                    mask_asset_id=new_mask_id,
                    name=src_plate.name,
                    colour_hex=src_plate.colour_hex,
                    rgb_r=src_plate.rgb_r,
                    rgb_g=src_plate.rgb_g,
                    rgb_b=src_plate.rgb_b,
                    canvas_width=src_plate.canvas_width,
                    canvas_height=src_plate.canvas_height,
                    origin_x=src_plate.origin_x,
                    origin_y=src_plate.origin_y,
                    is_visible=src_plate.is_visible,
                    sort_order=src_plate.sort_order,
                    swatch_metadata_json={
                        **dict(src_plate.swatch_metadata_json or {}),
                        "source_revision_id": str(new_rev.id),
                    },
                )
                db.add(new_plate)

            new_rev.settings_json = {
                **dict(new_rev.settings_json or {}),
                "separation_set_id": str(new_sep_set.id),
            }

        if job.status in (JobStatus.APPROVED, JobStatus.EXPORTED, JobStatus.NEEDS_REVIEW):
            job.status = JobStatus.PROCESSING if cloned_sep_set_id is not None else JobStatus.DRAFT

        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.REVISION_RESTORED,
            entity_type="revision",
            entity_id=new_rev.id,
            metadata={
                "project_id": str(job.project_id),
                "project_name": job.project.name if job.project else None,
                "job_id": str(job.id),
                "job_name": job.name,
                "revision_id": str(new_rev.id),
                "revision_number": new_rev.revision_number,
                "restored_from_revision_id": str(source_rev.id),
                "restored_from_revision_number": source_rev.revision_number,
                "change_summary": summary_msg,
                "restored_sep_set_id": str(cloned_sep_set_id) if cloned_sep_set_id else None,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise

    updated_state = list_job_revisions(db, tenant=tenant, job_id=job.id)
    restored_item = next(
        (item for item in updated_state.revisions if item.id == new_rev.id), None
    )
    assert restored_item is not None
    return RevisionRestoreResponse(
        restored_revision=restored_item,
        source_revision_id=source_rev.id,
        source_revision_number=source_rev.revision_number,
        revisions_state=updated_state,
    )
