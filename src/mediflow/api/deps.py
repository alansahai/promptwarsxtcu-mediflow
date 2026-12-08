"""FastAPI dependencies, sliding-window rate limiter, query bundles, and pagination."""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, TypeVar

from fastapi import Query, Request

from mediflow.api.schemas import PaginatedResponse
from mediflow.config import (
    DEFAULT_PAGE_SIZE,
    FACILITY_ID_PATTERN,
    MAX_PAGE_OFFSET,
    MAX_PAGE_SIZE,
    MEDICINE_ID_PATTERN,
    AppSettings,
)
from mediflow.domain.exceptions import RateLimitError
from mediflow.domain.models import HealthStatus, RiskLevel
from mediflow.services.engine import SupplyEngine

ItemT = TypeVar("ItemT")
FacilityQuery = Annotated[str | None, Query(pattern=FACILITY_ID_PATTERN)]
MedicineQuery = Annotated[str | None, Query(pattern=MEDICINE_ID_PATTERN)]
LimitQuery = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
OffsetQuery = Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)]


@dataclass(frozen=True, slots=True)
class PageParams:
    """Validated limit/offset pagination window."""

    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class PairFilters:
    """Optional facility and medicine query filters."""

    facility_id: str | None = None
    medicine_id: str | None = None


@dataclass(frozen=True, slots=True)
class ForecastFilters:
    """Optional facility, medicine, and risk query filters for forecasts."""

    facility: str | None = None
    medicine: str | None = None
    risk: RiskLevel | None = None


def get_page_params(limit: LimitQuery = DEFAULT_PAGE_SIZE, offset: OffsetQuery = 0) -> PageParams:
    """Resolve and validate limit/offset query parameters."""
    return PageParams(limit=limit, offset=offset)


def get_pair_filters(
    facility_id: FacilityQuery = None, medicine_id: MedicineQuery = None
) -> PairFilters:
    """Resolve optional facility_id and medicine_id query parameters."""
    return PairFilters(facility_id=facility_id, medicine_id=medicine_id)


def get_forecast_filters(
    facility: FacilityQuery = None,
    medicine: MedicineQuery = None,
    risk: RiskLevel | None = None,
) -> ForecastFilters:
    """Resolve optional facility, medicine, and risk query parameters."""
    return ForecastFilters(facility=facility, medicine=medicine, risk=risk)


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


def paginate(items: list[ItemT], page: PageParams) -> PaginatedResponse[ItemT]:
    """Slice a typed list into a standardized PaginatedResponse."""
    sliced = items[page.offset : page.offset + page.limit]
    return PaginatedResponse(items=sliced, total=len(items), limit=page.limit, offset=page.offset)


def build_health_status(engine: SupplyEngine) -> HealthStatus:
    """Build the shared HealthStatus payload used by /health and /api/v1/health."""
    snap = engine.snapshot()
    return HealthStatus(
        status="ok",
        service="mediflow",
        as_of=snap.as_of,
        data_version=snap.version,
    )
