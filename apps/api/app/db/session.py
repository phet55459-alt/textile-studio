"""SQLAlchemy engine setup, pooled session factory, and safe connection verification."""

from collections.abc import Generator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.errors import ServiceUnavailableError


@dataclass(frozen=True)
class DatabaseCheckResult:
    """Outcome of checking PostgreSQL connectivity without leaking credentials."""

    status: Literal["connected", "not_configured", "unreachable"]
    detail: str


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.x engine with pool pre-ping and FK enforcement."""
    is_postgres = database_url.startswith("postgresql")
    is_sqlite = database_url.startswith("sqlite")

    connect_args: dict[str, Any] = {}
    if is_postgres:
        connect_args["connect_timeout"] = 5

    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


@lru_cache(maxsize=4)
def get_cached_engine(database_url: str) -> Engine:
    """Return a pooled SQLAlchemy engine cached by connection URL."""
    return build_engine(database_url)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured SQLAlchemy session factory."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session for FastAPI endpoints when DATABASE_URL is configured."""
    settings = get_settings()
    if not settings.database_url or not settings.database_url.strip():
        raise ServiceUnavailableError(
            code="DATABASE_UNAVAILABLE",
            message="Database connection is not configured.",
        )
    engine = get_cached_engine(settings.database_url.strip())
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        yield session


def check_database_connection(database_url: str | None) -> DatabaseCheckResult:
    """Verify database connectivity using SELECT 1 without exposing DSN secrets."""
    if not database_url or not database_url.strip():
        return DatabaseCheckResult(
            status="not_configured",
            detail="DATABASE_URL is not configured.",
        )

    engine: Engine | None = None
    try:
        engine = build_engine(database_url.strip())
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return DatabaseCheckResult(
            status="connected",
            detail="Database connection verified.",
        )
    except (SQLAlchemyError, OSError, ValueError):
        return DatabaseCheckResult(
            status="unreachable",
            detail="Database connection failed. Verify server status and credentials.",
        )
    finally:
        if engine is not None:
            engine.dispose()
