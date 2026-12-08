"""Request-independent domain services for Phase 9 plate viewer & editor operations."""

import base64
import logging
import uuid
from typing import Any, Literal

from engines.separation import (
    EditablePlateState,
    SeparationEngineError,
    apply_morphology_on_mask,
    apply_operation_to_plate_states,
    bundle_separation_snapshot,
    inspect_connected_region_on_mask,
    parse_hex_to_rgb,
    reconstruct_composite_from_mask_pngs,
    restore_separation_snapshot,
)
from engines.separation.engine import CompositeMaskLayer
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import (
    AssetType,
    AuditAction,
    EditOperationType,
    PreviewStatus,
    RevisionStatus,
)
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.db.base import utcnow
from app.models.processing import Revision
from app.models.separation import EditOperation, Plate, SeparationSet
from app.models.workspace import ArtworkAsset, Job
from app.schemas.separation import (
    BoundingBoxRead,
    EditHistoryStateRead,
    EditOperationRead,
    JobSeparationStateRead,
    MorphologyPreviewRequest,
    MorphologyPreviewResponse,
    PlateEditApplyRequest,
    SaveRevisionRequest,
    SelectRegionRequest,
    SelectRegionResponse,
)
from app.services.audit import record_audit_event
from app.services.storage.backend import PrivateStorageBackend, build_private_storage_key
from app.services.workspace.separation_service import (
    _cleanup_created_keys,
    _get_scoped_job,
    _get_scoped_separation_set,
    _serialize_separation_set,
    get_job_separation_state,
)

logger = logging.getLogger(__name__)


def _assert_edit_operation_allowed(
    settings: Settings, operation_type: str, parameters: dict[str, Any] | None = None
) -> None:
    # Thicken / thin of one screen (`exclusive`) is a manual retouch that keeps the screens an
    # exact partition, like the brush; only free-standing morphology stays gated.
    if operation_type == "morphology" and bool((parameters or {}).get("exclusive")):
        return
    if operation_type == "morphology" and not settings.enable_production_sensitive_plate_ops:
        raise ConflictError(
            code="PRODUCTION_SENSITIVE_OP_DISABLED",
            message=(
                "Geometry-altering morphological operations are gated off until production "
                "tolerances are approved (ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS=false)."
            ),
        )


def _store_derived_png_asset(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    asset_type: AssetType,
    filename: str,
    width: int,
    height: int,
    colour_mode: str,
    has_alpha: bool,
    payload_bytes: bytes,
    checksum_sha256: str,
) -> ArtworkAsset:
    asset_id = uuid.uuid4()
    key = build_private_storage_key(
        organization_id=organization_id,
        job_id=job_id,
        folder="derived",
        asset_uuid=asset_id,
        extension="png",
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
        mime_type="image/png",
        file_size_bytes=len(payload_bytes),
        width=width,
        height=height,
        colour_mode=colour_mode,
        has_alpha=has_alpha,
        checksum_sha256=checksum_sha256,
        is_immutable=asset_type == AssetType.PLATE_MASK,
        preview_status=PreviewStatus.NOT_APPLICABLE,
        is_active=True,
        created_by_id=user_id,
    )
    db.add(asset)
    db.flush()
    return asset


def _store_snapshot_asset(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    width: int,
    height: int,
    snapshot_bytes: bytes,
) -> ArtworkAsset:
    import hashlib

    asset_id = uuid.uuid4()
    key = build_private_storage_key(
        organization_id=organization_id,
        job_id=job_id,
        folder="derived",
        asset_uuid=asset_id,
        extension="zip",
    )
    storage.put_bytes(key, snapshot_bytes)
    created_keys.append(key)
    asset = ArtworkAsset(
        id=asset_id,
        organization_id=organization_id,
        job_id=job_id,
        asset_type=AssetType.EDIT_SNAPSHOT,
        storage_backend=storage.backend_type,
        storage_key=key,
        original_filename=filename[:255],
        mime_type="application/zip",
        file_size_bytes=len(snapshot_bytes),
        width=width,
        height=height,
        checksum_sha256=hashlib.sha256(snapshot_bytes).hexdigest(),
        is_immutable=True,
        preview_status=PreviewStatus.NOT_APPLICABLE,
        is_active=True,
        created_by_id=user_id,
    )
    db.add(asset)
    db.flush()
    return asset


