"""Organization-scoped HTTP endpoints for Phase 10/11 preflight validation & export delivery."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.dependencies.auth import (
    TenantContext,
    get_current_auth_context,
    get_tenant_context,
    require_permission,
)
from app.api.responses import attachment_disposition
from app.core.config import Settings, get_settings
from app.core.enums import ExportFormat, PermissionCode
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.schemas.quality import (
    ExportCreate,
    ExportDownloadLinkRead,
    ExportRead,
    ExportSizePreviewRead,
    JobExportStateRead,
    PreflightReportRead,
    PreflightRunRequest,
)
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.tasks.dispatcher import TaskDispatcher, get_task_dispatcher
from app.services.workspace.export_service import (
    create_revision_export,
    get_export_detail,
    get_export_size_preview,
    get_job_export_state,
    issue_export_download_link,
    resolve_authorized_export_download,
    retry_failed_export,
)
from app.services.workspace.preflight_service import (
    get_preflight_report,
    list_job_preflight_reports,
    run_revision_preflight,
)

router = APIRouter(tags=["phase11-exports"])


def _storage_dep(settings: Annotated[Settings, Depends(get_settings)]) -> PrivateStorageBackend:
    return get_storage_backend(settings)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/revisions/{revision_id}/preflight",
    response_model=PreflightReportRead,
    status_code=status.HTTP_201_CREATED,
)
def run_job_revision_preflight(
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PREFLIGHT_RUN))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    payload: Annotated[PreflightRunRequest | None, Body()] = None,
) -> PreflightReportRead:
    """Run structural preflight rules on a saved job revision and persist an immutable report."""
    return run_revision_preflight(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        revision_id=revision_id,
        payload=payload,
    )


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/preflight-reports",
    response_model=list[PreflightReportRead],
)
def read_job_preflight_reports(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    revision_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[PreflightReportRead]:
    """List saved preflight reports for a job (optionally scoped to one revision)."""
    return list_job_preflight_reports(db, tenant=tenant, job_id=job_id, revision_id=revision_id)


@router.get(
    "/organizations/{organization_id}/preflight-reports/{report_id}",
    response_model=PreflightReportRead,
)
def read_preflight_report(
    report_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> PreflightReportRead:
    """Return one tenant-scoped PreflightReport record."""
    return get_preflight_report(db, tenant=tenant, report_id=report_id)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/exports",
    response_model=JobExportStateRead,
)
def read_job_export_state(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobExportStateRead:
    """Return job revisions, latest preflight report, enabled export options, and export list."""
    return get_job_export_state(db, tenant=tenant, job_id=job_id, settings=settings)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/exports/size-preview",
    response_model=ExportSizePreviewRead,
)
def read_job_export_size_preview(
    job_id: uuid.UUID,
    revision_id: Annotated[uuid.UUID, Query()],
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    export_format: Annotated[ExportFormat, Query()] = ExportFormat.PSD_LAYERED,
    source_dpi_override: Annotated[float | None, Query(ge=10.0, le=2540.0)] = None,
    include_psd_layered: Annotated[bool, Query()] = False,
    include_psd_multichannel: Annotated[bool, Query()] = False,
    include_tiff_screens: Annotated[bool, Query()] = False,
    include_png_plates: Annotated[bool, Query()] = False,
) -> ExportSizePreviewRead:
    """Return calculated pixel dimensions and memory/format limits for Original/300/600/1200 dpi."""
    return get_export_size_preview(
        db,
        tenant=tenant,
        settings=settings,
        job_id=job_id,
        revision_id=revision_id,
        export_format=export_format,
        source_dpi_override=source_dpi_override,
        include_psd_layered=include_psd_layered,
        include_psd_multichannel=include_psd_multichannel,
        include_tiff_screens=include_tiff_screens,
        include_png_plates=include_png_plates,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/exports",
    response_model=ExportRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(
            rate_limit(
                "export:create",
                limit_attr="export_rate_limit_requests",
                window_attr="export_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def enqueue_job_export(
    job_id: uuid.UUID,
    payload: ExportCreate,
    background_tasks: BackgroundTasks,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.EXPORT_CREATE))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ExportRead:
    """Validate revision state, preflight gate, and export options, then enqueue background task."""
    return create_revision_export(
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
    "/organizations/{organization_id}/exports/{export_id}",
    response_model=ExportRead,
)
def read_export_detail(
    export_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExportRead:
    """Poll export status, progress stage, manifest summary, and deliverable metadata."""
    return get_export_detail(db, tenant=tenant, export_id=export_id, settings=settings)


@router.post(
    "/organizations/{organization_id}/exports/{export_id}/retry",
    response_model=ExportRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(
            rate_limit(
                "export:retry",
                limit_attr="export_rate_limit_requests",
                window_attr="export_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def retry_job_export(
    export_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.EXPORT_CREATE))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    dispatcher: Annotated[TaskDispatcher, Depends(get_task_dispatcher)],
) -> ExportRead:
    """Retry a failed export safely by queueing a new export record preserving history."""
    return retry_failed_export(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        dispatcher=dispatcher,
        export_id=export_id,
        background_tasks=background_tasks,
    )


@router.post(
    "/organizations/{organization_id}/exports/{export_id}/download-link",
    response_model=ExportDownloadLinkRead,
    dependencies=[
        Depends(
            rate_limit(
                "export:download_link",
                limit_attr="export_rate_limit_requests",
                window_attr="export_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def create_export_download_link(
    export_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.EXPORT_DOWNLOAD))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExportDownloadLinkRead:
    """Issue a short-lived signed download URL tied to organization, export, and member."""
    return issue_export_download_link(
        db,
        tenant=tenant,
        settings=settings,
        export_id=export_id,
    )


@router.get(
    "/organizations/{organization_id}/exports/{export_id}/download",
    dependencies=[
        Depends(
            rate_limit(
                "export:download",
                limit_attr="export_rate_limit_requests",
                window_attr="export_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def download_export_deliverable(
    organization_id: uuid.UUID,
    export_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    token: Annotated[str | None, Query()] = None,
) -> StreamingResponse:
    """
    Stream finished private export deliverable via authenticated EXPORT_DOWNLOAD session OR a valid
    short-lived HMAC-signed download token with active membership verification.
    """
    tenant: TenantContext | None = None
    if token is None:
        auth = get_current_auth_context(request=request, db=db, settings=settings)
        tenant = get_tenant_context(organization_id=organization_id, auth=auth, db=db)

    chunks, media_type, filename, byte_size = resolve_authorized_export_download(
        db,
        settings=settings,
        storage=storage,
        organization_id=organization_id,
        export_id=export_id,
        tenant=tenant,
        signed_token=token,
    )
    return StreamingResponse(
        chunks,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": attachment_disposition(filename),
            "Content-Length": str(byte_size),
            "X-Content-Type-Options": "nosniff",
        },
    )
