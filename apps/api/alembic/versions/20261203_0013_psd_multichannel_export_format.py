"""psd_multichannel_export_format

Revision ID: 20261203_0013
Revises: 20261203_0012
Create Date: 2026-12-04 10:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261203_0013"
down_revision: str | Sequence[str] | None = "20261203_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_EXPORT_FORMAT = sa.Enum(
    "png_plates",
    "tiff_plates",
    "psd_layered",
    "zip_bundle",
    "json_manifest",
    "csv_manifest",
    "composite_preview",
    name="exportformat",
    native_enum=False,
    create_constraint=True,
    length=64,
)

_NEW_EXPORT_FORMAT = sa.Enum(
    "png_plates",
    "tiff_plates",
    "psd_layered",
    "psd_multichannel",
    "zip_bundle",
    "json_manifest",
    "csv_manifest",
    "composite_preview",
    name="exportformat",
    native_enum=False,
    create_constraint=True,
    length=64,
)


def upgrade() -> None:
    with op.batch_alter_table("exports", schema=None) as batch_op:
        batch_op.alter_column(
            "export_format",
            existing_type=_OLD_EXPORT_FORMAT,
            type_=_NEW_EXPORT_FORMAT,
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("exports", schema=None) as batch_op:
        batch_op.alter_column(
            "export_format",
            existing_type=_NEW_EXPORT_FORMAT,
            type_=_OLD_EXPORT_FORMAT,
            existing_nullable=False,
        )
