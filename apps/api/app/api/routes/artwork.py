"""Organization-scoped routes for artwork upload, private preview streaming, and asset lifecycle."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import StreamingResponse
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
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.schemas.workspace import JobDetailRead, UploadConfigRead
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.workspace.artwork_service import (
    get_upload_config,
    prepare_asset_download,
    remove_job_artwork,
    retry_asset_preview,
    upload_job_artwork,
)

router = APIRouter(tags=["artwork-assets"])


def _storage_dep(settings: Annotated[Settings, Depends(get_settings)]) -> PrivateStorageBackend:
    return get_storage_backend(settings)


@router.get("/artwork/config", response_model=UploadConfigRead)
def read_upload_config(
    _auth: Annotated[AuthContext, Depends(get_current_auth_context)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UploadConfigRead:
    """Return configured upload limits and provisionally supported artwork formats."""
    return get_upload_config(settings)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/artwork",
    response_model=JobDetailRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                "upload:artwork",
                limit_attr="upload_rate_limit_requests",
                window_attr="upload_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
async def upload_artwork_to_job(
    job_id: uuid.UUID,
    file: Annotated[UploadFile, File(...)],
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_UPLOAD))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    replace: Annotated[bool, Query()] = False,
) -> JobDetailRead:
    """Validate, stream to private storage, inspect, and preview source artwork for a job."""
    return await upload_job_artwork(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        upload_file=file,
        replace=replace,
    )


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/assets/{asset_id}/retry-preview",
    response_model=JobDetailRead,
    dependencies=[
        Depends(
            rate_limit(
                "upload:preview_retry",
                limit_attr="upload_rate_limit_requests",
                window_attr="upload_rate_limit_window_seconds",
                scope_org_path=True,
            )
        )
    ],
)
def retry_artwork_preview(
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_UPLOAD))],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> JobDetailRead:
    """Regenerate failed or missing thumbnail preview from the immutable source original."""
    return retry_asset_preview(
        db,
        tenant=tenant,
        settings=settings,
        storage=storage,
        job_id=job_id,
        asset_id=asset_id,
    )


@router.delete(
    "/organizations/{organization_id}/jobs/{job_id}/assets/{asset_id}",
    response_model=JobDetailRead,
)
def remove_artwork_from_job(
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_UPLOAD))],
    db: Annotated[Session, Depends(get_db)],
) -> JobDetailRead:
    """Detach source artwork from the active job while preserving original source history."""
    return remove_job_artwork(db, tenant=tenant, job_id=job_id, asset_id=asset_id)


@router.get("/organizations/{organization_id}/jobs/{job_id}/assets/{asset_id}/preview")
def stream_artwork_preview(
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> StreamingResponse:
    """Stream derived PNG thumbnail preview strictly to authorized organization members."""
    stream, mime_type, _filename = prepare_asset_download(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        asset_id=asset_id,
        variant="preview",
    )
    return StreamingResponse(
        stream,
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/organizations/{organization_id}/jobs/{job_id}/assets/{asset_id}/download")
def download_artwork_source(
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
) -> StreamingResponse:
    """Stream preserved source artwork with attachment headers and audit logging."""
    stream, mime_type, filename = prepare_asset_download(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        asset_id=asset_id,
        variant="source",
    )
    return StreamingResponse(
        stream,
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": attachment_disposition(filename),
        },
    )
