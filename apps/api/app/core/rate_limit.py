"""Thread-safe sliding-window rate limiter for sensitive authentication endpoints."""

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


def rate_limit(bucket_name: str) -> Callable[[Request, Settings], None]:
    """Return a FastAPI dependency enforcing rate limits on the named auth bucket."""

    def _dependency(
        request: Request,
        settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> None:
        client_key = _extract_client_key(request)
        _rate_limiter.check_and_consume(
            f"{bucket_name}:{client_key}",
            limit=settings.auth_rate_limit_requests,
            window_seconds=settings.auth_rate_limit_window_seconds,
        )

    return _dependency