def _load_plate_states(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    sep_set: SeparationSet,
) -> list[EditablePlateState]:
    ordered = sorted(sep_set.plates, key=lambda p: (p.sort_order, p.created_at))
    asset_ids = [p.mask_asset_id for p in ordered if p.mask_asset_id is not None]
    assets_by_id = {
        a.id: a
        for a in db.scalars(
            select(ArtworkAsset).where(
                ArtworkAsset.id.in_(asset_ids),
                ArtworkAsset.organization_id == sep_set.organization_id,
            )
        ).all()
    }
    states: list[EditablePlateState] = []
    for plate in ordered:
        if plate.mask_asset_id is None or plate.mask_asset_id not in assets_by_id:
            raise BadRequestError(
                code="MISSING_PLATE_MASK_ASSET",
                message=f"Plate '{plate.name}' mask asset is missing in private storage.",
            )
        mask_bytes = storage.read_bytes(assets_by_id[plate.mask_asset_id].storage_key)
        states.append(
            EditablePlateState(
                plate_id=str(plate.id),
                palette_entry_id=str(plate.palette_entry_id) if plate.palette_entry_id else None,
                name=plate.name,
                colour_hex=plate.colour_hex,
                rgb_r=plate.rgb_r,
                rgb_g=plate.rgb_g,
                rgb_b=plate.rgb_b,
                is_visible=plate.is_visible,
                sort_order=plate.sort_order,
                swatch_metadata_json=dict(plate.swatch_metadata_json or {}),
                mask_png_bytes=mask_bytes,
            )
        )
    return states


def _serialize_edit_history(sep_set: SeparationSet) -> EditHistoryStateRead:
    serialized_set = _serialize_separation_set(sep_set)
    rev = sep_set.revision
    ops = sorted(rev.edit_operations, key=lambda op: op.sequence_number) if rev is not None else []
    active_ops = [op for op in ops if not op.is_undone]
    active_seq = active_ops[-1].sequence_number if active_ops else 0
    return EditHistoryStateRead(
        separation_set=serialized_set,
        operations=[EditOperationRead.model_validate(op) for op in ops],
        can_undo=serialized_set.can_undo,
        can_redo=serialized_set.can_redo,
        has_unsaved_edits=serialized_set.has_unsaved_edits,
        unsaved_edit_count=serialized_set.unsaved_edit_count,
        active_sequence_number=active_seq,
        is_working_draft=serialized_set.is_working_draft,
        is_baseline=serialized_set.is_baseline,
        baseline_revision_id=serialized_set.baseline_revision_id,
    )


