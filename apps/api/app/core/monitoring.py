"""Sanitized error-monitoring hooks for unhandled server errors (`TAD §21`, `Security §14`)."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import httpx

from app.core.config import Settings
from app.core.logging import redact_text

logger = logging.getLogger(__name__)

_PATH_SCRUB_RE = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s,;'\"]+|/(?:var|tmp|home|srv|etc|Users)/[^\s,;'\"]+)"
)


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


def report_unexpected_error(
    *,
    exc: Exception,
    request_id: str | None,
    route: str | None,
    method: str | None,
    settings: Settings,
) -> SanitizedErrorEvent:
    """Dispatch sanitized unexpected-error metadata to hooks and optional webhook."""
    event = SanitizedErrorEvent(
        service=settings.app_name,
        environment=settings.app_env,
        request_id=request_id,
        method=method,
        route=redact_text(route) if route else None,
        exception_type=type(exc).__name__,
        message=sanitize_error_message(str(exc)),
        timestamp=datetime.now(UTC).isoformat(),
    )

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
