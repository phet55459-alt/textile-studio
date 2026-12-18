"""Consistent API error types, JSON schema, and FastAPI exception handlers."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import get_settings
from app.core.logging import request_id_ctx
from app.core.monitoring import report_unexpected_error

logger = logging.getLogger(__name__)


class ApiErrorDetail(BaseModel):
    """Standardized error payload returned by every API failure."""

    code: str
    message: str
    request_id: str | None = None
    details: dict[str, Any] | list[dict[str, Any]] | None = None


class ApiErrorEnvelope(BaseModel):
    """Top-level JSON error wrapper."""

    error: ApiErrorDetail


class AppError(Exception):
    """Base domain/application exception mapped to structured HTTP error responses."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


class BadRequestError(AppError):
    """400 Bad Request application error."""

    def __init__(
        self,
        message: str = "Invalid request.",
        code: str = "BAD_REQUEST",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=400, code=code, message=message, details=details)


class UnauthorizedError(AppError):
    """401 Unauthorized application error."""

    def __init__(
        self,
        message: str = "Authentication is required.",
        code: str = "UNAUTHORIZED",
    ) -> None:
        super().__init__(status_code=401, code=code, message=message)


class ForbiddenError(AppError):
    """403 Forbidden application error."""

    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
        code: str = "FORBIDDEN",
    ) -> None:
        super().__init__(status_code=403, code=code, message=message)


class NotFoundError(AppError):
    """404 Not Found application error."""

    def __init__(
        self,
        message: str = "Requested resource was not found.",
        code: str = "NOT_FOUND",
    ) -> None:
        super().__init__(status_code=404, code=code, message=message)


class ConflictError(AppError):
    """409 Conflict application error."""

    def __init__(
        self,
        message: str = "Request conflicts with existing state.",
        code: str = "CONFLICT",
    ) -> None:
        super().__init__(status_code=409, code=code, message=message)


class PayloadTooLargeError(AppError):
    """413 Payload Too Large application error."""

    def __init__(
        self,
        message: str = "Uploaded file exceeds configured maximum size limit.",
        code: str = "FILE_TOO_LARGE",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=413, code=code, message=message, details=details)


class UnprocessableEntityError(AppError):
    """422 Unprocessable Entity domain error (e.g. export exceeds safe format/RAM limits)."""

    def __init__(
        self,
        message: str = "Request cannot be processed with the selected settings.",
        code: str = "UNPROCESSABLE_ENTITY",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=422, code=code, message=message, details=details)


class RateLimitError(AppError):
    """429 Too Many Requests application error."""

    def __init__(
        self,
        message: str = "Too many requests. Please try again later.",
        code: str = "RATE_LIMIT_EXCEEDED",
        retry_after_seconds: int = 60,
    ) -> None:
        super().__init__(
            status_code=429,
            code=code,
            message=message,
            details={"retry_after_seconds": retry_after_seconds},
            headers={"Retry-After": str(retry_after_seconds)},
        )


class ServiceUnavailableError(AppError):
    """503 Service Unavailable application error."""

    def __init__(
        self,
        message: str = "Required dependency is unavailable.",
        code: str = "SERVICE_UNAVAILABLE",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=503, code=code, message=message, details=details)


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    envelope = ApiErrorEnvelope(
        error=ApiErrorDetail(
            code=code,
            message=message,
            request_id=request_id if request_id is not None else request_id_ctx.get(),
            details=details,
        )
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(), headers=headers)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global structured exception handlers to the FastAPI app."""

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", ())),
                "message": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "validation_error")),
            }
            for err in exc.errors()
        ]
        return _error_response(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            details=safe_errors,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        safe_message = exc.detail if isinstance(exc.detail, str) else "HTTP request error."
        return _error_response(
            status_code=exc.status_code,
            code=f"HTTP_{exc.status_code}",
            message=safe_message,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error: %s", type(exc).__name__)
        req_id = request_id_ctx.get() or getattr(request.state, "request_id", None)
        settings_provider = request.app.dependency_overrides.get(get_settings, get_settings)
        report_unexpected_error(
            exc=exc,
            request_id=req_id,
            route=request.url.path,
            method=request.method,
            settings=settings_provider(),
        )
        return _error_response(
            status_code=500,
            code="INTERNAL_ERROR",
            message="An unexpected internal error occurred.",
            headers={"X-Request-ID": req_id} if req_id else None,
            request_id=req_id,
        )
