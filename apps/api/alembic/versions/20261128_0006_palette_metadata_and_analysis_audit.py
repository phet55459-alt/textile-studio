"""palette_metadata_and_analysis_audit

Revision ID: 20261128_0006
Revises: 20261128_0005
Create Date: 2026-11-28 13:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261128_0006"
down_revision: str | Sequence[str] | None = "20261128_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_DICT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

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
    with op.batch_alter_table("processing_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("source_asset_id", sa.Uuid(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_processing_runs_source_asset_id"),
            ["source_asset_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            op.f("fk_processing_runs_source_asset_id_artwork_assets"),
            "artwork_assets",
            ["source_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("palettes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("source_asset_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "name",
                sa.String(length=128),
                server_default="Extracted Palette",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "algorithm_name",
                sa.String(length=128),
                server_default="deterministic_exact_histogram",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "algorithm_version",
                sa.String(length=64),
                server_default="1.0.0",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "settings_json",
                _JSON_DICT,
                server_default=sa.text("'{}'"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("source_checksum_sha256", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "ignore_transparent",
                sa.Boolean(),
                server_default=sa.true(),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "analyzed_pixels",
                sa.BigInteger(),
                server_default=sa.text("0"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "transparent_pixels",
                sa.BigInteger(),
                server_default=sa.text("0"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "unique_colour_count",
                sa.Integer(),
                server_default=sa.text("0"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "is_confirmed",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch_op.add_column(sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("confirmed_by_id", sa.Uuid(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_palettes_source_asset_id"),
            ["source_asset_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            op.f("fk_palettes_source_asset_id_artwork_assets"),
            "artwork_assets",
            ["source_asset_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            op.f("fk_palettes_confirmed_by_id_users"),
            "users",
            ["confirmed_by_id"],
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

    with op.batch_alter_table("palettes", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("fk_palettes_confirmed_by_id_users"), type_="foreignkey")
        batch_op.drop_constraint(
            op.f("fk_palettes_source_asset_id_artwork_assets"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_palettes_source_asset_id"))
        batch_op.drop_column("confirmed_by_id")
        batch_op.drop_column("confirmed_at")
        batch_op.drop_column("is_confirmed")
        batch_op.drop_column("unique_colour_count")
        batch_op.drop_column("transparent_pixels")
        batch_op.drop_column("analyzed_pixels")
        batch_op.drop_column("ignore_transparent")
        batch_op.drop_column("source_checksum_sha256")
        batch_op.drop_column("settings_json")
        batch_op.drop_column("algorithm_version")
        batch_op.drop_column("algorithm_name")
        batch_op.drop_column("name")
        batch_op.drop_column("source_asset_id")

    with op.batch_alter_table("processing_runs", schema=None) as batch_op:
        batch_op.drop_constraint(
            op.f("fk_processing_runs_source_asset_id_artwork_assets"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_processing_runs_source_asset_id"))
        batch_op.drop_column("source_asset_id")
