"""Organization-scoped project, job, dashboard, and activity API routes."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import TenantContext, require_permission
from app.core.enums import JobStatus, PermissionCode, ProjectStatus
from app.db.session import get_db
from app.schemas.workspace import (
    ActivityEventRead,
    AssigneeOptionRead,
    DashboardSummaryResponse,
    JobCreateInProject,
    JobDetailRead,
    JobProgress,
    JobUpdateRequest,
    PaginatedJobsResponse,
    PaginatedProjectsResponse,
    ProjectCreate,
    ProjectDetailRead,
    ProjectSummaryRead,
    ProjectUpdate,
)
from app.services.workspace.projects_service import (
    JobSortOption,
    ProjectSortOption,
    create_job_in_project,
    create_project,
    delete_job,
    delete_project,
    get_dashboard_summary,
    get_job_detail,
    get_project_detail,
    list_assignees,
    list_job_activity,
    list_jobs,
    list_project_activity,
    list_projects,
    update_job,
    update_project,
)

router = APIRouter(tags=["projects-and-jobs"])


@router.get(
    "/organizations/{organization_id}/dashboard",
    response_model=DashboardSummaryResponse,
)
def get_organization_dashboard(
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_DASHBOARD_VIEW))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardSummaryResponse:
    """Return real database-backed project, job, and activity summaries."""
    return get_dashboard_summary(db, tenant=tenant)


@router.get(
    "/organizations/{organization_id}/assignees",
    response_model=list[AssigneeOptionRead],
)
def list_organization_assignees(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> list[AssigneeOptionRead]:
    """List active organization members eligible for job assignment."""
    return list_assignees(db, tenant=tenant)


@router.get(
    "/organizations/{organization_id}/projects",
    response_model=PaginatedProjectsResponse,
)
def list_organization_projects(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query(max_length=120)] = None,
    project_status: Annotated[ProjectStatus | None, Query(alias="status")] = None,
    sort: Annotated[ProjectSortOption, Query()] = ProjectSortOption.UPDATED_DESC,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedProjectsResponse:
    """Search, filter, sort, and paginate projects in the organization."""
    return list_projects(
        db,
        tenant=tenant,
        q=q,
        status=project_status,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/organizations/{organization_id}/projects",
    response_model=ProjectSummaryRead,
    status_code=status.HTTP_201_CREATED,
)
def create_organization_project(
    payload: ProjectCreate,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_CREATE))],
    db: Annotated[Session, Depends(get_db)],
) -> ProjectSummaryRead:
    """Create a new project inside the active organization."""
    return create_project(db, tenant=tenant, payload=payload)


@router.get(
    "/organizations/{organization_id}/projects/{project_id}",
    response_model=ProjectDetailRead,
)
def get_organization_project(
    project_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> ProjectDetailRead:
    """Return full detail and jobs list for a single project."""
    return get_project_detail(db, tenant=tenant, project_id=project_id)


@router.patch(
    "/organizations/{organization_id}/projects/{project_id}",
    response_model=ProjectSummaryRead,
)
def update_organization_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_UPDATE))],
    db: Annotated[Session, Depends(get_db)],
) -> ProjectSummaryRead:
    """Edit project metadata or archive/restore a project."""
    return update_project(db, tenant=tenant, project_id=project_id, payload=payload)


@router.delete(
    "/organizations/{organization_id}/projects/{project_id}",
)
def delete_organization_project(
    project_id: uuid.UUID,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_SETTINGS_MANAGE))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    """Permanently delete a project and its jobs (Owner/Admin only)."""
    return delete_project(db, tenant=tenant, project_id=project_id)


@router.get(
    "/organizations/{organization_id}/projects/{project_id}/activity",
    response_model=list[ActivityEventRead],
)
def get_project_activity_log(
    project_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=30, ge=1, le=100),
) -> list[ActivityEventRead]:
    """List activity timeline events scoped to a project and its jobs."""
    return list_project_activity(db, tenant=tenant, project_id=project_id, limit=limit)


@router.get(
    "/organizations/{organization_id}/jobs",
    response_model=PaginatedJobsResponse,
)
def list_organization_jobs(
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
    progress: Annotated[list[JobProgress] | None, Query(max_length=4)] = None,
    sort: Annotated[JobSortOption, Query()] = JobSortOption.UPDATED_DESC,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedJobsResponse:
    """Search, filter, sort, and paginate production jobs across the organization.

    `progress` (repeatable) filters by Studio progress: new, colours_confirmed,
    screens_ready or exported.
    """
    return list_jobs(
        db,
        tenant=tenant,
        project_id=project_id,
        q=q,
        status=job_status,
        progress=set(progress) if progress else None,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/organizations/{organization_id}/projects/{project_id}/jobs",
    response_model=JobDetailRead,
    status_code=status.HTTP_201_CREATED,
)
def create_organization_job(
    project_id: uuid.UUID,
    payload: JobCreateInProject,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_CREATE))],
    db: Annotated[Session, Depends(get_db)],
) -> JobDetailRead:
    """Create a production job inside a project."""
    return create_job_in_project(db, tenant=tenant, project_id=project_id, payload=payload)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}",
    response_model=JobDetailRead,
)
def get_organization_job(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> JobDetailRead:
    """Fetch detailed job metadata, owner/assignee, linked assets, and role transitions."""
    return get_job_detail(db, tenant=tenant, job_id=job_id)


@router.patch(
    "/organizations/{organization_id}/jobs/{job_id}",
    response_model=JobDetailRead,
)
def update_organization_job(
    job_id: uuid.UUID,
    payload: JobUpdateRequest,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
) -> JobDetailRead:
    """Update job metadata/assignee or perform a validated status transition."""
    return update_job(db, tenant=tenant, job_id=job_id, payload=payload)


@router.delete(
    "/organizations/{organization_id}/jobs/{job_id}",
)
def delete_organization_job(
    job_id: uuid.UUID,
    tenant: Annotated[
        TenantContext, Depends(require_permission(PermissionCode.ORG_SETTINGS_MANAGE))
    ],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    """Permanently delete a job (Owner/Admin only)."""
    return delete_job(db, tenant=tenant, job_id=job_id)


@router.get(
    "/organizations/{organization_id}/jobs/{job_id}/activity",
    response_model=list[ActivityEventRead],
)
def get_job_activity_log(
    job_id: uuid.UUID,
    tenant: Annotated[TenantContext, Depends(require_permission(PermissionCode.PROJECT_VIEW))],
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=30, ge=1, le=100),
) -> list[ActivityEventRead]:
    """List activity timeline events recorded for a specific job."""
    return list_job_activity(db, tenant=tenant, job_id=job_id, limit=limit)
