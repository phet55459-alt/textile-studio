"""Organization-scoped routes for artwork colour analysis, visual plates, SVG & ZIP exports."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import (
    AuthContext,
    TenantContext,
    get_current_auth_context,
    require_permission,
)
from app.api.responses import attachment_disposition
from app.core.config import Settings, get_settings
from app.core.enums import PermissionCode
from app.core.errors import BadRequestError
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.schemas.processing import (
    AnalysisConfigRead,
    AnalysisStartRequest,
    JobAnalysisStateRead,
    PaletteEntriesMergeRequest,
    PaletteEntryAddRequest,
    PaletteEntryUpdateRequest,
    PalettePlateInventoryRead,
    PaletteRead,
    PaletteReorderRequest,
    PaletteUpdateRequest,
    PixelSampleRead,
    ProcessingRunRead,
)
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher
from app.services.workspace.analysis_service import (
    add_palette_entry,
    export_palette_separation_zip,
    get_analysis_config,
    get_job_analysis_state,
    get_palette_detail,
    get_palette_plate_inventory,
    get_processing_run,
    merge_palette_entries,
    remove_palette_entry,
    render_palette_plate_svg,
    render_palette_visual_preview,
    reorder_palette_entries,
    retry_analysis_run,
    sample_job_artwork_pixel,
    start_job_analysis,
    update_palette,
    update_palette_entry,
)

router = APIRouter(tags=["colour-analysis-and-palettes"])


def _storage_dep(settings: Annotated[Settings, Depends(get_settings)]) -> PrivateStorageBackend:
    return get_storage_backend(settings)


@router.get("/analysis/config", response_model=AnalysisConfigRead)
def read_analysis_config(
    _auth: Annotated[AuthContext, Depends(get_current_auth_context)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AnalysisConfigRead:
    """Return configured colour analysis thresholds and defaults."""
    return get_analysis_config(settings)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/analysis",
    response_model=JobAnalysisStateRead,
)
def read_job_analysis_state(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> JobAnalysisStateRead:
    """Fetch source artwork metadata, recent analysis runs, and saved palettes for a job."""
    return get_job_analysis_state(
        db, tenant=tenant, settings=settings, storage=storage, job_id=job_id
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/analysis",
    response_model=ProcessingRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(
            rate_limit(
                "processing:analysis",
                limit_attr="processing_rate_limit_requests",
                window_attr="processing_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def trigger_job_analysis(
    job_id: uuid.UUID,
    payload: AnalysisStartRequest,
    background_tasks: BackgroundTasks,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ProcessingRunRead:
    """Queue and dispatch deterministic colour analysis on a job's active source artwork."""
    return start_job_analysis(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        job_id=job_id,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.get(
    "/organizations/{organization_id}/processing-runs/{run_id}",
    response_model=ProcessingRunRead,
)
def read_processing_run_status(
    run_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProcessingRunRead:
    """Poll status, stage, progress, and failure details for a processing run."""
    return get_processing_run(db, tenant=tenant, run_id=run_id, settings=settings)


@router.post(
    "/organizations/{organization_id}/processing-runs/{run_id}/retry",
    response_model=ProcessingRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(
            rate_limit(
                "processing:analysis_retry",
                limit_attr="processing_rate_limit_requests",
                window_attr="processing_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def retry_failed_analysis_run(
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ProcessingRunRead:
    """Retry a failed colour analysis run using the persisted parameters."""
    return retry_analysis_run(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        run_id=run_id,
        background_tasks=background_tasks,
    )


@router.get(
    "/organizations/{organization_id}/palettes/{palette_id}",
    response_model=PaletteRead,
)
def read_palette(
    palette_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> PaletteRead:
    """Retrieve a saved palette with ordered swatches and reproducible metadata."""
    return get_palette_detail(db, tenant=tenant, palette_id=palette_id)


@router.patch(
    "/organizations/{organization_id}/palettes/{palette_id}",
    response_model=PaletteRead,
)
def patch_palette(
    palette_id: uuid.UUID,
    payload: PaletteUpdateRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
) -> PaletteRead:
    """Rename a palette or confirm/unconfirm its swatches."""
    return update_palette(db, tenant=tenant, palette_id=palette_id, payload=payload)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/entries",
    response_model=PaletteRead,
    status_code=status.HTTP_201_CREATED,
)
def add_palette_swatch_entry(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    payload: PaletteEntryAddRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> PaletteRead:
    """Pin an exact sampled or hotspot colour into an existing palette and recount plates."""
    return add_palette_entry(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        payload=payload,
    )


@router.patch(
    "/organizations/{organization_id}/palettes/{palette_id}/entries/{entry_id}",
    response_model=PaletteRead,
)
def patch_palette_swatch(
    palette_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: PaletteEntryUpdateRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
) -> PaletteRead:
    """Rename a swatch, edit HEX/RGB values (when unlocked), or toggle selection/lock."""
    return update_palette_entry(
        db, tenant=tenant, palette_id=palette_id, entry_id=entry_id, payload=payload
    )


@router.post(
    "/organizations/{organization_id}/palettes/{palette_id}/merge",
    response_model=PaletteRead,
)
def merge_palette_swatches(
    palette_id: uuid.UUID,
    payload: PaletteEntriesMergeRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
) -> PaletteRead:
    """Merge two or more unlocked swatches with explicit confirmation."""
    return merge_palette_entries(db, tenant=tenant, palette_id=palette_id, payload=payload)


@router.post(
    "/organizations/{organization_id}/palettes/{palette_id}/reorder",
    response_model=PaletteRead,
)
def reorder_palette_swatches(
    palette_id: uuid.UUID,
    payload: PaletteReorderRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
) -> PaletteRead:
    """Persist a new swatch display order for the palette."""
    return reorder_palette_entries(db, tenant=tenant, palette_id=palette_id, payload=payload)


@router.delete(
    "/organizations/{organization_id}/palettes/{palette_id}/entries/{entry_id}",
    response_model=PaletteRead,
)
def delete_palette_swatch(
    palette_id: uuid.UUID,
    entry_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ANALYSIS_RUN))],
    db: Annotated[Session, Depends(get_db)],
    confirm: Annotated[bool, Query()] = False,
) -> PaletteRead:
    """Remove an unlocked swatch from a palette with explicit confirmation."""
    return remove_palette_entry(
        db, tenant=tenant, palette_id=palette_id, entry_id=entry_id, confirm=confirm
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/assets/{asset_id}/sample-pixel",
    response_model=PixelSampleRead,
)
def sample_artwork_pixel_colour(
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    x_norm: Annotated[float, Query(ge=0.0, le=1.0)],
    y_norm: Annotated[float, Query(ge=0.0, le=1.0)],
    palette_id: Annotated[uuid.UUID | None, Query()] = None,
) -> PixelSampleRead:
    """Inspect the exact original full-resolution pixel colour, 5x5 loupe, and closest swatch."""
    return sample_job_artwork_pixel(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        asset_id=asset_id,
        x_norm=x_norm,
        y_norm=y_norm,
        palette_id=palette_id,
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/plates",
    response_model=PalettePlateInventoryRead,
)
def read_palette_plate_inventory(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    cleanup_px: Annotated[int, Query(ge=0, le=250)] = 0,
    choke_px: Annotated[int, Query(ge=0, le=6)] = 1,
) -> PalettePlateInventoryRead:
    """Return per-plate ink coverage, connected island count, speckles, and underbase metrics."""
    return get_palette_plate_inventory(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        cleanup_px=cleanup_px,
        choke_px=choke_px,
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/composite-preview"
)
def stream_palette_composite_preview(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    cleanup_px: Annotated[int, Query(ge=0, le=250)] = 0,
) -> Response:
    """Render reduced-colour quantized composite PNG using active palette swatches."""
    png_bytes, _ = render_palette_visual_preview(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        mode="composite",
        cleanup_px=cleanup_px,
    )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/plate-preview")
def stream_palette_plate_overlay_preview(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    entry_id: Annotated[uuid.UUID | None, Query()] = None,
    view_mode: Annotated[
        Literal[
            "overlay",
            "film_positive",
            "cutout_color",
            "underbase_film",
            "error_heatmap",
        ],
        Query(),
    ] = "overlay",
    cleanup_px: Annotated[int, Query(ge=0, le=250)] = 0,
    choke_px: Annotated[int, Query(ge=0, le=6)] = 1,
    halftone: Annotated[bool, Query()] = False,
    halftone_lpi: Annotated[int, Query(ge=25, le=85)] = 45,
) -> Response:
    """
    Render aligned PNG overlay, film positive (with optional halftone), underbase, or ΔE heatmap.
    """
    if view_mode not in ("underbase_film", "error_heatmap") and entry_id is None:
        raise BadRequestError(
            code="MISSING_ENTRY_ID",
            message=(
                "Query parameter 'entry_id' is required unless view_mode is "
                "'underbase_film' or 'error_heatmap'."
            ),
        )
    png_bytes, matched_pct = render_palette_visual_preview(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        mode="plate",
        view_mode=view_mode,
        entry_id=entry_id,
        cleanup_px=cleanup_px,
        choke_px=choke_px,
        halftone=halftone,
        halftone_lpi=halftone_lpi,
    )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Plate-Matched-Percent": f"{matched_pct or 0.0:.2f}",
            "Access-Control-Expose-Headers": "X-Plate-Matched-Percent",
        },
    )


@router.get("/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/plate-svg")
def stream_palette_plate_svg(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    entry_id: Annotated[uuid.UUID, Query()],
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    cleanup_px: Annotated[int, Query(ge=0, le=250)] = 0,
) -> Response:
    """Vectorize one isolated colour plate into clean SVG contours."""
    svg_text = render_palette_plate_svg(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        entry_id=entry_id,
        cleanup_px=cleanup_px,
    )
    return Response(
        content=svg_text.encode("utf-8"),
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/palettes/{palette_id}/export-zip",
    dependencies=[
        Depends(
            rate_limit(
                "export:palette_zip",
                limit_attr="export_rate_limit_requests",
                window_attr="export_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def download_palette_separation_zip(
    job_id: uuid.UUID,
    palette_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.EXPORT_DOWNLOAD))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    cleanup_px: Annotated[int, Query(ge=0, le=250)] = 0,
    choke_px: Annotated[int, Query(ge=0, le=6)] = 1,
    include_underbase: Annotated[bool, Query()] = True,
    include_vectors: Annotated[bool, Query()] = True,
) -> Response:
    """Download separation archive containing PNG films, cutouts, SVG vectors & JSON manifest."""
    zip_bytes, filename = export_palette_separation_zip(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        palette_id=palette_id,
        cleanup_px=cleanup_px,
        choke_px=choke_px,
        include_underbase=include_underbase,
        include_vectors=include_vectors,
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": attachment_disposition(filename),
            "X-Content-Type-Options": "nosniff",
        },
    )
