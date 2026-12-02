"""artwork_detected_colour_count

Revision ID: 20261128_0008
Revises: 20261128_0007
Create Date: 2026-11-28 18:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261128_0008"
down_revision: str | Sequence[str] | None = "20261128_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("detected_unique_colours", sa.Integer(), nullable=True))
        batch_op.create_check_constraint(
            "detected_unique_colours_non_negative",
            "detected_unique_colours IS NULL OR detected_unique_colours >= 0",
        )


def downgrade() -> None:
    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.drop_constraint("detected_unique_colours_non_negative", type_="check")
        batch_op.drop_column("detected_unique_colours")
