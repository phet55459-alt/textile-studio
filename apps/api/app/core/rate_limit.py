"""Thread-safe sliding-window rate limiter for sensitive authentication endpoints."""

import hashlib
import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Depends, Request

from app.core.config import Settings, get_settings
from app.core.errors import RateLimitError


class InMemoryRateLimiter:
    """Per-key sliding-window rate limiter (drop-in interface for future Redis backing)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check_and_consume(self, key: str, *, limit: int, window_seconds: int) -> None:
        """Record an event or raise RateLimitError if the window quota is exceeded."""
        now = time.monotonic()
        cutoff = now - window_seconds

        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - now))
                raise RateLimitError(retry_after_seconds=retry_after)

            bucket.append(now)

    def reset(self) -> None:
        """Clear all tracked rate-limit buckets (used by automated tests)."""
        with self._lock:
            self._events.clear()


_rate_limiter = InMemoryRateLimiter()


def get_rate_limiter() -> InMemoryRateLimiter:
    """Return the active rate limiter instance."""
    return _rate_limiter


def _extract_client_key(request: Request) -> str:
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(
    bucket_name: str,
    *,
    limit_attr: str = "auth_rate_limit_requests",
    window_attr: str = "auth_rate_limit_window_seconds",
    scope_org_path: bool = False,
) -> Callable[[Request, Settings], None]:
    """Return a FastAPI dependency enforcing sliding-window rate limits per bucket & client."""

    def _dependency(
        request: Request,
        settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> None:
        client_key = _extract_client_key(request)
        if scope_org_path:
            org_scope = str(request.path_params.get("organization_id") or "global")
            bucket_key = f"{bucket_name}:{org_scope}:{client_key}"
        else:
            bucket_key = f"{bucket_name}:{client_key}"
        limit = int(getattr(settings, limit_attr, settings.auth_rate_limit_requests))
        window_seconds = int(
            getattr(settings, window_attr, settings.auth_rate_limit_window_seconds)
        )
        _rate_limiter.check_and_consume(
            bucket_key,
            limit=limit,
            window_seconds=window_seconds,
        )

    return _dependency


def enforce_email_rate_limit(
    bucket_name: str,
    *,
    email: str,
    limit: int,
    window_seconds: int,
) -> None:
    """Apply per-account sliding-window protection keyed by a SHA-256 hash (no raw PII)."""
    normalized = email.strip().lower()
    email_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    _rate_limiter.check_and_consume(
        f"{bucket_name}:email:{email_hash}",
        limit=limit,
        window_seconds=window_seconds,
    )
