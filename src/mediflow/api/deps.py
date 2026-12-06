"""FastAPI dependencies, sliding-window rate limiter, and pagination helpers."""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request

from mediflow.api.schemas import PaginatedResponse
from mediflow.config import AppSettings
from mediflow.domain.exceptions import RateLimitError
from mediflow.services.engine import SupplyEngine


class SlidingWindowRateLimiter:
    """Thread-safe in-memory rate limiter keyed by client address.

    Args:
        max_calls: Maximum allowed requests per window.
        window_seconds: Sliding window length in seconds.
        time_fn: Monotonic clock function for deterministic testing.
    """

    def __init__(
        self,
        max_calls: int,
        window_seconds: int,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_calls = max_calls
        self._window_seconds = window_seconds
        self._time_fn = time_fn
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        """Record one request for `key` and raise RateLimitError if exceeded."""
        now = self._time_fn()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_calls:
                raise RateLimitError(
                    f"Rate limit exceeded ({self._max_calls} mutations per "
                    f"{self._window_seconds}s). Please wait before retrying."
                )
            bucket.append(now)


def get_engine(request: Request) -> SupplyEngine:
    """Resolve the application SupplyEngine from FastAPI app state."""
    engine: SupplyEngine = request.app.state.engine
    return engine


def get_settings(request: Request) -> AppSettings:
    """Resolve the application settings from FastAPI app state."""
    settings: AppSettings = request.app.state.settings
    return settings


def enforce_mutation_rate_limit(request: Request) -> None:
    """FastAPI dependency enforcing the per-client rate limit on mutating routes."""
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    client_host = request.client.host if request.client else "unknown"
    limiter.check(client_host)


def paginate(items: list[object], limit: int, offset: int) -> PaginatedResponse[object]:
    """Slice a list into a standardized PaginatedResponse."""
    sliced = items[offset : offset + limit]
    return PaginatedResponse(items=sliced, total=len(items), limit=limit, offset=offset)
