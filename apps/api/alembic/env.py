"""Alembic migration environment supporting PostgreSQL and SQLite test runs."""

from logging.config import fileConfig

from alembic import context
from app.core.config import get_settings
from app.db.session import build_engine
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_database_url() -> str:
    x_args = context.get_x_argument(as_dictionary=True)
    x_url = x_args.get("db_url")
    if isinstance(x_url, str) and x_url.strip():
        return x_url.strip()

    configured = config.get_main_option("sqlalchemy.url")
    if configured and configured.strip():
        return configured.strip()

    env_url = get_settings().database_url
    if env_url and env_url.strip():
        return env_url.strip()

    raise RuntimeError(
        "DATABASE_URL is not configured. Set DATABASE_URL in .env or pass -x db_url=..."
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        render_as_batch=url.startswith("sqlite"),
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    url = _resolve_database_url()
    connectable = build_engine(url)

    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
                render_as_batch=connection.dialect.name == "sqlite",
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
