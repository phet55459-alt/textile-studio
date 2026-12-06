"""Organization-scoped HTTP endpoints for Phase 12 revision history and non-destructive restore."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import TenantContext, require_permission
from app.core.config import Settings, get_settings
from app.core.enums import PermissionCode
from app.db.session import get_db
from app.schemas.revision import (
    JobRevisionsStateRead,
    RevisionDetailRead,
    RevisionRestoreRequest,
    RevisionRestoreResponse,
)
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.workspace.revisions_service import (
    get_revision_detail,
    list_job_revisions,
    restore_job_revision,
)

router = APIRouter(tags=["phase12-revisions"])


def _storage_dep(settings: Annotated[Settings, Depends(get_settings)]) -> PrivateStorageBackend:
    return get_storage_backend(settings)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/revisions",
    response_model=JobRevisionsStateRead,
)
def read_job_revisions(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> JobRevisionsStateRead:
    """List ordered revision history and active revision markers for a job."""
    return list_job_revisions(db, tenant=tenant, job_id=job_id)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/revisions/{revision_id}",
    response_model=RevisionDetailRead,
)
def read_job_revision_detail(
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.ARTWORK_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> RevisionDetailRead:
    """Return full inspection details for a specific revision."""
    return get_revision_detail(db, tenant=tenant, job_id=job_id, revision_id=revision_id)


@router.post(
    "/organizations/{organization_id}/jobs/{job_id}/revisions/{revision_id}/restore",
    response_model=RevisionRestoreResponse,
    status_code=status.HTTP_201_CREATED,
)
def restore_job_revision_endpoint(
    job_id: uuid.UUID,
    revision_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.REVISION_SAVE))],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[PrivateStorageBackend, Depends(_storage_dep)],
    payload: Annotated[RevisionRestoreRequest | None, Body()] = None,
) -> RevisionRestoreResponse:
    """Non-destructively restore an earlier revision as a brand-new active revision."""
    return restore_job_revision(
        db,
        tenant=tenant,
        storage=storage,
        job_id=job_id,
        revision_id=revision_id,
        payload=payload,
    )
