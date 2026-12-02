"""projects_jobs_activity

Revision ID: 20261128_0004
Revises: 20261127_0003
Create Date: 2026-11-28 12:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261128_0004"
down_revision: str | Sequence[str] | None = "20261127_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_AUDIT_ACTION = sa.Enum(
    "user_invited",
    "member_removed",
    "role_changed",
    "artwork_uploaded",
    "artwork_downloaded",
    "export_created",
    "export_downloaded",
    "factory_profile_changed",
    "revision_submitted",
    "revision_approved",
    "revision_rejected",
    "permission_changed",
    "settings_changed",
    "security_event",
    name="auditaction",
    native_enum=False,
    create_constraint=True,
    length=64,
)

_NEW_AUDIT_ACTION = sa.Enum(
    "user_invited",
    "member_removed",
    "role_changed",
    "project_created",
    "project_updated",
    "project_archived",
    "project_restored",
    "project_deleted",
    "job_created",
    "job_updated",
    "job_status_changed",
    "job_deleted",
    "artwork_uploaded",
    "artwork_downloaded",
    "export_created",
    "export_downloaded",
    "factory_profile_changed",
    "revision_submitted",
    "revision_approved",
    "revision_rejected",
    "permission_changed",
    "settings_changed",
    "security_event",
    name="auditaction",
    native_enum=False,
    create_constraint=True,
    length=64,
)


def upgrade() -> None:
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("notes", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("assigned_to_id", sa.Uuid(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_jobs_assigned_to_id"), ["assigned_to_id"], unique=False
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_jobs_assigned_to_id_users"),
            "users",
            ["assigned_to_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.alter_column(
            "action",
            existing_type=_OLD_AUDIT_ACTION,
            type_=_NEW_AUDIT_ACTION,
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.alter_column(
            "action",
            existing_type=_NEW_AUDIT_ACTION,
            type_=_OLD_AUDIT_ACTION,
            existing_nullable=False,
        )

    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_jobs_assigned_to_id_users"), type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_jobs_assigned_to_id"))
        batch_op.drop_column("assigned_to_id")
        batch_op.drop_column("notes")
