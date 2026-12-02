"""auth_sessions_invitations_rls

Revision ID: 20261127_0003
Revises: 20261127_0002
Create Date: 2026-11-27 13:55:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261127_0003"
down_revision: str | Sequence[str] | None = "20261127_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RLS_TABLES: tuple[str, ...] = (
    "organizations",
    "users",
    "roles",
    "role_permissions",
    "organization_memberships",
    "auth_sessions",
    "organization_invitations",
    "projects",
    "jobs",
    "artwork_assets",
    "revisions",
    "processing_runs",
    "palettes",
    "palette_entries",
    "separation_sets",
    "plates",
    "edit_operations",
    "preflight_reports",
    "exports",
    "approvals",
    "audit_events",
)


def upgrade() -> None:
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column(
            "auth_provider",
            existing_type=sa.Enum(
                "local",
                "oidc",
                name="authprovider",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            type_=sa.Enum(
                "local",
                "oidc",
                "supabase",
                name="authprovider",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            existing_nullable=False,
        )

    op.create_table(
        "auth_sessions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("active_organization_id", sa.Uuid(), nullable=True),
        sa.Column(
            "auth_provider",
            sa.Enum(
                "local",
                "oidc",
                "supabase",
                name="authprovider",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("access_token_hash", sa.String(length=64), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["active_organization_id"],
            ["organizations.id"],
            name=op.f("fk_auth_sessions_active_organization_id_organizations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
    )
    with op.batch_alter_table("auth_sessions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_access_token_hash"),
            ["access_token_hash"],
            unique=True,
        )
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_active_organization_id"),
            ["active_organization_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_refresh_token_hash"),
            ["refresh_token_hash"],
            unique=True,
        )
        batch_op.create_index(batch_op.f("ix_auth_sessions_user_id"), ["user_id"], unique=False)
        batch_op.create_index(
            "ix_auth_sessions_user_revoked",
            ["user_id", "revoked_at"],
            unique=False,
        )

    op.create_table(
        "organization_invitations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "accepted",
                "revoked",
                "expired",
                name="invitationstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("invited_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("accepted_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by_user_id"],
            ["users.id"],
            name=op.f("fk_organization_invitations_accepted_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name=op.f("fk_organization_invitations_invited_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_invitations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name=op.f("fk_organization_invitations_role_id_roles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organization_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_organization_invitations_token_hash")),
    )
    with op.batch_alter_table("organization_invitations", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_organization_invitations_email"),
            ["email"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_organization_invitations_organization_id"),
            ["organization_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_organization_invitations_role_id"),
            ["role_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_org_invitations_org_email_status",
            ["organization_id", "email", "status"],
            unique=False,
        )

    if dialect_name == "postgresql":
        # Lock down Supabase PostgREST direct access when tables reside in `public`.
        for table_name in _RLS_TABLES:
            op.execute(sa.text(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY"))


def downgrade() -> None:
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    if dialect_name == "postgresql":
        for table_name in reversed(_RLS_TABLES):
            if table_name not in ("auth_sessions", "organization_invitations"):
                op.execute(sa.text(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY"))

    with op.batch_alter_table("organization_invitations", schema=None) as batch_op:
        batch_op.drop_index("ix_org_invitations_org_email_status")
        batch_op.drop_index(batch_op.f("ix_organization_invitations_role_id"))
        batch_op.drop_index(batch_op.f("ix_organization_invitations_organization_id"))
        batch_op.drop_index(batch_op.f("ix_organization_invitations_email"))

    op.drop_table("organization_invitations")

    with op.batch_alter_table("auth_sessions", schema=None) as batch_op:
        batch_op.drop_index("ix_auth_sessions_user_revoked")
        batch_op.drop_index(batch_op.f("ix_auth_sessions_user_id"))
        batch_op.drop_index(batch_op.f("ix_auth_sessions_refresh_token_hash"))
        batch_op.drop_index(batch_op.f("ix_auth_sessions_active_organization_id"))
        batch_op.drop_index(batch_op.f("ix_auth_sessions_access_token_hash"))

    op.drop_table("auth_sessions")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column(
            "auth_provider",
            existing_type=sa.Enum(
                "local",
                "oidc",
                "supabase",
                name="authprovider",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            type_=sa.Enum(
                "local",
                "oidc",
                name="authprovider",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            existing_nullable=False,
        )
