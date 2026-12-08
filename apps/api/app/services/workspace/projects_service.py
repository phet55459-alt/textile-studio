"""Domain services for organization-scoped projects, jobs, dashboard summaries, and activity."""

import math
import uuid
from collections.abc import Set as AbstractSet
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, case, exists, func, not_, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import TenantContext
from app.core.enums import (
    AssetType,
    AuditAction,
    JobStatus,
    MembershipStatus,
    PermissionCode,
    ProcessingStatus,
    ProjectStatus,
    RevisionStatus,
)
from app.core.errors import BadRequestError, ForbiddenError, NotFoundError
from app.models.audit import AuditEvent
from app.models.identity import OrganizationMembership, User
from app.models.processing import Palette, Revision
from app.models.quality import Export
from app.models.separation import SeparationSet
from app.models.workspace import ArtworkAsset, Job, Project
from app.schemas.workspace import (
    ActivityEventRead,
    ArtworkAssetRead,
    AssigneeOptionRead,
    DashboardStatusCounts,
    DashboardSummaryResponse,
    JobCreateInProject,
    JobDetailRead,
    JobProgress,
    JobSummaryRead,
    JobUpdateRequest,
    PaginatedJobsResponse,
    PaginatedProjectsResponse,
    ProjectCreate,
    ProjectDetailRead,
    ProjectSummaryRead,
    ProjectUpdate,
    UserSummaryRead,
)
from app.services.audit import record_audit_event


class ProjectSortOption(StrEnum):
    """Supported sort orders for organization projects listing."""

    UPDATED_DESC = "updated_desc"
    UPDATED_ASC = "updated_asc"
    NAME_ASC = "name_asc"
    NAME_DESC = "name_desc"
    CREATED_DESC = "created_desc"
    CREATED_ASC = "created_asc"
    JOB_COUNT_DESC = "job_count_desc"


class JobSortOption(StrEnum):
    """Supported sort orders for organization jobs listing."""

    UPDATED_DESC = "updated_desc"
    UPDATED_ASC = "updated_asc"
    NAME_ASC = "name_asc"
    NAME_DESC = "name_desc"
    CREATED_DESC = "created_desc"
    STATUS_ASC = "status_asc"


ALLOWED_JOB_STATUS_TRANSITIONS: dict[JobStatus, tuple[JobStatus, ...]] = {
    JobStatus.DRAFT: (JobStatus.PROCESSING, JobStatus.NEEDS_REVIEW, JobStatus.ARCHIVED),
    JobStatus.PROCESSING: (JobStatus.DRAFT, JobStatus.NEEDS_REVIEW, JobStatus.ARCHIVED),
    JobStatus.NEEDS_REVIEW: (JobStatus.DRAFT, JobStatus.APPROVED, JobStatus.ARCHIVED),
    JobStatus.APPROVED: (JobStatus.EXPORTED, JobStatus.DRAFT, JobStatus.ARCHIVED),
    JobStatus.EXPORTED: (JobStatus.ARCHIVED, JobStatus.DRAFT),
    JobStatus.ARCHIVED: (JobStatus.DRAFT,),
}

PROJECT_JOB_ACTIVITY_ACTIONS: frozenset[AuditAction] = frozenset(
    {
        AuditAction.PROJECT_CREATED,
        AuditAction.PROJECT_UPDATED,
        AuditAction.PROJECT_ARCHIVED,
        AuditAction.PROJECT_RESTORED,
        AuditAction.PROJECT_DELETED,
        AuditAction.JOB_CREATED,
        AuditAction.JOB_UPDATED,
        AuditAction.JOB_STATUS_CHANGED,
        AuditAction.JOB_DELETED,
        AuditAction.ARTWORK_UPLOADED,
        AuditAction.ARTWORK_REPLACED,
        AuditAction.ARTWORK_REMOVED,
        AuditAction.ARTWORK_PREVIEW_REGENERATED,
        AuditAction.ANALYSIS_STARTED,
        AuditAction.ANALYSIS_SUCCEEDED,
        AuditAction.ANALYSIS_FAILED,
        AuditAction.PALETTE_UPDATED,
        AuditAction.PALETTE_MERGED,
        AuditAction.SEPARATION_STARTED,
        AuditAction.SEPARATION_SUCCEEDED,
        AuditAction.SEPARATION_FAILED,
        AuditAction.SEPARATION_CANCELLED,
        AuditAction.PLATE_UPDATED,
        AuditAction.PLATE_EDITED,
        AuditAction.EDIT_UNDONE,
        AuditAction.EDIT_REDONE,
        AuditAction.REVISION_SAVED,
        AuditAction.REVISION_RESTORED,
        AuditAction.REVISION_DISCARDED,
        AuditAction.REVISION_SUBMITTED,
        AuditAction.REVISION_APPROVED,
        AuditAction.REVISION_REJECTED,
        AuditAction.PREFLIGHT_RUN,
        AuditAction.EXPORT_CREATED,
        AuditAction.EXPORT_DOWNLOADED,
    }
)