def _fork_working_draft_set(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    job: Job,
    source_set: SeparationSet,
) -> tuple[SeparationSet, dict[uuid.UUID, uuid.UUID], list[EditablePlateState]]:
    """Clone an immutable baseline or saved separation set into a non-destructive working draft."""
    import hashlib

    source_rev = source_set.revision
    max_rev = (
        db.scalar(select(func.max(Revision.revision_number)).where(Revision.job_id == job.id)) or 0
    )
    src_settings = dict(source_set.settings_json or {})
    baseline_rev_id = src_settings.get("baseline_revision_id") or str(source_set.revision_id)
    baseline_set_id = src_settings.get("baseline_set_id") or str(source_set.id)

    draft_settings = dict(source_rev.settings_json or {}) if source_rev is not None else {}
    draft_settings.pop("separation_set_id", None)
    draft_settings["change_type"] = "edit_draft"
    draft_settings["change_summary"] = f"Working edit draft (Rev #{int(max_rev) + 1})"

    new_rev = Revision(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_number=int(max_rev) + 1,
        parent_revision_id=source_set.revision_id,
        source_asset_id=source_rev.source_asset_id if source_rev is not None else None,
        source_checksum_sha256=(
            source_rev.source_checksum_sha256 if source_rev is not None else None
        ),
        status=RevisionStatus.DRAFT,
        algorithm_name=source_set.algorithm_name,
        algorithm_version=source_set.algorithm_version,
        settings_json=draft_settings,
        is_locked=False,
        created_by_id=tenant.auth.user.id,
    )
    db.add(new_rev)
    db.flush()

    source_states = _load_plate_states(db, storage=storage, sep_set=source_set)

    # Reconstruct clean composite for initial draft state
    comp_png, comp_sha = reconstruct_composite_from_mask_pngs(
        canvas_width=source_set.canvas_width,
        canvas_height=source_set.canvas_height,
        layers=[
            CompositeMaskLayer(
                is_visible=s.is_visible,
                rgb_r=s.rgb_r,
                rgb_g=s.rgb_g,
                rgb_b=s.rgb_b,
                mask_png_bytes=s.mask_png_bytes,
            )
            for s in source_states
        ],
    )
    comp_asset = _store_derived_png_asset(
        db,
        storage=storage,
        created_keys=created_keys,
        organization_id=tenant.organization.id,
        job_id=job.id,
        user_id=tenant.auth.user.id,
        asset_type=AssetType.COMPOSITE_PREVIEW,
        filename=f"composite_draft_rev_{new_rev.revision_number}.png",
        width=source_set.canvas_width,
        height=source_set.canvas_height,
        colour_mode="RGBA",
        has_alpha=True,
        payload_bytes=comp_png,
        checksum_sha256=comp_sha,
    )

    draft_set = SeparationSet(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_id=new_rev.id,
        palette_id=source_set.palette_id,
        processing_run_id=source_set.processing_run_id,
        composite_preview_asset_id=comp_asset.id,
        canvas_width=source_set.canvas_width,
        canvas_height=source_set.canvas_height,
        origin_x=source_set.origin_x,
        origin_y=source_set.origin_y,
        mask_representation=source_set.mask_representation,
        algorithm_name=source_set.algorithm_name,
        algorithm_version=source_set.algorithm_version,
        settings_json={
            **src_settings,
            "origin": "edit_draft",
            "is_working_draft": True,
            "has_unsaved_edits": False,
            "saved_sequence": 0,
            "baseline_revision_id": baseline_rev_id,
            "baseline_set_id": baseline_set_id,
            "forked_from_set_id": str(source_set.id),
        },
    )
    db.add(draft_set)
    db.flush()

    plate_id_map: dict[uuid.UUID, uuid.UUID] = {}
    cloned_states: list[EditablePlateState] = []
    for s in source_states:
        old_uuid = uuid.UUID(s.plate_id)
        new_uuid = uuid.uuid4()
        plate_id_map[old_uuid] = new_uuid
        mask_sha = hashlib.sha256(s.mask_png_bytes).hexdigest()
        mask_asset = _store_derived_png_asset(
            db,
            storage=storage,
            created_keys=created_keys,
            organization_id=tenant.organization.id,
            job_id=job.id,
            user_id=tenant.auth.user.id,
            asset_type=AssetType.PLATE_MASK,
            filename=f"plate_{s.sort_order + 1:02d}_rev_{new_rev.revision_number}.png",
            width=source_set.canvas_width,
            height=source_set.canvas_height,
            colour_mode="L",
            has_alpha=False,
            payload_bytes=s.mask_png_bytes,
            checksum_sha256=mask_sha,
        )
        new_meta = dict(s.swatch_metadata_json or {})
        new_meta["plate_id"] = str(new_uuid)
        new_meta["source_revision_id"] = str(new_rev.id)
        plate_row = Plate(
            id=new_uuid,
            organization_id=tenant.organization.id,
            separation_set_id=draft_set.id,
            palette_entry_id=uuid.UUID(s.palette_entry_id) if s.palette_entry_id else None,
            mask_asset_id=mask_asset.id,
            name=s.name,
            colour_hex=s.colour_hex,
            rgb_r=s.rgb_r,
            rgb_g=s.rgb_g,
            rgb_b=s.rgb_b,
            canvas_width=source_set.canvas_width,
            canvas_height=source_set.canvas_height,
            origin_x=source_set.origin_x,
            origin_y=source_set.origin_y,
            is_visible=s.is_visible,
            sort_order=s.sort_order,
            swatch_metadata_json=new_meta,
        )
        db.add(plate_row)
        cloned_states.append(
            EditablePlateState(
                plate_id=str(new_uuid),
                palette_entry_id=s.palette_entry_id,
                name=s.name,
                colour_hex=s.colour_hex,
                rgb_r=s.rgb_r,
                rgb_g=s.rgb_g,
                rgb_b=s.rgb_b,
                is_visible=s.is_visible,
                sort_order=s.sort_order,
                swatch_metadata_json=new_meta,
                mask_png_bytes=s.mask_png_bytes,
            )
        )

    db.flush()
    baseline_snap = bundle_separation_snapshot(
        cloned_states,
        canvas_width=draft_set.canvas_width,
        canvas_height=draft_set.canvas_height,
    )
    snap_asset = _store_snapshot_asset(
        db,
        storage=storage,
        created_keys=created_keys,
        organization_id=tenant.organization.id,
        job_id=job.id,
        user_id=tenant.auth.user.id,
        filename=f"snapshot_rev_{new_rev.revision_number}_seq_0.zip",
        width=draft_set.canvas_width,
        height=draft_set.canvas_height,
        snapshot_bytes=baseline_snap,
    )
    draft_set.settings_json = {
        **dict(draft_set.settings_json or {}),
        "baseline_snapshot_asset_id": str(snap_asset.id),
    }
    job.current_revision_id = new_rev.id
    db.flush()
    return draft_set, plate_id_map, cloned_states


