"""Organization-scoped HTTP endpoints for Phase 8 colour separation and plate inspection."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import TenantContext, require_permission
from app.core.config import Settings, get_settings
from app.core.enums import PermissionCode
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.schemas.processing import ProcessingRunRead
from app.schemas.separation import (
    EditHistoryStateRead,
    JobSeparationStateRead,
    MorphologyPreviewRequest,
    MorphologyPreviewResponse,
    PlateEditApplyRequest,
    PlateUpdateRequest,
    SaveRevisionRequest,
    SelectRegionRequest,
    SelectRegionResponse,
    SeparationSetRead,
    SeparationStartRequest,
)
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher
from app.services.workspace.plate_editor_service import (
    apply_plate_edit,
    discard_working_draft,
    get_edit_history_state,
    preview_plate_morphology,
    redo_plate_edit,
    save_separation_revision,
    select_plate_connected_region,
    undo_plate_edit,
)
from app.services.workspace.separation_service import (
    cancel_separation_run,
    get_job_separation_state,
    get_separation_set_detail,
    render_separation_composite_bytes,
    render_separation_plate_mask_bytes,
    retry_separation_run,
    start_job_separation,
    update_separation_plate,
)

router = APIRouter(tags=["phase8-separations"])


def _storage_dep(settings: Annotated[Settings, Depends(get_settings)]) -> PrivateStorageBackend:
    return get_storage_backend(settings)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/separations",
    response_model=JobSeparationStateRead,
)
def read_job_separation_state(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobSeparationStateRead:
    """Return separation runs, revision history, active separation set, and aligned plate list."""
    return get_job_separation_state(db, tenant=tenant, settings=settings, job_id=job_id)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separations",
    response_model=ProcessingRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(
            rate_limit(
                "processing:separation",
                limit_attr="processing_rate_limit_requests",
                window_attr="processing_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def enqueue_job_separation(
    job_id: uuid.UUID,
    payload: SeparationStartRequest,
    background_tasks: BackgroundTasks,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.SEPARATION_GENERATE))
    ],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ProcessingRunRead:
    """Validate source artwork + confirmed palette and enqueue background separation run."""
    return start_job_separation(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        job_id=job_id,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separations/runs/{run_id}/cancel",
    response_model=ProcessingRunRead,
)
def cancel_job_separation_run(
    job_id: uuid.UUID,
    run_id: uuid.UUID,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.SEPARATION_GENERATE))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> ProcessingRunRead:
    """Co-operatively cancel a queued or running separation job."""
    return cancel_separation_run(db, tenant=tenant, job_id=job_id, run_id=run_id)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separations/runs/{run_id}/retry",
    response_model=ProcessingRunRead,
    dependencies=[
        Depends(
            rate_limit(
                "processing:separation_retry",
                limit_attr="processing_rate_limit_requests",
                window_attr="processing_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def retry_job_separation_run(
    job_id: uuid.UUID,
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.SEPARATION_GENERATE))
    ],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ProcessingRunRead:
    """Retry a failed or cancelled separation run cleanly without overwriting prior revisions."""
    return retry_separation_run(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        job_id=job_id,
        run_id=run_id,
        background_tasks=background_tasks,
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}",
    response_model=SeparationSetRead,
)
def read_separation_set_detail(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> SeparationSetRead:
    """Return full separation set metadata and ordered aligned plates for inspection."""
    return get_separation_set_detail(
        db, tenant=tenant, job_id=job_id, separation_set_id=separation_set_id
    )


@router.patch(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/plates/{plate_id}",
    response_model=SeparationSetRead,
)
def patch_separation_plate(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    plate_id: uuid.UUID,
    payload: PlateUpdateRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> SeparationSetRead:
    """Toggle visibility or rename a plate and reconstruct composite from private mask assets."""
    return update_separation_plate(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        plate_id=plate_id,
        payload=payload,
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/composite"
)
def stream_separation_composite(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> Response:
    """Stream composite RGBA preview PNG reconstructed strictly from stored private plate masks."""
    png_bytes = render_separation_composite_bytes(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/plates/{plate_id}/mask"
)
def stream_separation_plate_mask(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    plate_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    preview_mode: Annotated[Literal["mask", "tinted"], Query()] = "mask",
) -> Response:
    """Stream aligned binary mask PNG or tinted plate isolation strictly for authorized members."""
    png_bytes = render_separation_plate_mask_bytes(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        plate_id=plate_id,
        preview_mode=preview_mode,
    )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/edits",
    response_model=EditHistoryStateRead,
)
def read_separation_edit_history(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> EditHistoryStateRead:
    """Return ordered edit operation history, undo/redo availability, and dirty revision status."""
    return get_edit_history_state(
        db, tenant=tenant, job_id=job_id, separation_set_id=separation_set_id
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/select-region",
    response_model=SelectRegionResponse,
)
def inspect_plate_connected_region(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: SelectRegionRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> SelectRegionResponse:
    """Select and inspect a connected component at image coordinates without altering masks."""
    return select_plate_connected_region(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        payload=payload,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/morphology-preview",
    response_model=MorphologyPreviewResponse,
)
def preview_plate_morphology_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: MorphologyPreviewRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> MorphologyPreviewResponse:
    """Preview config-gated morphology adjustment (`ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS`)."""
    return preview_plate_morphology(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        payload=payload,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/edits",
    response_model=EditHistoryStateRead,
)
def apply_plate_edit_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: PlateEditApplyRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> EditHistoryStateRead:
    """Execute and persist an authoritative plate edit operation without overwriting baselines."""
    return apply_plate_edit(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        payload=payload,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/edits/undo",
    response_model=EditHistoryStateRead,
)
def undo_plate_edit_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> EditHistoryStateRead:
    """Undo the last confirmed edit operation deterministically via snapshot replay."""
    return undo_plate_edit(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/edits/redo",
    response_model=EditHistoryStateRead,
)
def redo_plate_edit_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> EditHistoryStateRead:
    """Redo the next previously undone edit operation deterministically."""
    return redo_plate_edit(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/save-revision",
    response_model=EditHistoryStateRead,
)
def save_separation_revision_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    payload: SaveRevisionRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> EditHistoryStateRead:
    """Commit unsaved working plate edits cleanly into a preserved revision snapshot."""
    return save_separation_revision(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        separation_set_id=separation_set_id,
        payload=payload,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/separation-sets/{separation_set_id}/discard-draft",
    response_model=JobSeparationStateRead,
)
def discard_separation_draft_endpoint(
    job_id: uuid.UUID,
    separation_set_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PLATE_EDIT))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobSeparationStateRead:
    """Discard an uncommitted working edit draft cleanly while restoring the parent revision."""
    return discard_working_draft(
        db,
        tenant=tenant,
        settings=settings,
        job_id=job_id,
        separation_set_id=separation_set_id,
    )
