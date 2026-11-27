"""Idempotent role catalog sync and explicit development-only workspace seeding."""

import sys
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enums import (
    ROLE_DISPLAY_METADATA,
    ROLE_PERMISSION_MATRIX,
    AuthProvider,
    JobStatus,
    MembershipStatus,
    OrgRole,
    ProjectStatus,
    RevisionStatus,
    WorkflowType,
)
from app.db.session import build_engine, build_session_factory
from app.models.identity import (
    Organization,
    OrganizationMembership,
    Role,
    RolePermission,
    User,
)
from app.models.processing import Revision
from app.models.workspace import Job, Project


def seed_role_catalog(session: Session) -> dict[OrgRole, Role]:
    """Ensure the 5 system RBAC roles and their baseline permissions exist."""
    existing_roles = {role.key: role for role in session.scalars(select(Role)).all()}
    roles_by_key: dict[OrgRole, Role] = {}

    for role_key in OrgRole:
        display_name, description = ROLE_DISPLAY_METADATA[role_key]
        role = existing_roles.get(role_key)
        if role is None:
            role = Role(
                key=role_key,
                name=display_name,
                description=description,
                is_system=True,
            )
            session.add(role)
            session.flush()
        roles_by_key[role_key] = role

        existing_perms = set(
            session.scalars(
                select(RolePermission.permission).where(RolePermission.role_id == role.id)
            ).all()
        )
        for perm in ROLE_PERMISSION_MATRIX[role_key]:
            if perm not in existing_perms:
                session.add(RolePermission(role_id=role.id, permission=perm))

    session.flush()
    return roles_by_key


def seed_development_workspace(
    session: Session, *, environment: str | None = None
) -> dict[str, Any]:
    """Create sample org, users, memberships, and a draft project/job in development only."""
    active_env = environment if environment is not None else get_settings().app_env
    if active_env != "development":
        raise PermissionError("Development workspace seed is blocked outside APP_ENV=development.")

    roles = seed_role_catalog(session)

    org = session.scalar(select(Organization).where(Organization.slug == "textile-studio-demo"))
    if org is None:
        org = Organization(
            name="Textile Studio Demo",
            slug="textile-studio-demo",
            settings_json={"allow_self_approval": False, "ai_training_opt_in": False},
        )
        session.add(org)
        session.flush()

    demo_accounts: tuple[tuple[str, str, OrgRole], ...] = (
        ("owner@demo.textilestudio.local", "Demo Owner", OrgRole.OWNER_ADMIN),
        ("designer@demo.textilestudio.local", "Demo Designer", OrgRole.DESIGNER),
        ("operator@demo.textilestudio.local", "Demo Operator", OrgRole.PREPRESS_OPERATOR),
        ("reviewer@demo.textilestudio.local", "Demo Reviewer", OrgRole.REVIEWER_APPROVER),
        ("viewer@demo.textilestudio.local", "Demo Viewer", OrgRole.VIEWER),
    )

    owner_user: User | None = None
    for email, full_name, role_key in demo_accounts:
        user = session.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                email=email,
                full_name=full_name,
                password_hash=None,
                auth_provider=AuthProvider.LOCAL,
                is_active=True,
            )
            session.add(user)
            session.flush()
        if role_key == OrgRole.OWNER_ADMIN:
            owner_user = user

        membership = session.scalar(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == org.id,
                OrganizationMembership.user_id == user.id,
            )
        )
        if membership is None:
            session.add(
                OrganizationMembership(
                    organization_id=org.id,
                    user_id=user.id,
                    role_id=roles[role_key].id,
                    status=MembershipStatus.ACTIVE,
                )
            )

    project = session.scalar(
        select(Project).where(
            Project.organization_id == org.id,
            Project.customer_reference == "DEMO-001",
        )
    )
    if project is None:
        project = Project(
            organization_id=org.id,
            name="Spring Repeat Sample",
            customer_reference="DEMO-001",
            description="Development-only placeholder project (no binary artwork).",
            status=ProjectStatus.ACTIVE,
            created_by_id=owner_user.id if owner_user else None,
        )
        session.add(project)
        session.flush()

    job = session.scalar(
        select(Job).where(
            Job.organization_id == org.id,
            Job.project_id == project.id,
            Job.customer_reference == "JOB-DEMO-001",
        )
    )
    if job is None:
        job = Job(
            organization_id=org.id,
            project_id=project.id,
            name="Floral Border Draft",
            customer_reference="JOB-DEMO-001",
            workflow_type=WorkflowType.COLOUR_LAYERS,
            status=JobStatus.DRAFT,
            created_by_id=owner_user.id if owner_user else None,
        )
        session.add(job)
        session.flush()

        revision = Revision(
            organization_id=org.id,
            job_id=job.id,
            revision_number=1,
            status=RevisionStatus.DRAFT,
            settings_json={"workflow": WorkflowType.COLOUR_LAYERS.value},
            created_by_id=owner_user.id if owner_user else None,
        )
        session.add(revision)
        session.flush()
        job.current_revision_id = revision.id

    session.commit()
    return {
        "organization_id": str(org.id),
        "project_id": str(project.id),
        "job_id": str(job.id),
    }


def main() -> int:
    """Execute development seed only when APP_ENV=development and DATABASE_URL is set."""
    settings = get_settings()
    if settings.app_env != "development":
        print("Refusing to run development seed outside APP_ENV=development.")
        return 1
    if not settings.database_url:
        print("DATABASE_URL is not configured.")
        return 1

    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)
    try:
        with session_factory() as session:
            result = seed_development_workspace(session, environment=settings.app_env)
            print(f"Seeded development workspace: {result}")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