def _has_transition_permission(
    *,
    current: JobStatus,
    target: JobStatus,
    permissions: AbstractSet[PermissionCode],
) -> bool:
    """Evaluate whether a user's permission set allows a job status transition."""
    if target == JobStatus.APPROVED:
        return PermissionCode.REVIEW_DECIDE in permissions
    if target == JobStatus.EXPORTED:
        return PermissionCode.EXPORT_CREATE in permissions
    if current == JobStatus.NEEDS_REVIEW and target == JobStatus.DRAFT:
        return (
            PermissionCode.PROJECT_UPDATE in permissions
            or PermissionCode.REVIEW_DECIDE in permissions
        )
    return PermissionCode.PROJECT_UPDATE in permissions


def compute_allowed_next_statuses(
    current: JobStatus,
    permissions: AbstractSet[PermissionCode],
) -> list[JobStatus]:
    """Return valid next statuses permitted for the acting role."""
    candidates = ALLOWED_JOB_STATUS_TRANSITIONS.get(current, ())
    return [
        target
        for target in candidates
        if _has_transition_permission(current=current, target=target, permissions=permissions)
    ]


def _user_summary(user: User | None) -> UserSummaryRead | None:
    if user is None:
        return None
    return UserSummaryRead(id=user.id, full_name=user.full_name, email=user.email)


def _validate_org_assignee(
    db: Session,
    *,
    organization_id: uuid.UUID,
    assigned_to_id: uuid.UUID,
) -> User:
    membership = db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == assigned_to_id,
            OrganizationMembership.status == MembershipStatus.ACTIVE,
        )
        .options(selectinload(OrganizationMembership.user))
    )
    if membership is None or membership.user is None or not membership.user.is_active:
        raise BadRequestError(
            code="INVALID_ASSIGNEE",
            message="Assignee must be an active member of this organization.",
        )
    return membership.user


def _get_scoped_project(
    db: Session,
    *,
    organization_id: uuid.UUID,
    project_id: uuid.UUID,
) -> Project:
    project = db.scalar(
        select(Project)
        .where(
            Project.id == project_id,
            Project.organization_id == organization_id,
        )
        .options(selectinload(Project.created_by))
    )
    if project is None:
        raise NotFoundError(code="PROJECT_NOT_FOUND", message="Project was not found.")
    return project


def _get_scoped_job(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
) -> Job:
    job = db.scalar(
        select(Job)
        .where(
            Job.id == job_id,
            Job.organization_id == organization_id,
        )
        .options(
            selectinload(Job.project),
            selectinload(Job.created_by),
            selectinload(Job.assigned_to),
        )
    )
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job was not found.")
    return job


def _load_project_stats_map(
    db: Session,
    *,
    organization_id: uuid.UUID,
    project_ids: list[uuid.UUID],
) -> dict[uuid.UUID, tuple[int, int, int, int, datetime | None]]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(
            Job.project_id,
            func.count(Job.id).label("job_count"),
            func.sum(case((Job.status != JobStatus.ARCHIVED, 1), else_=0)).label(
                "active_job_count"
            ),
            func.sum(case((Job.status == JobStatus.NEEDS_REVIEW, 1), else_=0)).label(
                "needs_review_count"
            ),
            func.sum(
                case((Job.status.in_((JobStatus.APPROVED, JobStatus.EXPORTED)), 1), else_=0)
            ).label("approved_or_exported_count"),
            func.max(Job.updated_at).label("last_job_activity_at"),
        )
        .where(
            Job.organization_id == organization_id,
            Job.project_id.in_(project_ids),
        )
        .group_by(Job.project_id)
    ).all()
    return {
        row.project_id: (
            int(row.job_count or 0),
            int(row.active_job_count or 0),
            int(row.needs_review_count or 0),
            int(row.approved_or_exported_count or 0),
            row.last_job_activity_at,
        )
        for row in rows
    }


def _load_asset_counts_map(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_ids: list[uuid.UUID],
) -> dict[uuid.UUID, int]:
    if not job_ids:
        return {}
    rows = db.execute(
        select(
            ArtworkAsset.job_id,
            func.count(ArtworkAsset.id).label("asset_count"),
        )
        .where(
            ArtworkAsset.organization_id == organization_id,
            ArtworkAsset.job_id.in_(job_ids),
            ArtworkAsset.is_active.is_(True),
            ArtworkAsset.asset_type != AssetType.SOURCE_PREVIEW,
        )
        .group_by(ArtworkAsset.job_id)
    ).all()
    return {row.job_id: int(row.asset_count or 0) for row in rows}