def _sync_plates_and_composite(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    created_keys: list[str],
    tenant: TenantContext,
    sep_set: SeparationSet,
    next_states: list[EditablePlateState],
) -> None:
    """Reconcile Plate ORM rows, private PLATE_MASK assets, and composite preview."""
    existing_by_id = {str(p.id): p for p in sep_set.plates}
    next_ids = {s.plate_id for s in next_states}
    rev_num = sep_set.revision.revision_number if sep_set.revision is not None else 1

    # Remove plates dropped by merge via delete-orphan collection mutation
    for pid, plate_row in list(existing_by_id.items()):
        if pid not in next_ids:
            sep_set.plates.remove(plate_row)

    # Preload current mask checksums to skip re-uploading untouched plate masks
    asset_ids = [p.mask_asset_id for p in existing_by_id.values() if p.mask_asset_id is not None]
    assets_by_id = {
        a.id: a
        for a in db.scalars(
            select(ArtworkAsset).where(
                ArtworkAsset.id.in_(asset_ids),
                ArtworkAsset.organization_id == sep_set.organization_id,
            )
        ).all()
    }

    for state in next_states:
        new_sha = str(state.swatch_metadata_json.get("mask_checksum_sha256") or "")
        existing = existing_by_id.get(state.plate_id)
        if existing is not None:
            existing_sha = (
                assets_by_id[existing.mask_asset_id].checksum_sha256
                if existing.mask_asset_id and existing.mask_asset_id in assets_by_id
                else None
            )
            if not new_sha or new_sha != existing_sha:
                import hashlib

                actual_sha = new_sha or hashlib.sha256(state.mask_png_bytes).hexdigest()
                mask_asset = _store_derived_png_asset(
                    db,
                    storage=storage,
                    created_keys=created_keys,
                    organization_id=sep_set.organization_id,
                    job_id=sep_set.job_id,
                    user_id=tenant.auth.user.id,
                    asset_type=AssetType.PLATE_MASK,
                    filename=f"plate_{state.sort_order + 1:02d}_rev_{rev_num}.png",
                    width=sep_set.canvas_width,
                    height=sep_set.canvas_height,
                    colour_mode="L",
                    has_alpha=False,
                    payload_bytes=state.mask_png_bytes,
                    checksum_sha256=actual_sha,
                )
                existing.mask_asset_id = mask_asset.id
            existing.name = state.name[:128]
            existing.colour_hex = state.colour_hex
            existing.rgb_r = state.rgb_r
            existing.rgb_g = state.rgb_g
            existing.rgb_b = state.rgb_b
            existing.is_visible = state.is_visible
            existing.sort_order = state.sort_order
            existing.swatch_metadata_json = dict(state.swatch_metadata_json or {})
        else:
            import hashlib

            actual_sha = new_sha or hashlib.sha256(state.mask_png_bytes).hexdigest()
            mask_asset = _store_derived_png_asset(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=sep_set.organization_id,
                job_id=sep_set.job_id,
                user_id=tenant.auth.user.id,
                asset_type=AssetType.PLATE_MASK,
                filename=f"plate_{state.sort_order + 1:02d}_rev_{rev_num}.png",
                width=sep_set.canvas_width,
                height=sep_set.canvas_height,
                colour_mode="L",
                has_alpha=False,
                payload_bytes=state.mask_png_bytes,
                checksum_sha256=actual_sha,
            )
            new_row = Plate(
                id=uuid.UUID(state.plate_id),
                organization_id=sep_set.organization_id,
                separation_set_id=sep_set.id,
                palette_entry_id=(
                    uuid.UUID(state.palette_entry_id) if state.palette_entry_id else None
                ),
                mask_asset_id=mask_asset.id,
                name=state.name[:128],
                colour_hex=state.colour_hex,
                rgb_r=state.rgb_r,
                rgb_g=state.rgb_g,
                rgb_b=state.rgb_b,
                canvas_width=sep_set.canvas_width,
                canvas_height=sep_set.canvas_height,
                origin_x=sep_set.origin_x,
                origin_y=sep_set.origin_y,
                is_visible=state.is_visible,
                sort_order=state.sort_order,
                swatch_metadata_json=dict(state.swatch_metadata_json or {}),
            )
            sep_set.plates.append(new_row)

    comp_png, comp_sha = reconstruct_composite_from_mask_pngs(
        canvas_width=sep_set.canvas_width,
        canvas_height=sep_set.canvas_height,
        layers=[
            CompositeMaskLayer(
                is_visible=s.is_visible,
                rgb_r=s.rgb_r,
                rgb_g=s.rgb_g,
                rgb_b=s.rgb_b,
                mask_png_bytes=s.mask_png_bytes,
            )
            for s in next_states
        ],
    )
    comp_asset = _store_derived_png_asset(
        db,
        storage=storage,
        created_keys=created_keys,
        organization_id=sep_set.organization_id,
        job_id=sep_set.job_id,
        user_id=tenant.auth.user.id,
        asset_type=AssetType.COMPOSITE_PREVIEW,
        filename=f"composite_rev_{rev_num}.png",
        width=sep_set.canvas_width,
        height=sep_set.canvas_height,
        colour_mode="RGBA",
        has_alpha=True,
        payload_bytes=comp_png,
        checksum_sha256=comp_sha,
    )
    sep_set.composite_preview_asset_id = comp_asset.id
    sep_set.updated_at = utcnow()
    db.flush()


