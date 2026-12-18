"""Sanitized error-monitoring hooks for unhandled server errors (`TAD §21`, `Security §14`)."""

from __future__ import annotations

import ctypes
import gc
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

from app.core.config import Settings
from app.core.logging import redact_text, request_id_ctx, sanitize_value

logger = logging.getLogger(__name__)

_PATH_SCRUB_RE = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s,;'\"]+|/(?:var|tmp|home|srv|etc|Users)/[^\s,;'\"]+)"
)
_EMAIL_SCRUB_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-csrf-token",
        "x-api-key",
        "apikey",
        "x-auth-token",
        "x-session-token",
    }
)
_SAFE_CONTEXT_KEYS = frozenset(
    {"processing_stage", "run_id", "job_id", "error_code", "duration_ms"}
)
_INITIALIZED_SENTRY_DSN: str | None = None


@dataclass(frozen=True)
class SanitizedErrorEvent:
    """Secret-free error notification payload safe for external monitoring sinks."""

    service: str
    environment: str
    request_id: str | None
    method: str | None
    route: str | None
    exception_type: str
    message: str
    timestamp: str


ErrorMonitoringHook = Callable[[SanitizedErrorEvent], None]
_REGISTERED_HOOKS: list[ErrorMonitoringHook] = []


def register_error_hook(hook: ErrorMonitoringHook) -> None:
    """Register an in-process error telemetry callback (e.g. APM/Sentry forwarder)."""
    _REGISTERED_HOOKS.append(hook)


def clear_error_hooks() -> None:
    """Reset registered error hooks (primarily for automated tests)."""
    _REGISTERED_HOOKS.clear()


def sanitize_error_message(raw_message: str, *, max_length: int = 300) -> str:
    """Scrub credentials, URL tokens, and internal filesystem paths from exception messages."""
    redacted = redact_text(raw_message or "")
    redacted = _PATH_SCRUB_RE.sub("[PATH]", redacted)
    compact = " ".join(redacted.split())
    if len(compact) > max_length:
        return f"{compact[: max_length - 3]}..."
    return compact or "Unexpected server error."


def _scrub_sentry_text(raw_value: str, *, max_length: int = 1000) -> str:
    """Scrub secrets, paths, and email addresses for external Sentry events."""
    cleaned = sanitize_error_message(raw_value, max_length=max_length)
    return _EMAIL_SCRUB_RE.sub("[EMAIL]", cleaned)


def _scrub_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    """Recursively scrub dict payloads without breaking scalar telemetry fields."""
    scrubbed: dict[str, Any] = {}
    for raw_key, raw_value in mapping.items():
        key = str(raw_key)
        value = sanitize_value(key, raw_value)
        if isinstance(value, str):
            value = _EMAIL_SCRUB_RE.sub("[EMAIL]", _PATH_SCRUB_RE.sub("[PATH]", value))
        elif isinstance(value, dict):
            value = _scrub_mapping(value)
        elif isinstance(value, list):
            value = [
                _EMAIL_SCRUB_RE.sub("[EMAIL]", _PATH_SCRUB_RE.sub("[PATH]", item))
                if isinstance(item, str)
                else (_scrub_mapping(item) if isinstance(item, dict) else item)
                for item in value
            ]
        scrubbed[key] = value
    return scrubbed


def _scrub_headers(headers: Any) -> Any:
    """Drop auth, cookie, CSRF, and API-key header values from Sentry request metadata."""
    if isinstance(headers, dict):
        return {
            str(k): (
                "[REDACTED]"
                if str(k).lower() in _SENSITIVE_HEADER_KEYS
                else (
                    _EMAIL_SCRUB_RE.sub("[EMAIL]", _PATH_SCRUB_RE.sub("[PATH]", redact_text(v)))
                    if isinstance(v, str)
                    else v
                )
            )
            for k, v in headers.items()
        }
    if isinstance(headers, list):
        cleaned: list[Any] = []
        for entry in headers:
            if isinstance(entry, list | tuple) and len(entry) == 2:
                k, v = str(entry[0]), entry[1]
                safe_v = (
                    "[REDACTED]"
                    if k.lower() in _SENSITIVE_HEADER_KEYS
                    else (
                        _EMAIL_SCRUB_RE.sub("[EMAIL]", _PATH_SCRUB_RE.sub("[PATH]", redact_text(v)))
                        if isinstance(v, str)
                        else v
                    )
                )
                cleaned.append([k, safe_v])
        return cleaned
    return headers


