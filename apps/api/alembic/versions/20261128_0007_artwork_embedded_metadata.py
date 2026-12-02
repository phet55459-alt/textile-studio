"""artwork_embedded_metadata

Revision ID: 20261128_0007
Revises: 20261128_0006
Create Date: 2026-11-28 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261128_0007"
down_revision: str | Sequence[str] | None = "20261128_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_DICT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "embedded_metadata_json",
                _JSON_DICT,
                server_default=sa.text("'{}'"),
                nullable=False,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("artwork_assets", schema=None) as batch_op:
        batch_op.drop_column("embedded_metadata_json")