def get_edit_history_state(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> EditHistoryStateRead:
    """Return authoritative operation log and undo/redo flags for a separation set."""
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    return _serialize_edit_history(sep_set)


def select_plate_connected_region(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: SelectRegionRequest,
) -> SelectRegionResponse:
    """Inspect connected foreground component on an active plate mask cleanly."""
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    plate = next((p for p in sep_set.plates if p.id == payload.plate_id), None)
    if plate is None:
        raise NotFoundError(
            code="PLATE_NOT_FOUND", message="Plate not found in this separation set."
        )
    if plate.mask_asset_id is None:
        raise NotFoundError(
            code="PLATE_MASK_ASSET_MISSING", message="Plate mask asset is unavailable."
        )
    mask_asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == plate.mask_asset_id,
            ArtworkAsset.organization_id == tenant.organization.id,
        )
    )
    if mask_asset is None:
        raise NotFoundError(
            code="PLATE_MASK_ASSET_MISSING", message="Plate mask asset could not be located."
        )

    mask_bytes = storage.read_bytes(mask_asset.storage_key)
    try:
        info = inspect_connected_region_on_mask(
            mask_bytes,
            canvas_width=sep_set.canvas_width,
            canvas_height=sep_set.canvas_height,
            seed_x=payload.seed_x,
            seed_y=payload.seed_y,
            connectivity=payload.connectivity,
        )
    except SeparationEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    return SelectRegionResponse(
        matched=info.matched,
        plate_id=plate.id,
        seed_x=info.seed_x,
        seed_y=info.seed_y,
        connectivity=info.connectivity,
        pixel_count=info.pixel_count,
        bounding_box=(
            BoundingBoxRead(
                x=info.bbox_x,
                y=info.bbox_y,
                width=info.bbox_width,
                height=info.bbox_height,
            )
            if info.matched
            else None
        ),
        preview_png_base64=(
            base64.b64encode(info.overlay_png_bytes).decode("ascii")
            if info.overlay_png_bytes is not None
            else None
        ),
        reason=info.reason,
    )


def preview_plate_morphology(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: MorphologyPreviewRequest,
) -> MorphologyPreviewResponse:
    """Preview morphology adjustment when `enable_production_sensitive_plate_ops` is enabled."""
    _assert_edit_operation_allowed(settings, "morphology")
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    plate = next((p for p in sep_set.plates if p.id == payload.plate_id), None)
    if plate is None or plate.mask_asset_id is None:
        raise NotFoundError(code="PLATE_NOT_FOUND", message="Target plate mask not found.")
    mask_asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == plate.mask_asset_id,
            ArtworkAsset.organization_id == tenant.organization.id,
        )
    )
    if mask_asset is None:
        raise NotFoundError(code="PLATE_MASK_ASSET_MISSING", message="Plate mask asset missing.")

    try:
        new_png, count, coverage, _, _ = apply_morphology_on_mask(
            storage.read_bytes(mask_asset.storage_key),
            canvas_width=sep_set.canvas_width,
            canvas_height=sep_set.canvas_height,
            operation=payload.operation,
            radius_px=payload.radius_px,
            max_morph_radius_px=settings.edit_max_morph_radius_px,
        )
    except SeparationEngineError as exc:
        raise BadRequestError(code=exc.code, message=exc.message) from exc

    return MorphologyPreviewResponse(
        plate_id=plate.id,
        operation=payload.operation,
        radius_px=payload.radius_px,
        pixel_count=count,
        coverage_percent=coverage,
        preview_png_base64=base64.b64encode(new_png).decode("ascii"),
    )


def _remap_plate_parameters(
    params: dict[str, Any], plate_id_map: dict[uuid.UUID, uuid.UUID]
) -> dict[str, Any]:
    """Translate baseline plate UUIDs cleanly onto newly forked draft plate UUIDs."""
    mapped = dict(params)
    for key in ("source_plate_id", "target_plate_id", "only_over_plate_id"):
        raw = mapped.get(key)
        if raw:
            try:
                old_uid = uuid.UUID(str(raw))
                mapped[key] = str(plate_id_map.get(old_uid, old_uid))
            except ValueError:
                pass
    return mapped


