"""Health and development database readiness endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.db.session import check_database_connection

router = APIRouter(tags=["health"])
SettingsDep = Annotated[Settings, Depends(get_settings)]


class HealthResponse(BaseModel):
    """Service liveness payload."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str
    timestamp: str


class DatabaseHealthResponse(BaseModel):
    """Development-only database connectivity check payload."""

    status: Literal["connected"]
    database: Literal["postgresql"]
    detail: str


@router.get("/health", response_model=HealthResponse, summary="Backend liveness status")
def get_health(settings: SettingsDep) -> HealthResponse:
    """Return service health metadata without exposing secrets or internal paths."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC).isoformat(),
    )


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    summary="Development-only database connection check",
)
def get_database_health(settings: SettingsDep) -> DatabaseHealthResponse:
    """Verify PostgreSQL connectivity in development mode only."""
    if settings.app_env != "development":
        raise NotFoundError(message="Endpoint is not available in this environment.")

    result = check_database_connection(settings.database_url)
    if result.status != "connected":
        raise ServiceUnavailableError(
            code="DATABASE_UNAVAILABLE",
            message=result.detail,
            details={"database_status": result.status},
        )

    return DatabaseHealthResponse(
        status="connected",
        database="postgresql",
        detail=result.detail,
    )
