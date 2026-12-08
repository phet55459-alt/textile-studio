"""editor_smooth_op

Adds the rotary editor operation `smooth` (exclusive edge smoothing of one screen or all
screens, optionally under a brush) to the edit operation type constraint.

Revision ID: 20261208_0015
Revises: 20261207_0014
Create Date: 2026-12-08 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261208_0015"
down_revision: str | Sequence[str] | None = "20261207_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BASE_VALUES = (
    "brush",
    "erase",
    "fill",
    "select_region",
    "merge_plates",
    "split_plate",
    "recolour_region",
    "rename_plate",
    "update_swatch",
    "visibility_change",
    "morphology",
    "lasso",
    "cleanup",
)


def _enum(*values: str) -> sa.Enum:
    return sa.Enum(
        *values,
        name="editoperationtype",
        native_enum=False,
        create_constraint=True,
        length=64,
    )


_OLD = _enum(*_BASE_VALUES)
_NEW = _enum(*_BASE_VALUES, "smooth")


def upgrade() -> None:
    with op.batch_alter_table("edit_operations", schema=None) as batch_op:
        batch_op.alter_column(
            "operation_type", existing_type=_OLD, type_=_NEW, existing_nullable=False
        )


def downgrade() -> None:
    op.execute("DELETE FROM edit_operations WHERE operation_type = 'smooth'")
    with op.batch_alter_table("edit_operations", schema=None) as batch_op:
        batch_op.alter_column(
            "operation_type", existing_type=_NEW, type_=_OLD, existing_nullable=False
        )
