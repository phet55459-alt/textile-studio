"""phase9_edit_audit_actions

Revision ID: 20261129_0010
Revises: 20261129_0009
Create Date: 2026-11-29 14:22:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261129_0010"
down_revision: str | Sequence[str] | None = "20261129_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_AUDIT_ACTION = sa.Enum(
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
    "artwork_replaced",
    "artwork_removed",
    "artwork_preview_regenerated",
    "analysis_started",
    "analysis_succeeded",
    "analysis_failed",
    "palette_updated",
    "palette_merged",
    "separation_started",
    "separation_succeeded",
    "separation_failed",
    "separation_cancelled",
    "plate_updated",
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
    "artwork_replaced",
    "artwork_removed",
    "artwork_preview_regenerated",
    "analysis_started",
    "analysis_succeeded",
    "analysis_failed",
    "palette_updated",
    "palette_merged",
    "separation_started",
    "separation_succeeded",
    "separation_failed",
    "separation_cancelled",
    "plate_updated",
    "plate_edited",
    "edit_undone",
    "edit_redone",
    "revision_saved",
    "revision_discarded",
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