def _serialize_project_summaries(
    db: Session,
    *,
    organization_id: uuid.UUID,
    projects: list[Project],
) -> list[ProjectSummaryRead]:
    stats_map = _load_project_stats_map(
        db,
        organization_id=organization_id,
        project_ids=[p.id for p in projects],
    )
    items: list[ProjectSummaryRead] = []
    for project in projects:
        job_count, active_count, review_count, approved_count, last_activity = stats_map.get(
            project.id, (0, 0, 0, 0, None)
        )
        items.append(
            ProjectSummaryRead(
                id=project.id,
                organization_id=project.organization_id,
                name=project.name,
                customer_reference=project.customer_reference,
                description=project.description,
                status=project.status,
                created_by_id=project.created_by_id,
                created_by=_user_summary(project.created_by),
                created_at=project.created_at,
                updated_at=project.updated_at,
                job_count=job_count,
                active_job_count=active_count,
                needs_review_count=review_count,
                approved_or_exported_count=approved_count,
                last_job_activity_at=last_activity,
            )
        )
    return items


def _progress_filter(organization_id: uuid.UUID, wanted: AbstractSet[str]) -> ColumnElement[bool]:
    """SQL condition matching jobs whose Studio progress is one of `wanted`.

    Uses the same precedence as `_load_progress_map`: exported, then screens ready, then
    colours confirmed, else new.
    """
    is_exported = exists().where(
        Export.organization_id == organization_id,
        Export.job_id == Job.id,
        Export.status == ProcessingStatus.SUCCEEDED,
    )
    is_separated = exists().where(
        SeparationSet.organization_id == organization_id,
        SeparationSet.job_id == Job.id,
    )
    is_confirmed = exists().where(
        Palette.organization_id == organization_id,
        Palette.job_id == Job.id,
        Palette.is_confirmed.is_(True),
    )
    by_stage: dict[str, ColumnElement[bool]] = {
        "exported": is_exported,
        "screens_ready": and_(not_(is_exported), is_separated),
        "colours_confirmed": and_(not_(is_exported), not_(is_separated), is_confirmed),
        "new": and_(not_(is_exported), not_(is_separated), not_(is_confirmed)),
    }
    return or_(*(by_stage[stage] for stage in sorted(wanted) if stage in by_stage))


def _load_progress_map(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_ids: list[uuid.UUID],
) -> dict[uuid.UUID, JobProgress]:
    """Studio progress per job in three batched queries (no per-job lookups)."""
    if not job_ids:
        return {}
    exported = set(
        db.scalars(
            select(Export.job_id)
            .where(
                Export.organization_id == organization_id,
                Export.job_id.in_(job_ids),
                Export.status == ProcessingStatus.SUCCEEDED,
            )
            .distinct()
        )
    )
    separated = set(
        db.scalars(
            select(SeparationSet.job_id)
            .where(
                SeparationSet.organization_id == organization_id,
                SeparationSet.job_id.in_(job_ids),
            )
            .distinct()
        )
    )
    confirmed = set(
        db.scalars(
            select(Palette.job_id)
            .where(
                Palette.organization_id == organization_id,
                Palette.job_id.in_(job_ids),
                Palette.is_confirmed.is_(True),
            )
            .distinct()
        )
    )
    return {
        jid: (
            "exported"
            if jid in exported
            else "screens_ready"
            if jid in separated
            else "colours_confirmed"
            if jid in confirmed
            else "new"
        )
        for jid in job_ids
    }


