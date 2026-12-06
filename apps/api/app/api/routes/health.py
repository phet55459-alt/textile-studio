"""Health and development database readiness endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.db.session import check_database_connection
from app.services.storage.backend import check_storage_readiness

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


class ReadinessCheckItem(BaseModel):
    """Sanitized status of a single readiness dependency."""

    status: str
    detail: str


class ReadinessResponse(BaseModel):
    """Production-safe readiness status across database and private storage."""

    status: Literal["ready"]
    service: str
    version: str
    environment: str
    timestamp: str
    checks: dict[str, ReadinessCheckItem]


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
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Staging/production dependency readiness check",
)
def get_readiness(settings: SettingsDep) -> ReadinessResponse:
    """Verify PostgreSQL connectivity and private storage readiness without leaking secrets."""
    db_res = check_database_connection(settings.database_url)
    storage_res = check_storage_readiness(settings)
    checks = {
        "database": ReadinessCheckItem(status=db_res.status, detail=db_res.detail),
        "storage": ReadinessCheckItem(
            status=storage_res.status,
            detail=f"{storage_res.backend}: {storage_res.detail}",
        ),
    }
    if db_res.status != "connected" or storage_res.status != "ready":
        raise ServiceUnavailableError(
            code="SERVICE_NOT_READY",
            message="One or more required service dependencies are not ready.",
            details={k: v.model_dump() for k, v in checks.items()},
        )

    return ReadinessResponse(
        status="ready",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        timestamp=datetime.now(UTC).isoformat(),
        checks=checks,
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
