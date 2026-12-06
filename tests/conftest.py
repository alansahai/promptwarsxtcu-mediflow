"""Shared pytest fixtures for deterministic unit and API tests."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from mediflow.config import (
    CORS_ORIGINS,
    DEPARTURE_HOUR,
    HISTORY_DAYS,
    MAX_BODY_BYTES,
    RATE_LIMIT_CALLS,
    RATE_LIMIT_WINDOW_SECONDS,
    SIMULATION_AS_OF,
    AppSettings,
)
from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.clock import FixedClock
from mediflow.main import create_app
from mediflow.services.engine import SupplyEngine


def make_settings(
    *,
    gemini_api_key: str | None = None,
    rate_limit_calls: int = RATE_LIMIT_CALLS,
    max_body_bytes: int = MAX_BODY_BYTES,
) -> AppSettings:
    """Create deterministic test settings without reading local .env files."""
    return AppSettings(
        simulation_as_of=SIMULATION_AS_OF,
        gemini_api_key=gemini_api_key,
        gemini_model="gemini-2.0-flash",
        gemini_timeout_seconds=1.0,
        gemini_max_chars=2000,
        log_level="WARNING",
        rate_limit_calls=rate_limit_calls,
        rate_limit_window_seconds=RATE_LIMIT_WINDOW_SECONDS,
        max_body_bytes=max_body_bytes,
        cors_origins=CORS_ORIGINS,
        history_days=HISTORY_DAYS,
    )


@pytest.fixture
def sim_date() -> date:
    """Return the frozen demo simulation date."""
    return SIMULATION_AS_OF


@pytest.fixture
def clock(sim_date: date) -> FixedClock:
    """Return a deterministic clock at departure hour."""
    return FixedClock(sim_date, DEPARTURE_HOUR)


@pytest.fixture
def seeded_engine(clock: FixedClock) -> SupplyEngine:
    """Return a SupplyEngine loaded with the deterministic seeded network."""
    seed = build_seed(clock.today())
    repo = InMemoryRepository(seed)
    return SupplyEngine(repo=repo, clock=clock, settings=make_settings())


@pytest.fixture
def settings_factory():
    """Return a factory for deterministic test AppSettings."""
    return make_settings


@pytest.fixture
def client() -> TestClient:
    """Return a TestClient bound to a fresh FastAPI app instance."""
    app = create_app(settings=make_settings())
    return TestClient(app)