def _serialize_job_summaries(
    db: Session,
    *,
    organization_id: uuid.UUID,
    jobs: list[Job],
    permissions: AbstractSet[PermissionCode],
) -> list[JobSummaryRead]:
    asset_counts = _load_asset_counts_map(
        db,
        organization_id=organization_id,
        job_ids=[j.id for j in jobs],
    )
    progress = _load_progress_map(
        db,
        organization_id=organization_id,
        job_ids=[j.id for j in jobs],
    )
    items: list[JobSummaryRead] = []
    for job in jobs:
        items.append(
            JobSummaryRead(
                id=job.id,
                organization_id=job.organization_id,
                project_id=job.project_id,
                project_name=job.project.name if job.project else "Unknown Project",
                project_status=job.project.status if job.project else ProjectStatus.ACTIVE,
                name=job.name,
                customer_reference=job.customer_reference,
                workflow_type=job.workflow_type,
                status=job.status,
                notes=job.notes,
                source_asset_id=job.source_asset_id,
                current_revision_id=job.current_revision_id,
                created_by_id=job.created_by_id,
                assigned_to_id=job.assigned_to_id,
                created_by=_user_summary(job.created_by),
                assigned_to=_user_summary(job.assigned_to),
                asset_count=asset_counts.get(job.id, 0),
                allowed_next_statuses=compute_allowed_next_statuses(job.status, permissions),
                progress=progress.get(job.id, "new"),
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
        )
    return items


def _serialize_activity_events(
    db: Session,
    *,
    events: list[AuditEvent],
) -> list[ActivityEventRead]:
    actor_ids = sorted({ev.actor_user_id for ev in events if ev.actor_user_id is not None})
    users_by_id: dict[uuid.UUID, User] = {}
    if actor_ids:
        users = db.scalars(select(User).where(User.id.in_(actor_ids))).all()
        users_by_id = {u.id: u for u in users}

    serialized: list[ActivityEventRead] = []
    for ev in events:
        actor = users_by_id.get(ev.actor_user_id) if ev.actor_user_id else None
        serialized.append(
            ActivityEventRead(
                id=ev.id,
                organization_id=ev.organization_id,
                actor_user_id=ev.actor_user_id,
                actor_name=actor.full_name if actor else None,
                actor_email=actor.email if actor else None,
                actor_type=ev.actor_type.value,
                action=ev.action.value,
                entity_type=ev.entity_type,
                entity_id=ev.entity_id,
                outcome=ev.outcome.value,
                metadata_json=ev.metadata_json or {},
                created_at=ev.created_at,
            )
        )
    return serialized


def list_projects(
    db: Session,
    *,
    tenant: TenantContext,
    q: str | None = None,
    status: ProjectStatus | None = None,
    sort: ProjectSortOption = ProjectSortOption.UPDATED_DESC,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedProjectsResponse:
    """List paginated projects in the tenant organization with search, filter, and sort."""
    org_id = tenant.organization.id
    filters: list[Any] = [Project.organization_id == org_id]
    if status is not None:
        filters.append(Project.status == status)
    if q and q.strip():
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Project.name.ilike(term),
                Project.customer_reference.ilike(term),
                Project.description.ilike(term),
            )
        )

    total = int(db.scalar(select(func.count(Project.id)).where(*filters)) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    effective_page = min(page, total_pages) if total_pages > 0 else 1
    offset = (effective_page - 1) * page_size

    stmt = select(Project).where(*filters).options(selectinload(Project.created_by))
    if sort == ProjectSortOption.JOB_COUNT_DESC:
        counts_subq = (
            select(Job.project_id, func.count(Job.id).label("job_total"))
            .where(Job.organization_id == org_id)
            .group_by(Job.project_id)
            .subquery()
        )
        stmt = stmt.outerjoin(counts_subq, Project.id == counts_subq.c.project_id).order_by(
            func.coalesce(counts_subq.c.job_total, 0).desc(),
            Project.updated_at.desc(),
        )
    elif sort == ProjectSortOption.UPDATED_ASC:
        stmt = stmt.order_by(Project.updated_at.asc(), Project.created_at.asc())
    elif sort == ProjectSortOption.NAME_ASC:
        stmt = stmt.order_by(func.lower(Project.name).asc(), Project.created_at.desc())
    elif sort == ProjectSortOption.NAME_DESC:
        stmt = stmt.order_by(func.lower(Project.name).desc(), Project.created_at.desc())
    elif sort == ProjectSortOption.CREATED_DESC:
        stmt = stmt.order_by(Project.created_at.desc())
    elif sort == ProjectSortOption.CREATED_ASC:
        stmt = stmt.order_by(Project.created_at.asc())
    else:
        stmt = stmt.order_by(Project.updated_at.desc(), Project.created_at.desc())

    rows = list(db.scalars(stmt.offset(offset).limit(page_size)).all())
    items = _serialize_project_summaries(db, organization_id=org_id, projects=rows)
    return PaginatedProjectsResponse(
        items=items,
        total=total,
        page=effective_page,
        page_size=page_size,
        total_pages=total_pages,
    )


def create_project(
    db: Session,
    *,
    tenant: TenantContext,
    payload: ProjectCreate,
) -> ProjectSummaryRead:
    """Create a project inside the active organization and log an audit event."""
    project = Project(
        organization_id=tenant.organization.id,
        name=payload.name,
        customer_reference=payload.customer_reference,
        description=payload.description,
        status=ProjectStatus.ACTIVE,
        created_by_id=tenant.auth.user.id,
    )
    db.add(project)
    db.flush()

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PROJECT_CREATED,
        entity_type="project",
        entity_id=project.id,
        metadata={
            "project_id": str(project.id),
            "project_name": project.name,
            "customer_reference": project.customer_reference,
        },
    )
    db.commit()
    reloaded = _get_scoped_project(
        db, organization_id=tenant.organization.id, project_id=project.id
    )
    return _serialize_project_summaries(
        db, organization_id=tenant.organization.id, projects=[reloaded]
    )[0]