def scrub_sentry_event(event: Any, _hint: Any = None) -> Any:
    """Scrub PII, credentials, cookies, bodies, and file paths before sending to Sentry."""
    if not isinstance(event, dict):
        return event

    req = event.get("request")
    if isinstance(req, dict):
        req.pop("cookies", None)
        req.pop("env", None)
        if "data" in req:
            req["data"] = "[OMITTED]"
        if "headers" in req:
            req["headers"] = _scrub_headers(req["headers"])
        if isinstance(req.get("url"), str):
            req["url"] = _EMAIL_SCRUB_RE.sub(
                "[EMAIL]", _PATH_SCRUB_RE.sub("[PATH]", redact_text(req["url"]))
            )
        query_string = req.get("query_string")
        if isinstance(query_string, str):
            prefixed = query_string if query_string.startswith("?") else f"?{query_string}"
            scrubbed_qs = redact_text(prefixed)
            req["query_string"] = _EMAIL_SCRUB_RE.sub(
                "[EMAIL]", scrubbed_qs if query_string.startswith("?") else scrubbed_qs.lstrip("?")
            )
        elif isinstance(query_string, dict):
            req["query_string"] = _scrub_mapping(query_string)

    user = event.get("user")
    if isinstance(user, dict):
        for pii_key in ("email", "ip_address", "username", "name"):
            user.pop(pii_key, None)

    exception_block = event.get("exception")
    if isinstance(exception_block, dict) and isinstance(exception_block.get("values"), list):
        for exc_entry in exception_block["values"]:
            if not isinstance(exc_entry, dict):
                continue
            if isinstance(exc_entry.get("value"), str):
                exc_entry["value"] = _scrub_sentry_text(exc_entry["value"])
            stack = exc_entry.get("stacktrace")
            if isinstance(stack, dict) and isinstance(stack.get("frames"), list):
                for frame in stack["frames"]:
                    if isinstance(frame, dict):
                        frame.pop("vars", None)
                        if isinstance(frame.get("context_line"), str):
                            frame["context_line"] = _EMAIL_SCRUB_RE.sub(
                                "[EMAIL]", redact_text(frame["context_line"])
                            )
                        for ctx_key in ("pre_context", "post_context"):
                            if isinstance(frame.get(ctx_key), list):
                                frame[ctx_key] = [
                                    _EMAIL_SCRUB_RE.sub("[EMAIL]", redact_text(line))
                                    if isinstance(line, str)
                                    else line
                                    for line in frame[ctx_key]
                                ]

    if isinstance(event.get("message"), str):
        event["message"] = _scrub_sentry_text(event["message"])

    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        if isinstance(logentry.get("formatted"), str):
            logentry["formatted"] = _scrub_sentry_text(logentry["formatted"])
        if isinstance(logentry.get("message"), str):
            logentry["message"] = _scrub_sentry_text(logentry["message"])

    if isinstance(event.get("extra"), dict):
        event["extra"] = _scrub_mapping(event["extra"])

    if isinstance(event.get("contexts"), dict):
        event["contexts"] = _scrub_mapping(event["contexts"])

    breadcrumbs = event.get("breadcrumbs")
    if isinstance(breadcrumbs, dict) and isinstance(breadcrumbs.get("values"), list):
        for crumb in breadcrumbs["values"]:
            if not isinstance(crumb, dict):
                continue
            if isinstance(crumb.get("message"), str):
                crumb["message"] = _scrub_sentry_text(crumb["message"], max_length=500)
            if isinstance(crumb.get("data"), dict):
                crumb["data"] = _scrub_mapping(crumb["data"])

    return event


