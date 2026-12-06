"""FastAPI dependencies, sliding-window rate limiter, and generic pagination."""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import TypeVar

from fastapi import Request

from mediflow.api.schemas import PaginatedResponse
from mediflow.config import AppSettings
from mediflow.domain.exceptions import RateLimitError
from mediflow.domain.models import HealthStatus
from mediflow.services.engine import SupplyEngine

ItemT = TypeVar("ItemT")


class SlidingWindowRateLimiter:
    """Thread-safe in-memory rate limiter keyed by client address."""

    def __init__(
        self,
        max_calls: int,
        window_seconds: int,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialise the sliding-window rate limiter state."""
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


def paginate(items: list[ItemT], limit: int, offset: int) -> PaginatedResponse[ItemT]:
    """Slice a typed list into a standardized PaginatedResponse."""
    sliced = items[offset : offset + limit]
    return PaginatedResponse(items=sliced, total=len(items), limit=limit, offset=offset)


def build_health_status(engine: SupplyEngine) -> HealthStatus:
    """Build the shared HealthStatus payload used by /health and /api/v1/health."""
    snap = engine.snapshot()
    return HealthStatus(
        status="ok",
        service="mediflow",
        as_of=snap.as_of,
        data_version=snap.version,
    )