def apply_plate_edit(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: PlateEditApplyRequest,
) -> EditHistoryStateRead:
    """
    Validate and apply an authoritative plate edit operation cleanly.

    Automatically forks an immutable baseline or saved revision into an editable working draft
    on first edit without modifying original baseline assets (`SRS FR-EDIT-014`).
    """
    _assert_edit_operation_allowed(settings, payload.operation_type, payload.parameters)
    created_keys: list[str] = []

    try:
        job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
        requested_set = _get_scoped_separation_set(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            separation_set_id=separation_set_id,
        )

        is_working = bool((requested_set.settings_json or {}).get("is_working_draft", False))
        params = dict(payload.parameters or {})
        target_plate_id = payload.plate_id

        if is_working:
            working_set = requested_set
            states = _load_plate_states(db, storage=storage, sep_set=working_set)
        else:
            working_set, plate_map, states = _fork_working_draft_set(
                db,
                tenant=tenant,
                storage=storage,
                created_keys=created_keys,
                job=job,
                source_set=requested_set,
            )
            if target_plate_id is not None:
                target_plate_id = plate_map.get(target_plate_id, target_plate_id)
            params = _remap_plate_parameters(params, plate_map)

        # Resolve deterministic UUID and validated colour for split_plate
        if payload.operation_type == "split_plate":
            params.setdefault("new_plate_id", str(uuid.uuid4()))
            if params.get("new_colour_hex"):
                norm_hex, _, _, _ = parse_hex_to_rgb(str(params["new_colour_hex"]))
                params["new_colour_hex"] = norm_hex

        try:
            next_states, op_meta = apply_operation_to_plate_states(
                states,
                canvas_width=working_set.canvas_width,
                canvas_height=working_set.canvas_height,
                operation_type=payload.operation_type,
                target_plate_id=str(target_plate_id) if target_plate_id is not None else None,
                parameters=params,
                max_brush_size_px=settings.edit_max_brush_size_px,
                max_morph_radius_px=settings.edit_max_morph_radius_px,
            )
        except KeyError as exc:
            # A required setting left out ("recolour_region" without "seed_x") is bad input.
            raise SeparationEngineError(
                code="INVALID_EDIT_PARAMETERS",
                message=f"The edit is missing the setting {str(exc.args[0])[:40]!r}.",
            ) from exc
        except (TypeError, ValueError, OverflowError, IndexError) as exc:
            # A parameter of the wrong type ("size": "big", "points": [["a", 1]]) is bad input.
            raise SeparationEngineError(
                code="INVALID_EDIT_PARAMETERS",
                message="One of the edit settings has the wrong type or is out of range.",
            ) from exc

        # Truncate any undone future redo tail cleanly when branching off a new edit
        db.execute(
            delete(EditOperation).where(
                EditOperation.revision_id == working_set.revision_id,
                EditOperation.is_undone.is_(True),
            )
        )
        db.flush()

        max_seq = (
            db.scalar(
                select(func.max(EditOperation.sequence_number)).where(
                    EditOperation.revision_id == working_set.revision_id
                )
            )
            or 0
        )
        next_seq = int(max_seq) + 1

        _sync_plates_and_composite(
            db,
            storage=storage,
            created_keys=created_keys,
            tenant=tenant,
            sep_set=working_set,
            next_states=next_states,
        )

        need_snapshot = (next_seq % max(1, settings.edit_snapshot_interval) == 0) or (
            payload.operation_type
            in (
                "merge_plates",
                "split_plate",
                "recolour_region",
                "morphology",
                "cleanup",
                "smooth",
            )
            or bool(params.get("exclusive"))
            or payload.operation_type == "lasso"
        )
        snap_asset_id: uuid.UUID | None = None
        if need_snapshot:
            rev_num = working_set.revision.revision_number if working_set.revision else 1
            snap_bytes = bundle_separation_snapshot(
                next_states,
                canvas_width=working_set.canvas_width,
                canvas_height=working_set.canvas_height,
            )
            snap_asset = _store_snapshot_asset(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=tenant.organization.id,
                job_id=job.id,
                user_id=tenant.auth.user.id,
                filename=f"snapshot_rev_{rev_num}_seq_{next_seq}.zip",
                width=working_set.canvas_width,
                height=working_set.canvas_height,
                snapshot_bytes=snap_bytes,
            )
            snap_asset_id = snap_asset.id

        # Clear plate_id FK only if merge deleted that plate row
        stored_plate_id: uuid.UUID | None = None
        if target_plate_id is not None and any(
            s.plate_id == str(target_plate_id) for s in next_states
        ):
            stored_plate_id = target_plate_id

        stored_params = {
            **params,
            "_target_plate_id": str(target_plate_id) if target_plate_id is not None else None,
            "_summary": str(op_meta.get("summary") or payload.operation_type),
            "_changed_pixels": int(op_meta.get("changed_pixels") or 0),
        }
        edit_op = EditOperation(
            id=uuid.uuid4(),
            organization_id=tenant.organization.id,
            revision_id=working_set.revision_id,
            plate_id=stored_plate_id,
            operation_type=EditOperationType(payload.operation_type),
            sequence_number=next_seq,
            is_undone=False,
            parameters_json=stored_params,
            snapshot_asset_id=snap_asset_id,
            created_by_id=tenant.auth.user.id,
        )
        db.add(edit_op)

        cfg = dict(working_set.settings_json or {})
        cfg["has_unsaved_edits"] = True
        working_set.settings_json = cfg

        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.PLATE_EDITED,
            entity_type="separation_set",
            entity_id=working_set.id,
            metadata={
                "job_id": str(job.id),
                "revision_id": str(working_set.revision_id),
                "operation_type": payload.operation_type,
                "sequence_number": next_seq,
                "summary": stored_params["_summary"],
            },
        )
        db.commit()

        refreshed = _get_scoped_separation_set(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            separation_set_id=working_set.id,
        )
        return _serialize_edit_history(refreshed)
    except SeparationEngineError as exc:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise BadRequestError(code=exc.code, message=exc.message) from exc
    except Exception:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise


