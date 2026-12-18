"""FastAPI application entrypoint for Textile Studio."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes.artwork import router as artwork_router
from app.api.routes.auth import router as auth_router
from app.api.routes.exports import router as exports_router
from app.api.routes.health import router as health_router
from app.api.routes.invitations import router as invitations_router
from app.api.routes.organizations import router as organizations_router
from app.api.routes.palette import router as palette_router
from app.api.routes.projects import router as projects_router
from app.api.routes.revisions import router as revisions_router
from app.api.routes.separations import router as separations_router
from app.core.config import Settings, get_settings
from app.core.deployment import assert_deployment_settings_valid
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx
from app.core.monitoring import init_sentry
from app.db.session import build_session_factory, get_cached_engine
from app.services.tasks.reconciliation import reconcile_interrupted_tasks_on_startup

logger = logging.getLogger(__name__)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = settings_override or get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)
    init_sentry(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        report = assert_deployment_settings_valid(settings)
        for warning in report.warnings:
            logger.warning("Deployment configuration notice: %s", warning)
        if (
            settings.task_execution_mode == "in_process"
            and settings.app_env != "test"
            and settings.database_url
            and settings.database_url.strip()
        ):
            try:
                engine = get_cached_engine(settings.database_url.strip())
                session_factory = build_session_factory(engine)
                with session_factory() as db:
                    recovered = reconcile_interrupted_tasks_on_startup(db)
                    if recovered:
                        logger.warning(
                            "Marked %d interrupted background task(s) as failed on startup.",
                            recovered,
                        )
            except Exception as exc:
                logger.warning(
                    "Skipped startup interrupted-task recovery (%s).",
                    type(exc).__name__,
                )
        yield

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env == "development" else None,
        redoc_url=None,
        openapi_url=f"{settings.api_v1_prefix}/openapi.json"
        if settings.app_env == "development"
        else None,
    )

    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

    if settings.trusted_hosts and "*" not in settings.trusted_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Request-ID",
            "X-CSRF-Token",
            "X-Organization-ID",
        ],
    )

    _security_headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        # Tenant data is private: never kept by shared caches or the back/forward cache.
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    }
    if settings.cookie_secure:  # served over HTTPS
        _security_headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            # Baseline hardening for every API response; a route's own value wins.
            docs_page = request.url.path == "/docs"  # Swagger UI (development only)
            for name, value in _security_headers.items():
                if docs_page and name == "Content-Security-Policy":
                    continue
                response.headers.setdefault(name, value)
            return response
        finally:
            request_id_ctx.reset(token)

    register_exception_handlers(app)
    app.include_router(health_router, prefix=settings.api_v1_prefix)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(organizations_router, prefix=settings.api_v1_prefix)
    app.include_router(invitations_router, prefix=settings.api_v1_prefix)
    app.include_router(projects_router, prefix=settings.api_v1_prefix)
    app.include_router(artwork_router, prefix=settings.api_v1_prefix)
    app.include_router(palette_router, prefix=settings.api_v1_prefix)
    app.include_router(separations_router, prefix=settings.api_v1_prefix)
    app.include_router(revisions_router, prefix=settings.api_v1_prefix)
    app.include_router(exports_router, prefix=settings.api_v1_prefix)

    logger.info("Initialized %s in %s mode", settings.app_name, settings.app_env)
    return app


app = create_app()
