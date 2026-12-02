"""Separate development-only demo seed command for realistic Phase 5 sample projects and jobs.

Run manually in development only:
    python -m app.db.seed_demo
    python -m app.db.seed_demo --org-slug my-workspace
"""

import argparse
import sys
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.enums import (
    AuditAction,
    JobStatus,
    MembershipStatus,
    OrgRole,
    ProjectStatus,
    RevisionStatus,
    WorkflowType,
)
from app.db.seed import seed_development_workspace
from app.db.session import build_engine, build_session_factory
from app.models.identity import Organization, OrganizationMembership
from app.models.processing import Revision
from app.models.workspace import Job, Project
from app.services.audit import record_audit_event


@dataclass(frozen=True)
class _DemoJobSpec:
    name: str
    customer_reference: str
    workflow_type: WorkflowType
    status: JobStatus
    notes: str


@dataclass(frozen=True)
class _DemoProjectSpec:
    name: str
    customer_reference: str
    description: str
    status: ProjectStatus
    jobs: tuple[_DemoJobSpec, ...]


DEMO_PROJECTS: tuple[_DemoProjectSpec, ...] = (
    _DemoProjectSpec(
        name="[Demo] Spring Resort Silk Scarf Collection",
        customer_reference="DEMO-SCARF-2026",
        description=(
            "[Demo] Botanical scarf repeat layouts prepared for 8-colour rotary screen trials."
        ),
        status=ProjectStatus.ACTIVE,
        jobs=(
            _DemoJobSpec(
                name="[Demo] Emerald Paisley Scarf 90x90",
                customer_reference="JOB-DEMO-101",
                workflow_type=WorkflowType.COLOUR_LAYERS,
                status=JobStatus.NEEDS_REVIEW,
                notes="[Demo] Check emerald highlight trap before final sign-off.",
            ),
            _DemoJobSpec(
                name="[Demo] Terracotta Border Tile Repeat",
                customer_reference="JOB-DEMO-102",
                workflow_type=WorkflowType.SPOT_CHANNELS,
                status=JobStatus.DRAFT,
                notes="[Demo] Pending high-resolution master artwork upload.",
            ),
        ),
    ),
    _DemoProjectSpec(
        name="[Demo] Autumn Upholstery Jacquard Line",
        customer_reference="DEMO-UPH-412",
        description=(
            "[Demo] Heavyweight cotton-linen floral weaves for commercial seating upholstery."
        ),
        status=ProjectStatus.ACTIVE,
        jobs=(
            _DemoJobSpec(
                name="[Demo] Ochre Damask Weave Master",
                customer_reference="JOB-DEMO-204",
                workflow_type=WorkflowType.COLOUR_LAYERS,
                status=JobStatus.APPROVED,
                notes="[Demo] Approved for screen separation verification.",
            ),
        ),
    ),
    _DemoProjectSpec(
        name="[Demo] Archive SS24 Linen Capsule",
        customer_reference="DEMO-ARC-2024",
        description="[Demo] Archived seasonal sample line kept for print reference.",
        status=ProjectStatus.ARCHIVED,
        jobs=(
            _DemoJobSpec(
                name="[Demo] Cobalt Stripe Legacy Repeat",
                customer_reference="JOB-DEMO-099",
                workflow_type=WorkflowType.PRODUCTION_PROFILE,
                status=JobStatus.ARCHIVED,
                notes="[Demo] Archived after mill run completion.",
            ),
        ),
    ),
)