def init_sentry(settings: Settings) -> bool:
    """Initialize official Sentry FastAPI SDK when SENTRY_DSN is configured outside tests."""
    global _INITIALIZED_SENTRY_DSN

    dsn = (
        settings.sentry_dsn.get_secret_value().strip()
        if settings.sentry_dsn is not None
        else ""
    )
    if not dsn or settings.app_env == "test":
        return False
    if _INITIALIZED_SENTRY_DSN == dsn and sentry_sdk.is_initialized():
        return True

    environment = (settings.sentry_environment or settings.app_env).strip() or settings.app_env
    release = (settings.sentry_release or "").strip() or None
    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=environment,
            release=release,
            traces_sample_rate=settings.sentry_traces_sample_rate,
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            before_send=scrub_sentry_event,
            integrations=[
                FastApiIntegration(transaction_style="endpoint"),
                SqlalchemyIntegration(),
                LoggingIntegration(level=logging.INFO, event_level=None),
            ],
        )
        _INITIALIZED_SENTRY_DSN = dsn
        logger.info("Initialized Sentry error monitoring for environment=%s.", environment)
        return True
    except Exception as exc:
        logger.warning(
            "Failed to initialize Sentry SDK (%s); continuing without Sentry.",
            type(exc).__name__,
            exc_info=False,
        )
        return False


def report_unexpected_error(
    *,
    exc: Exception,
    request_id: str | None,
    route: str | None,
    method: str | None,
    settings: Settings,
    context: dict[str, Any] | None = None,
) -> SanitizedErrorEvent:
    """Dispatch sanitized unexpected-error metadata to hooks, Sentry, and optional webhook."""
    safe_route = redact_text(route) if route else None
    event = SanitizedErrorEvent(
        service=settings.app_name,
        environment=settings.app_env,
        request_id=request_id,
        method=method,
        route=safe_route,
        exception_type=type(exc).__name__,
        message=sanitize_error_message(str(exc)),
        timestamp=datetime.now(UTC).isoformat(),
    )

    if sentry_sdk.is_initialized():
        try:
            with sentry_sdk.new_scope() as scope:
                scope.set_tag("service", settings.app_name)
                scope.set_tag(
                    "environment",
                    (settings.sentry_environment or settings.app_env).strip() or settings.app_env,
                )
                if request_id:
                    scope.set_tag("request_id", request_id)
                if safe_route:
                    scope.set_tag("route", _scrub_sentry_text(safe_route, max_length=200))
                if method:
                    scope.set_tag("method", method)
                for key, value in (context or {}).items():
                    if key in _SAFE_CONTEXT_KEYS and value is not None:
                        scope.set_tag(key, _scrub_sentry_text(str(value), max_length=120))
                sentry_sdk.capture_exception(exc)
        except Exception:
            logger.warning("Failed to capture exception in Sentry SDK.", exc_info=False)

    for hook in list(_REGISTERED_HOOKS):
        try:
            hook(event)
        except Exception:
            logger.warning(
                "Error monitoring hook raised %s", type(exc).__name__, exc_info=False
            )

    webhook = (
        settings.error_monitoring_webhook_url.get_secret_value().strip()
        if settings.error_monitoring_webhook_url is not None
        else ""
    )
    if webhook:
        try:
            httpx.post(
                webhook,
                json=asdict(event),
                timeout=settings.error_monitoring_timeout_seconds,
            )
        except Exception:
            logger.warning("Failed to deliver sanitized error monitoring webhook.", exc_info=False)

    return event


def report_worker_exception(
    *,
    exc: Exception,
    stage: str,
    run_id: object,
    settings: Settings,
    job_id: object | None = None,
    error_code: str | None = None,
    duration_ms: int | None = None,
) -> SanitizedErrorEvent:
    """Report an unexpected background worker failure with safe diagnostic tags."""
    return report_unexpected_error(
        exc=exc,
        request_id=request_id_ctx.get(),
        route=f"worker:{stage}",
        method="TASK",
        settings=settings,
        context={
            "processing_stage": stage,
            "run_id": str(run_id),
            "job_id": str(job_id) if job_id is not None else None,
            "error_code": error_code,
            "duration_ms": duration_ms,
        },
    )


def trim_process_memory() -> None:
    """Collect cyclic garbage and ask glibc to return freed heap arenas to the OS."""
    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            libc = ctypes.CDLL("libc.so.6")
            malloc_trim = getattr(libc, "malloc_trim", None)
            if malloc_trim is not None:
                malloc_trim(0)
        except Exception:
            pass