def get_project_detail(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID,
) -> ProjectDetailRead:
    """Fetch a single organization project along with its jobs."""
    project = _get_scoped_project(db, organization_id=tenant.organization.id, project_id=project_id)
    summary = _serialize_project_summaries(
        db, organization_id=tenant.organization.id, projects=[project]
    )[0]
    jobs = list(
        db.scalars(
            select(Job)
            .where(
                Job.organization_id == tenant.organization.id,
                Job.project_id == project.id,
            )
            .options(
                selectinload(Job.project),
                selectinload(Job.created_by),
                selectinload(Job.assigned_to),
            )
            .order_by(Job.updated_at.desc(), Job.created_at.desc())
        ).all()
    )
    job_summaries = _serialize_job_summaries(
        db,
        organization_id=tenant.organization.id,
        jobs=jobs,
        permissions=tenant.permissions,
    )
    return ProjectDetailRead(**summary.model_dump(), jobs=job_summaries)


def update_project(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID,
    payload: ProjectUpdate,
) -> ProjectSummaryRead:
    """Update project metadata or archive/restore status with audit tracking."""
    project = _get_scoped_project(db, organization_id=tenant.organization.id, project_id=project_id)
    changed_fields: list[str] = []

    if "name" in payload.model_fields_set and payload.name is not None:
        if payload.name != project.name:
            project.name = payload.name
            changed_fields.append("name")

    if "customer_reference" in payload.model_fields_set:
        if payload.customer_reference != project.customer_reference:
            project.customer_reference = payload.customer_reference
            changed_fields.append("customer_reference")

    if "description" in payload.model_fields_set:
        if payload.description != project.description:
            project.description = payload.description
            changed_fields.append("description")

    status_changed: tuple[ProjectStatus, ProjectStatus] | None = None
    if "status" in payload.model_fields_set and payload.status is not None:
        if payload.status != project.status:
            status_changed = (project.status, payload.status)
            project.status = payload.status

    if changed_fields:
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.PROJECT_UPDATED,
            entity_type="project",
            entity_id=project.id,
            metadata={
                "project_id": str(project.id),
                "project_name": project.name,
                "changed_fields": changed_fields,
            },
        )

    if status_changed is not None:
        old_status, new_status = status_changed
        action = (
            AuditAction.PROJECT_ARCHIVED
            if new_status == ProjectStatus.ARCHIVED
            else AuditAction.PROJECT_RESTORED
        )
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=action,
            entity_type="project",
            entity_id=project.id,
            metadata={
                "project_id": str(project.id),
                "project_name": project.name,
                "from_status": old_status.value,
                "to_status": new_status.value,
            },
        )

    db.commit()
    reloaded = _get_scoped_project(
        db, organization_id=tenant.organization.id, project_id=project.id
    )
    return _serialize_project_summaries(
        db, organization_id=tenant.organization.id, projects=[reloaded]
    )[0]


def delete_project(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID,
) -> dict[str, str]:
    """Permanently delete a project (cascading jobs) and record deletion audit event."""
    project = _get_scoped_project(db, organization_id=tenant.organization.id, project_id=project_id)
    job_count = int(
        db.scalar(
            select(func.count(Job.id)).where(
                Job.organization_id == tenant.organization.id,
                Job.project_id == project.id,
            )
        )
        or 0
    )

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.PROJECT_DELETED,
        entity_type="project",
        entity_id=project.id,
        metadata={
            "project_id": str(project.id),
            "project_name": project.name,
            "deleted_job_count": job_count,
        },
    )
    db.delete(project)
    db.commit()
    return {"status": "deleted"}


def list_assignees(
    db: Session,
    *,
    tenant: TenantContext,
) -> list[AssigneeOptionRead]:
    """List active organization members eligible for job assignment."""
    rows = list(
        db.scalars(
            select(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == tenant.organization.id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
            )
            .options(
                selectinload(OrganizationMembership.user),
                selectinload(OrganizationMembership.role),
            )
        ).all()
    )
    rows.sort(key=lambda m: m.user.full_name.lower() if m.user else "")
    return [
        AssigneeOptionRead(
            user_id=m.user.id,
            full_name=m.user.full_name,
            email=m.user.email,
            role_key=m.role.key,
            role_name=m.role.name,
        )
        for m in rows
        if m.user is not None and m.user.is_active
    ]


