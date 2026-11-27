"""seed_role_catalog

Revision ID: 20261127_0002
Revises: 20261127_0001
Create Date: 2026-11-27 13:30:00.000000
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.core.enums import ROLE_DISPLAY_METADATA, ROLE_PERMISSION_MATRIX, OrgRole

revision: str = "20261127_0002"
down_revision: str | Sequence[str] | None = "20261127_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Deterministic namespace UUIDs so role catalog records are reproducible across environments.
_ROLE_NAMESPACE = uuid.UUID("4b2b1d70-3b2a-4d30-9f47-1e8b36d2d801")
_PERM_NAMESPACE = uuid.UUID("8d608e33-4cb6-463a-9c5d-2225368b10b2")


def upgrade() -> None:
    roles_table = sa.table(
        "roles",
        sa.column("id", sa.Uuid()),
        sa.column("key", sa.String(length=64)),
        sa.column("name", sa.String(length=120)),
        sa.column("description", sa.Text()),
        sa.column("is_system", sa.Boolean()),
    )
    perms_table = sa.table(
        "role_permissions",
        sa.column("id", sa.Uuid()),
        sa.column("role_id", sa.Uuid()),
        sa.column("permission", sa.String(length=64)),
    )

    role_rows: list[dict[str, object]] = []
    perm_rows: list[dict[str, object]] = []

    for role_key in OrgRole:
        role_id = uuid.uuid5(_ROLE_NAMESPACE, role_key.value)
        display_name, description = ROLE_DISPLAY_METADATA[role_key]
        role_rows.append(
            {
                "id": role_id,
                "key": role_key.value,
                "name": display_name,
                "description": description,
                "is_system": True,
            }
        )
        for permission in ROLE_PERMISSION_MATRIX[role_key]:
            perm_id = uuid.uuid5(_PERM_NAMESPACE, f"{role_key.value}:{permission.value}")
            perm_rows.append(
                {
                    "id": perm_id,
                    "role_id": role_id,
                    "permission": permission.value,
                }
            )

    op.bulk_insert(roles_table, role_rows)
    op.bulk_insert(perms_table, perm_rows)


def downgrade() -> None:
    role_keys = [role_key.value for role_key in OrgRole]
    role_ids = [uuid.uuid5(_ROLE_NAMESPACE, key) for key in role_keys]

    perms_table = sa.table("role_permissions", sa.column("role_id", sa.Uuid()))
    roles_table = sa.table("roles", sa.column("id", sa.Uuid()))

    op.execute(perms_table.delete().where(perms_table.c.role_id.in_(role_ids)))
    op.execute(roles_table.delete().where(roles_table.c.id.in_(role_ids)))