def _replay_to_cursor(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    sep_set: SeparationSet,
    ops: list[EditOperation],
    target_seq: int,
    direction: Literal["undo", "redo"],
) -> EditHistoryStateRead:
    created_keys: list[str] = []
    try:
        cfg = dict(sep_set.settings_json or {})
        checkpoint_asset_id: uuid.UUID | None = None
        start_seq = 0
        for op in ops:
            if op.sequence_number <= target_seq and op.snapshot_asset_id is not None:
                checkpoint_asset_id = op.snapshot_asset_id
                start_seq = op.sequence_number

        if checkpoint_asset_id is None:
            raw_base_snap = cfg.get("baseline_snapshot_asset_id")
            if not raw_base_snap:
                raise ConflictError(
                    code="MISSING_BASELINE_SNAPSHOT",
                    message="Baseline snapshot unavailable for deterministic history replay.",
                )
            checkpoint_asset_id = uuid.UUID(str(raw_base_snap))
            start_seq = 0

        snap_asset = db.scalar(
            select(ArtworkAsset).where(
                ArtworkAsset.id == checkpoint_asset_id,
                ArtworkAsset.organization_id == tenant.organization.id,
            )
        )
        if snap_asset is None:
            raise ConflictError(
                code="MISSING_BASELINE_SNAPSHOT",
                message="Snapshot archive missing from private storage.",
            )

        w, h, states = restore_separation_snapshot(storage.read_bytes(snap_asset.storage_key))
        for op in ops:
            if start_seq < op.sequence_number <= target_seq:
                raw_params = dict(op.parameters_json or {})
                fallback_pid = raw_params.get("_target_plate_id")
                op_plate_id = (
                    str(op.plate_id)
                    if op.plate_id is not None
                    else (str(fallback_pid) if fallback_pid else None)
                )
                replay_params = {k: v for k, v in raw_params.items() if not str(k).startswith("_")}
                states, _ = apply_operation_to_plate_states(
                    states,
                    canvas_width=w,
                    canvas_height=h,
                    operation_type=op.operation_type.value,
                    target_plate_id=op_plate_id,
                    parameters=replay_params,
                    max_brush_size_px=settings.edit_max_brush_size_px,
                    max_morph_radius_px=settings.edit_max_morph_radius_px,
                )

        # Keep current visibility toggles from remaining plates cleanly where applicable
        vis_map = {str(p.id): p.is_visible for p in sep_set.plates}
        from dataclasses import replace

        states = [replace(s, is_visible=vis_map.get(s.plate_id, s.is_visible)) for s in states]

        _sync_plates_and_composite(
            db,
            storage=storage,
            created_keys=created_keys,
            tenant=tenant,
            sep_set=sep_set,
            next_states=states,
        )

        saved_seq = int(cfg.get("saved_sequence", 0))
        cfg["has_unsaved_edits"] = bool(cfg.get("is_working_draft", False)) or (
            target_seq != saved_seq
        )
        sep_set.settings_json = cfg

        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.EDIT_UNDONE if direction == "undo" else AuditAction.EDIT_REDONE,
            entity_type="separation_set",
            entity_id=sep_set.id,
            metadata={
                "job_id": str(sep_set.job_id),
                "revision_id": str(sep_set.revision_id),
                "target_sequence": target_seq,
            },
        )
        db.commit()
        refreshed = _get_scoped_separation_set(
            db,
            organization_id=tenant.organization.id,
            job_id=sep_set.job_id,
            separation_set_id=sep_set.id,
        )
        return _serialize_edit_history(refreshed)
    except SeparationEngineError as exc:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise BadRequestError(code=exc.code, message=exc.message) from exc
    except Exception:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise


def undo_plate_edit(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> EditHistoryStateRead:
    """Undo the latest active edit operation deterministically via checkpoint replay."""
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
            message="Approved or locked revisions cannot be undone in place.",
        )

    ops = sorted(
        list(sep_set.revision.edit_operations) if sep_set.revision else [],
        key=lambda op: op.sequence_number,
    )
    active_ops = [op for op in ops if not op.is_undone]
    if not active_ops:
        raise ConflictError(code="NOTHING_TO_UNDO", message="No edit operations available to undo.")

    active_ops[-1].is_undone = True
    target_seq = active_ops[-2].sequence_number if len(active_ops) >= 2 else 0
    db.flush()

    return _replay_to_cursor(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        sep_set=sep_set,
        ops=ops,
        target_seq=target_seq,
        direction="undo",
    )


def redo_plate_edit(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> EditHistoryStateRead:
    """Redo the next previously undone edit operation cleanly."""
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
            message="Approved or locked revisions cannot be modified.",
        )

    ops = sorted(
        list(sep_set.revision.edit_operations) if sep_set.revision else [],
        key=lambda op: op.sequence_number,
    )
    undone_ops = [op for op in ops if op.is_undone]
    if not undone_ops:
        raise ConflictError(
            code="NOTHING_TO_REDO",
            message="No undone operations available to redo.",
        )

    target_op = undone_ops[0]
    target_op.is_undone = False
    target_seq = target_op.sequence_number
    db.flush()

    return _replay_to_cursor(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        sep_set=sep_set,
        ops=ops,
        target_seq=target_seq,
        direction="redo",
    )


