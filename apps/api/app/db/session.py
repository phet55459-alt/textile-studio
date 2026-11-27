"""SQLAlchemy engine setup and safe connection verification."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


@dataclass(frozen=True)
class DatabaseCheckResult:
    """Outcome of checking PostgreSQL connectivity without leaking credentials."""

    status: Literal["connected", "not_configured", "unreachable"]
    detail: str


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.x engine with connection pre-ping enabled."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3} if database_url.startswith("postgresql") else {},
    )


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
