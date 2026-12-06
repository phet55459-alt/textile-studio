"""Structured logging setup with sensitive-data redaction."""

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

request_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_REDACTED = "[REDACTED]"

_SENSITIVE_FIELD_MARKERS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "access_key",
    "secret_key",
    "signed_url",
    "database_url",
    "dsn",
    "artwork_bytes",
    "file_content",
    "image_bytes",
    "pixel_data",
)

_SENSITIVE_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Redact credentials embedded in connection URIs (e.g. postgresql://user:pass@host)
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^:/@\s]+):([^@\s]+)@"), r"\1***:***@"),
    # Redact Bearer authorization headers
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE), rf"\1{_REDACTED}"),
    # Redact sensitive query parameters cleanly before adjacent parameters
    (
        re.compile(
            r"([?&](?:token|sig|signature|apikey|api_key|access_token|"
            r"x-amz-signature|x-amz-security-token)=)[^&\s\"']+",
            re.IGNORECASE,
        ),
        rf"\1{_REDACTED}",
    ),
    # Redact key=value or key: value fragments outside URL query strings
    (
        re.compile(
            r"(?<![?&])\b(password|secret|token|signature|api_key|access_key|"
            r"secret_key|database_url|signed_url)"
            r"\s*([=:])\s*([^\s,;]+)",
            re.IGNORECASE,
        ),
        rf"\1\2{_REDACTED}",
    ),
)

_STANDARD_LOG_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys())


def redact_text(value: str) -> str:
    """Scrub secrets, DSN credentials, and tokens from log text."""
    sanitized = value
    for pattern, replacement in _SENSITIVE_VALUE_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_FIELD_MARKERS)


def sanitize_value(key: str, value: Any) -> Any:
    """Recursively sanitize structured log values."""
    if _is_sensitive_key(key):
        return _REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): sanitize_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [sanitize_value(key, item) for item in value]
    return value


class RedactionFilter(logging.Filter):
    """Logging filter that injects request_id and scrubs sensitive values."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        rendered_message = record.getMessage()
        record.msg = redact_text(rendered_message)
        record.args = ()
        if isinstance(record.exc_text, str):
            record.exc_text = redact_text(record.exc_text)

        for attr_name in list(record.__dict__.keys()):
            if attr_name in _STANDARD_LOG_ATTRS or attr_name == "request_id":
                continue
            record.__dict__[attr_name] = sanitize_value(attr_name, record.__dict__[attr_name])
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit structured JSON log lines."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for attr_name, attr_value in record.__dict__.items():
            if attr_name in _STANDARD_LOG_ATTRS or attr_name in payload:
                continue
            payload[attr_name] = attr_value
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str)


class TextLogFormatter(logging.Formatter):
    """Emit compact human-readable log lines for local debugging."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        req_id = getattr(record, "request_id", None) or "-"
        return f"{ts} {record.levelname:<7} [{req_id}] {record.name}: {record.getMessage()}"


def configure_logging(level: str = "INFO", log_format: str = "json") -> None:
    """Configure root and uvicorn logging with secret redaction."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactionFilter())
    handler.setFormatter(JsonLogFormatter() if log_format == "json" else TextLogFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