def seed_demo_projects_and_jobs(
    session: Session,
    *,
    organization_slug: str | None = None,
    environment: str | None = None,
) -> dict[str, object]:
    """Seed clearly labeled [Demo] projects, jobs, and activity events in development only."""
    active_env = environment if environment is not None else get_settings().app_env
    if active_env != "development":
        raise PermissionError("Demo seed command is blocked outside APP_ENV=development.")

    if organization_slug:
        org = session.scalar(select(Organization).where(Organization.slug == organization_slug))
        if org is None:
            raise LookupError(f"Organization with slug '{organization_slug}' was not found.")
    else:
        org = session.scalar(select(Organization).order_by(Organization.created_at.asc()))
        if org is None:
            seed_development_workspace(session, environment=active_env)
            org = session.scalar(
                select(Organization).where(Organization.slug == "textile-studio-demo")
            )
            if org is None:
                raise RuntimeError("Failed to initialize development demo workspace.")

    active_members = list(
        session.scalars(
            select(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == org.id,
                OrganizationMembership.status == MembershipStatus.ACTIVE,
            )
            .options(selectinload(OrganizationMembership.role))
            .order_by(OrganizationMembership.created_at.asc())
        ).all()
    )
    if not active_members:
        raise RuntimeError(f"Organization '{org.slug}' has no active members to own demo items.")

    owner_member = next(
        (m for m in active_members if m.role.key == OrgRole.OWNER_ADMIN),
        active_members[0],
    )
    assignee_member = next(
        (m for m in active_members if m.role.key in (OrgRole.DESIGNER, OrgRole.PREPRESS_OPERATOR)),
        owner_member,
    )

    created_projects = 0
    created_jobs = 0

    for proj_spec in DEMO_PROJECTS:
        project = session.scalar(
            select(Project).where(
                Project.organization_id == org.id,
                Project.name == proj_spec.name,
            )
        )
        if project is None:
            project = Project(
                organization_id=org.id,
                name=proj_spec.name,
                customer_reference=proj_spec.customer_reference,
                description=proj_spec.description,
                status=proj_spec.status,
                created_by_id=owner_member.user_id,
            )
            session.add(project)
            session.flush()
            created_projects += 1
            record_audit_event(
                session,
                organization_id=org.id,
                actor_user_id=owner_member.user_id,
                action=AuditAction.PROJECT_CREATED,
                entity_type="project",
                entity_id=project.id,
                metadata={
                    "project_id": str(project.id),
                    "project_name": project.name,
                    "demo": True,
                },
            )

        for job_spec in proj_spec.jobs:
            existing_job = session.scalar(
                select(Job).where(
                    Job.organization_id == org.id,
                    Job.project_id == project.id,
                    Job.name == job_spec.name,
                )
            )
            if existing_job is not None:
                continue

            job = Job(
                organization_id=org.id,
                project_id=project.id,
                name=job_spec.name,
                customer_reference=job_spec.customer_reference,
                workflow_type=job_spec.workflow_type,
                status=job_spec.status,
                notes=job_spec.notes,
                created_by_id=owner_member.user_id,
                assigned_to_id=assignee_member.user_id,
            )
            session.add(job)
            session.flush()
            rev = Revision(
                organization_id=org.id,
                job_id=job.id,
                revision_number=1,
                status=RevisionStatus.DRAFT,
                created_by_id=owner_member.user_id,
            )
            session.add(rev)
            session.flush()
            job.current_revision_id = rev.id
            created_jobs += 1

            record_audit_event(
                session,
                organization_id=org.id,
                actor_user_id=owner_member.user_id,
                action=AuditAction.JOB_CREATED,
                entity_type="job",
                entity_id=job.id,
                metadata={
                    "project_id": str(project.id),
                    "project_name": project.name,
                    "job_name": job.name,
                    "demo": True,
                },
            )

    session.commit()
    return {
        "organization_slug": org.slug,
        "created_projects": created_projects,
        "created_jobs": created_jobs,
    }


def main() -> int:
    """CLI entrypoint for explicit development-only [Demo] data seeding."""
    parser = argparse.ArgumentParser(
        description="Seed explicitly labeled [Demo] projects and jobs in development mode."
    )
    parser.add_argument(
        "--org-slug",
        default=None,
        help="Optional target org slug (defaults to earliest workspace or demo org).",
    )
    args = parser.parse_args()

    settings = get_settings()
    if settings.app_env != "development":
        print(
            "Error: Demo seeding is blocked unless APP_ENV=development.",
            file=sys.stderr,
        )
        return 1
    if not settings.database_url:
        print("Error: DATABASE_URL is required.", file=sys.stderr)
        return 1

    engine = build_engine(settings.database_url)
    try:
        factory = build_session_factory(engine)
        with factory() as session:
            result = seed_demo_projects_and_jobs(
                session,
                organization_slug=args.org_slug,
                environment=settings.app_env,
            )
            print(
                f"Seeded [Demo] data for '{result['organization_slug']}': "
                f"{result['created_projects']} project(s), {result['created_jobs']} job(s)."
            )
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
