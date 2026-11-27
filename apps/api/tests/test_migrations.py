"""Tests verifying Alembic migrations apply cleanly, upgrade/downgrade, and match models."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect, select

from alembic import command
from app.core.enums import ROLE_PERMISSION_MATRIX, OrgRole
from app.db.session import build_engine, build_session_factory
from app.models import Base, Role, RolePermission


def _alembic_config(db_url: str) -> Config:
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_alembic_upgrade_downgrade_and_schema_parity(tmp_path: Path) -> None:
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _alembic_config(db_url)

    # Upgrade clean database to head (0001 + 0002).
    command.upgrade(cfg, "head")

    engine = build_engine(db_url)
    try:
        inspector = inspect(engine)
        migrated_tables = set(inspector.get_table_names()) - {"alembic_version"}
        expected_tables = set(Base.metadata.tables.keys())
        assert migrated_tables == expected_tables

        # Verify column names match ORM metadata on every table.
        for table_name, table in Base.metadata.tables.items():
            migrated_cols = {col["name"] for col in inspector.get_columns(table_name)}
            expected_cols = {col.name for col in table.columns}
            assert migrated_cols == expected_cols, f"Column mismatch on {table_name}"

        # Verify seeded RBAC role catalog from migration 0002.
        session_factory = build_session_factory(engine)
        with session_factory() as session:
            roles = session.scalars(select(Role)).all()
            assert {role.key for role in roles} == set(OrgRole)
            perms = session.scalars(select(RolePermission)).all()
            expected_perm_count = sum(len(v) for v in ROLE_PERMISSION_MATRIX.values())
            assert len(perms) == expected_perm_count

        # Verify incremental downgrade to 0001 and re-upgrade to head.
        command.downgrade(cfg, "20261127_0001")
        with session_factory() as session:
            assert session.scalars(select(Role)).all() == []

        command.upgrade(cfg, "head")
        with session_factory() as session:
            assert len(session.scalars(select(Role)).all()) == len(OrgRole)

        # Verify full downgrade to base leaves only alembic_version.
        command.downgrade(cfg, "base")
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) - {"alembic_version"} == set()

        # Re-upgrade to head cleanly.
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