def save_separation_revision(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: SaveRevisionRequest,
) -> EditHistoryStateRead:
    """
    Commit working edits into an immutable saved revision snapshot without touching prior baselines.
    """
    created_keys: list[str] = []
    try:
        job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
        sep_set = _get_scoped_separation_set(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            separation_set_id=separation_set_id,
        )
        if sep_set.revision is None:
            raise ConflictError(code="REVISION_NOT_FOUND", message="Separation revision missing.")
        if sep_set.revision.status == RevisionStatus.APPROVED or sep_set.revision.is_locked:
            raise ConflictError(
                code="REVISION_LOCKED",
                message="Approved or locked revisions are already finalized.",
            )

        ops = sorted(sep_set.revision.edit_operations, key=lambda op: op.sequence_number)
        active_ops = [op for op in ops if not op.is_undone]
        active_seq = active_ops[-1].sequence_number if active_ops else 0

        # Ensure latest saved point has an authoritative checkpoint snapshot for fast reopen
        if active_ops and active_ops[-1].snapshot_asset_id is None:
            states = _load_plate_states(db, storage=storage, sep_set=sep_set)
            snap_bytes = bundle_separation_snapshot(
                states,
                canvas_width=sep_set.canvas_width,
                canvas_height=sep_set.canvas_height,
            )
            snap_asset = _store_snapshot_asset(
                db,
                storage=storage,
                created_keys=created_keys,
                organization_id=tenant.organization.id,
                job_id=job.id,
                user_id=tenant.auth.user.id,
                filename=f"snapshot_saved_rev_{sep_set.revision.revision_number}_seq_{active_seq}.zip",
                width=sep_set.canvas_width,
                height=sep_set.canvas_height,
                snapshot_bytes=snap_bytes,
            )
            active_ops[-1].snapshot_asset_id = snap_asset.id

        cfg = dict(sep_set.settings_json or {})
        cfg["is_working_draft"] = False
        cfg["has_unsaved_edits"] = False
        cfg["saved_sequence"] = active_seq
        cfg["origin"] = cfg.get("origin") or "edited_revision"
        if cfg["origin"] == "edit_draft":
            cfg["origin"] = "edited_revision"
        sep_set.settings_json = cfg
        sep_set.updated_at = utcnow()
        rev_settings = dict(sep_set.revision.settings_json or {})
        rev_settings["change_type"] = "plate_edits_saved"
        rev_settings["change_summary"] = (
            f"Saved {len(active_ops)} plate edit(s) as Rev #{sep_set.revision.revision_number}"
        )
        rev_settings["separation_set_id"] = str(sep_set.id)
        sep_set.revision.settings_json = rev_settings
        if payload.notes is not None and payload.notes.strip():
            sep_set.revision.notes = payload.notes.strip()
        job.current_revision_id = sep_set.revision.id

        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.REVISION_SAVED,
            entity_type="revision",
            entity_id=sep_set.revision.id,
            metadata={
                "job_id": str(job.id),
                "separation_set_id": str(sep_set.id),
                "revision_number": sep_set.revision.revision_number,
                "active_edit_count": len(active_ops),
                "notes": sep_set.revision.notes,
            },
        )
        db.commit()

        refreshed = _get_scoped_separation_set(
            db,
            organization_id=tenant.organization.id,
            job_id=job.id,
            separation_set_id=sep_set.id,
        )
        return _serialize_edit_history(refreshed)
    except Exception:
        db.rollback()
        _cleanup_created_keys(storage, created_keys)
        raise


def discard_working_draft(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
) -> JobSeparationStateRead:
    """Discard an uncommitted working edit draft and restore pointer to its parent revision."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    sep_set = _get_scoped_separation_set(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        separation_set_id=separation_set_id,
    )
    cfg = dict(sep_set.settings_json or {})
    if not bool(cfg.get("is_working_draft", False)):
        raise ConflictError(
            code="NOT_A_WORKING_DRAFT",
            message=(
                "Only uncommitted working drafts can be discarded; saved revisions stay preserved."
            ),
        )

    rev = sep_set.revision
    parent_rev_id = rev.parent_revision_id if rev is not None else None
    rev_id_val = sep_set.revision_id
    rev_num_val = rev.revision_number if rev is not None else None

    if job.current_revision_id == rev_id_val:
        job.current_revision_id = parent_rev_id

    db.delete(sep_set)
    if rev is not None:
        db.delete(rev)
    db.flush()

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.REVISION_DISCARDED,
        entity_type="revision",
        entity_id=rev_id_val,
        metadata={
            "job_id": str(job.id),
            "discarded_revision_number": rev_num_val,
            "restored_parent_revision_id": str(parent_rev_id) if parent_rev_id else None,
        },
    )
    db.commit()

    return get_job_separation_state(db, tenant=tenant, settings=settings, job_id=job.id)