def list_jobs(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID | None = None,
    q: str | None = None,
    status: JobStatus | None = None,
    progress: AbstractSet[JobProgress] | None = None,
    sort: JobSortOption = JobSortOption.UPDATED_DESC,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedJobsResponse:
    """List paginated jobs across the workspace or within one project."""
    org_id = tenant.organization.id
    filters: list[Any] = [Job.organization_id == org_id]
    if project_id is not None:
        filters.append(Job.project_id == project_id)
    if status is not None:
        filters.append(Job.status == status)
    if progress:
        filters.append(_progress_filter(org_id, progress))
    if q and q.strip():
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Job.name.ilike(term),
                Job.customer_reference.ilike(term),
                Job.notes.ilike(term),
            )
        )

    total = int(db.scalar(select(func.count(Job.id)).where(*filters)) or 0)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    effective_page = min(page, total_pages) if total_pages > 0 else 1
    offset = (effective_page - 1) * page_size

    stmt = (
        select(Job)
        .where(*filters)
        .options(
            selectinload(Job.project),
            selectinload(Job.created_by),
            selectinload(Job.assigned_to),
        )
    )
    if sort == JobSortOption.UPDATED_ASC:
        stmt = stmt.order_by(Job.updated_at.asc(), Job.created_at.asc())
    elif sort == JobSortOption.NAME_ASC:
        stmt = stmt.order_by(func.lower(Job.name).asc(), Job.created_at.desc())
    elif sort == JobSortOption.NAME_DESC:
        stmt = stmt.order_by(func.lower(Job.name).desc(), Job.created_at.desc())
    elif sort == JobSortOption.CREATED_DESC:
        stmt = stmt.order_by(Job.created_at.desc())
    elif sort == JobSortOption.STATUS_ASC:
        stmt = stmt.order_by(Job.status.asc(), Job.updated_at.desc())
    else:
        stmt = stmt.order_by(Job.updated_at.desc(), Job.created_at.desc())

    rows = list(db.scalars(stmt.offset(offset).limit(page_size)).all())
    items = _serialize_job_summaries(
        db,
        organization_id=org_id,
        jobs=rows,
        permissions=tenant.permissions,
    )
    return PaginatedJobsResponse(
        items=items,
        total=total,
        page=effective_page,
        page_size=page_size,
        total_pages=total_pages,
    )


def create_job_in_project(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID,
    payload: JobCreateInProject,
) -> JobDetailRead:
    """Create a production job and initial Revision(1) inside an active project."""
    project = _get_scoped_project(db, organization_id=tenant.organization.id, project_id=project_id)
    if project.status == ProjectStatus.ARCHIVED:
        raise BadRequestError(
            code="PROJECT_ARCHIVED",
            message="Restore an archived project before creating new jobs inside it.",
        )

    assignee_user: User | None = None
    if payload.assigned_to_id is not None:
        assignee_user = _validate_org_assignee(
            db,
            organization_id=tenant.organization.id,
            assigned_to_id=payload.assigned_to_id,
        )

    job = Job(
        organization_id=tenant.organization.id,
        project_id=project.id,
        name=payload.name,
        customer_reference=payload.customer_reference,
        workflow_type=payload.workflow_type,
        status=JobStatus.DRAFT,
        notes=payload.notes,
        created_by_id=tenant.auth.user.id,
        assigned_to_id=assignee_user.id if assignee_user else None,
    )
    db.add(job)
    db.flush()

    initial_revision = Revision(
        organization_id=tenant.organization.id,
        job_id=job.id,
        revision_number=1,
        status=RevisionStatus.DRAFT,
        created_by_id=tenant.auth.user.id,
        notes=payload.notes,
        settings_json={
            "change_type": "job_created",
            "change_summary": f'Initialized job "{payload.name}"',
        },
    )
    db.add(initial_revision)
    db.flush()
    job.current_revision_id = initial_revision.id

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.JOB_CREATED,
        entity_type="job",
        entity_id=job.id,
        metadata={
            "project_id": str(project.id),
            "project_name": project.name,
            "job_name": job.name,
            "workflow_type": job.workflow_type.value,
            "assigned_to_id": str(assignee_user.id) if assignee_user else None,
            "assigned_to_name": assignee_user.full_name if assignee_user else None,
        },
    )
    db.commit()
    return get_job_detail(db, tenant=tenant, job_id=job.id)


def serialize_job_detail(
    db: Session,
    *,
    job: Job,
    permissions: AbstractSet[PermissionCode],
) -> JobDetailRead:
    """Build detailed job response including active source, derived assets, and history."""
    summary = _serialize_job_summaries(
        db,
        organization_id=job.organization_id,
        jobs=[job],
        permissions=permissions,
    )[0]
    all_assets = list(
        db.scalars(
            select(ArtworkAsset)
            .where(
                ArtworkAsset.organization_id == job.organization_id,
                ArtworkAsset.job_id == job.id,
            )
            .order_by(ArtworkAsset.created_at.desc())
        ).all()
    )
    active_non_preview = [
        ArtworkAssetRead.model_validate(asset)
        for asset in all_assets
        if asset.is_active and asset.asset_type != AssetType.SOURCE_PREVIEW
    ]
    preserved_sources = [
        ArtworkAssetRead.model_validate(asset)
        for asset in all_assets
        if not asset.is_active and asset.asset_type == AssetType.SOURCE_ORIGINAL
    ]
    source_asset = next(
        (asset for asset in active_non_preview if asset.id == job.source_asset_id),
        next(
            (a for a in active_non_preview if a.asset_type == AssetType.SOURCE_ORIGINAL),
            None,
        ),
    )
    return JobDetailRead(
        **summary.model_dump(),
        source_asset=source_asset,
        assets=active_non_preview,
        preserved_source_assets=preserved_sources,
    )


