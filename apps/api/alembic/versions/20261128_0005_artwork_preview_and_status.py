"""artwork_preview_and_status

Revision ID: 20261128_0005
Revises: 20261128_0004
Create Date: 2026-11-28 12:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261128_0005"
down_revision: str | Sequence[str] | None = "20261128_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_ASSET_TYPE = sa.Enum(
    "source_original",
    "working_normalized",
    "plate_mask",
    "composite_preview",
    "edit_snapshot",
    "export_package",
    "export_manifest",
    "preflight_artifact",
    name="assettype",
    native_enum=False,
    create_constraint=True,
    length=64,
)

_NEW_ASSET_TYPE = sa.Enum(
    "source_original",
    "source_preview",
    "working_normalized",
    "plate_mask",
    "composite_preview",
    "edit_snapshot",
    "export_package",
    "export_manifest",
    "preflight_artifact",
    name="assettype",
    native_enum=False,
    create_constraint=True,
    length=64,
)

_PREVIEW_STATUS = sa.Enum(
    "pending",
    "ready",
    "failed",
    "not_applicable",
    name="previewstatus",
    native_enum=False,
    create_constraint=True,
    length=32,
)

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
    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("preview_asset_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "preview_status",
                _PREVIEW_STATUS,
                server_default="not_applicable",
                nullable=False,
            )
        )
        batch_op.add_column(sa.Column("preview_error", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False)
        )
        batch_op.alter_column(
            "asset_type",
            existing_type=_OLD_ASSET_TYPE,
            type_=_NEW_ASSET_TYPE,
            existing_nullable=False,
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

    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.alter_column(
            "preview_status",
            existing_type=_PREVIEW_STATUS,
            type_=sa.String(length=32),
            existing_nullable=False,
        )
        batch_op.alter_column(
            "asset_type",
            existing_type=_NEW_ASSET_TYPE,
            type_=_OLD_ASSET_TYPE,
            existing_nullable=False,
        )
        batch_op.drop_column("is_active")
        batch_op.drop_column("preview_error")
        batch_op.drop_column("preview_status")
        batch_op.drop_column("preview_asset_id")