def get_job_detail(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
) -> JobDetailRead:
    """Return full job detail including owner, assignee, role transitions, and linked assets."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    return serialize_job_detail(db, job=job, permissions=tenant.permissions)


def update_job(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    payload: JobUpdateRequest,
) -> JobDetailRead:
    """Update job metadata/assignee and/or execute a role-validated job status transition."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    metadata_fields = payload.model_fields_set - {"status", "status_reason"}
    if metadata_fields and PermissionCode.PROJECT_UPDATE not in tenant.permissions:
        raise ForbiddenError(
            code="PERMISSION_DENIED",
            message="Your role does not have permission to edit job details.",
        )

    changed_fields: list[str] = []
    if "name" in payload.model_fields_set and payload.name is not None:
        if payload.name != job.name:
            job.name = payload.name
            changed_fields.append("name")

    if "customer_reference" in payload.model_fields_set:
        if payload.customer_reference != job.customer_reference:
            job.customer_reference = payload.customer_reference
            changed_fields.append("customer_reference")

    if "workflow_type" in payload.model_fields_set and payload.workflow_type is not None:
        if payload.workflow_type != job.workflow_type:
            job.workflow_type = payload.workflow_type
            changed_fields.append("workflow_type")

    if "notes" in payload.model_fields_set:
        if payload.notes != job.notes:
            job.notes = payload.notes
            changed_fields.append("notes")

    if "assigned_to_id" in payload.model_fields_set:
        new_assignee_id = payload.assigned_to_id
        if new_assignee_id is not None:
            _validate_org_assignee(
                db,
                organization_id=tenant.organization.id,
                assigned_to_id=new_assignee_id,
            )
        if new_assignee_id != job.assigned_to_id:
            job.assigned_to_id = new_assignee_id
            changed_fields.append("assigned_to_id")

    status_transition: tuple[JobStatus, JobStatus] | None = None
    if "status" in payload.model_fields_set and payload.status is not None:
        target_status = payload.status
        if target_status != job.status:
            allowed_targets = ALLOWED_JOB_STATUS_TRANSITIONS.get(job.status, ())
            if target_status not in allowed_targets:
                raise BadRequestError(
                    code="INVALID_STATUS_TRANSITION",
                    message=(
                        f"Cannot transition job from '{job.status.value}' "
                        f"to '{target_status.value}'."
                    ),
                )
            if not _has_transition_permission(
                current=job.status,
                target=target_status,
                permissions=tenant.permissions,
            ):
                raise ForbiddenError(
                    code="PERMISSION_DENIED",
                    message=(
                        f"Your role is not permitted to transition a job "
                        f"from '{job.status.value}' to '{target_status.value}'."
                    ),
                )
            if (
                job.project is not None
                and job.project.status == ProjectStatus.ARCHIVED
                and target_status != JobStatus.ARCHIVED
            ):
                raise BadRequestError(
                    code="PROJECT_ARCHIVED",
                    message="Restore the parent project before moving a job out of archived state.",
                )
            status_transition = (job.status, target_status)
            job.status = target_status

    if changed_fields:
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.JOB_UPDATED,
            entity_type="job",
            entity_id=job.id,
            metadata={
                "project_id": str(job.project_id),
                "project_name": job.project.name if job.project else None,
                "job_name": job.name,
                "changed_fields": changed_fields,
            },
        )

    if status_transition is not None:
        old_status, new_status = status_transition
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.JOB_STATUS_CHANGED,
            entity_type="job",
            entity_id=job.id,
            metadata={
                "project_id": str(job.project_id),
                "project_name": job.project.name if job.project else None,
                "job_name": job.name,
                "from_status": old_status.value,
                "to_status": new_status.value,
                "reason": payload.status_reason,
            },
        )

    db.commit()
    return get_job_detail(db, tenant=tenant, job_id=job.id)


def delete_job(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
) -> dict[str, str]:
    """Permanently delete a production job and record a deletion audit event."""
    job = _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.JOB_DELETED,
        entity_type="job",
        entity_id=job.id,
        metadata={
            "project_id": str(job.project_id),
            "project_name": job.project.name if job.project else None,
            "job_name": job.name,
            "status_at_deletion": job.status.value,
        },
    )
    db.delete(job)
    db.commit()
    return {"status": "deleted"}


def list_project_activity(
    db: Session,
    *,
    tenant: TenantContext,
    project_id: uuid.UUID,
    limit: int = 30,
) -> list[ActivityEventRead]:
    """List activity events associated with a project or any of its jobs."""
    _get_scoped_project(db, organization_id=tenant.organization.id, project_id=project_id)
    job_ids_subq = select(Job.id).where(
        Job.organization_id == tenant.organization.id,
        Job.project_id == project_id,
    )
    events = list(
        db.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.organization_id == tenant.organization.id,
                AuditEvent.action.in_(PROJECT_JOB_ACTIVITY_ACTIONS),
                or_(
                    AuditEvent.entity_id == project_id,
                    AuditEvent.entity_id.in_(job_ids_subq),
                    AuditEvent.metadata_json["project_id"].as_string() == str(project_id),
                ),
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(limit)
        ).all()
    )
    return _serialize_activity_events(db, events=events)


def list_job_activity(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    limit: int = 30,
) -> list[ActivityEventRead]:
    """List activity events recorded for a specific job."""
    _get_scoped_job(db, organization_id=tenant.organization.id, job_id=job_id)
    events = list(
        db.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.organization_id == tenant.organization.id,
                AuditEvent.action.in_(PROJECT_JOB_ACTIVITY_ACTIONS),
                or_(
                    AuditEvent.entity_id == job_id,
                    AuditEvent.metadata_json["job_id"].as_string() == str(job_id),
                ),
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(limit)
        ).all()
    )
    return _serialize_activity_events(db, events=events)


def get_dashboard_summary(
    db: Session,
    *,
    tenant: TenantContext,
) -> DashboardSummaryResponse:
    """Assemble real database-backed dashboard counts, recent items, and activity."""
    org_id = tenant.organization.id

    project_status_rows = db.execute(
        select(Project.status, func.count(Project.id))
        .where(Project.organization_id == org_id)
        .group_by(Project.status)
    ).all()
    project_counts = {status_val: int(cnt) for status_val, cnt in project_status_rows}
    active_projects = project_counts.get(ProjectStatus.ACTIVE, 0)
    archived_projects = project_counts.get(ProjectStatus.ARCHIVED, 0)
    total_projects = active_projects + archived_projects

    job_status_rows = db.execute(
        select(Job.status, func.count(Job.id))
        .where(Job.organization_id == org_id)
        .group_by(Job.status)
    ).all()
    jobs_by_status = {status.value: 0 for status in JobStatus}
    total_jobs = 0
    for status_val, cnt in job_status_rows:
        count_int = int(cnt or 0)
        jobs_by_status[status_val.value] = count_int
        total_jobs += count_int

    recent_project_models = list(
        db.scalars(
            select(Project)
            .where(Project.organization_id == org_id)
            .options(selectinload(Project.created_by))
            .order_by(Project.updated_at.desc(), Project.created_at.desc())
            .limit(5)
        ).all()
    )
    recent_projects = _serialize_project_summaries(
        db, organization_id=org_id, projects=recent_project_models
    )

    recent_job_models = list(
        db.scalars(
            select(Job)
            .where(Job.organization_id == org_id)
            .options(
                selectinload(Job.project),
                selectinload(Job.created_by),
                selectinload(Job.assigned_to),
            )
            .order_by(Job.updated_at.desc(), Job.created_at.desc())
            .limit(8)
        ).all()
    )
    recent_jobs = _serialize_job_summaries(
        db,
        organization_id=org_id,
        jobs=recent_job_models,
        permissions=tenant.permissions,
    )

    review_job_models = list(
        db.scalars(
            select(Job)
            .where(
                Job.organization_id == org_id,
                Job.status == JobStatus.NEEDS_REVIEW,
            )
            .options(
                selectinload(Job.project),
                selectinload(Job.created_by),
                selectinload(Job.assigned_to),
            )
            .order_by(Job.updated_at.desc())
            .limit(5)
        ).all()
    )
    awaiting_review_jobs = _serialize_job_summaries(
        db,
        organization_id=org_id,
        jobs=review_job_models,
        permissions=tenant.permissions,
    )

    recent_events = list(
        db.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.organization_id == org_id,
                AuditEvent.action.in_(PROJECT_JOB_ACTIVITY_ACTIONS),
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(12)
        ).all()
    )
    recent_activity = _serialize_activity_events(db, events=recent_events)

    return DashboardSummaryResponse(
        counts=DashboardStatusCounts(
            total_projects=total_projects,
            active_projects=active_projects,
            archived_projects=archived_projects,
            total_jobs=total_jobs,
            jobs_by_status=jobs_by_status,
        ),
        recent_projects=recent_projects,
        recent_jobs=recent_jobs,
        awaiting_review_jobs=awaiting_review_jobs,
        recent_activity=recent_activity,
    )
