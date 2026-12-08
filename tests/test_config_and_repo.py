"""Unit tests for config loaders, threshold guards, clock validation, and repository ops."""

from datetime import timedelta
from pathlib import Path

import pytest

from mediflow.api.deps import SlidingWindowRateLimiter
from mediflow.config import (
    configure_logging,
    expiry_params,
    forecast_params,
    load_settings,
    procurement_params,
    transfer_limits,
)
from mediflow.config.params import _float_env, _load_dotenv
from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.clock import FixedClock
from mediflow.domain.exceptions import ConflictError, RateLimitError
from mediflow.domain.models import InboundOrder, InboundSource, StockBatch
from mediflow.services.engine import NetworkSnapshot, SnapshotCache


def test_load_dotenv_and_float_env_edge_cases(tmp_path: Path, monkeypatch) -> None:
    """Dotenv parsing respects existing env vars and float parsing falls back cleanly."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "\n"
        'GEMINI_MODEL="gemini-test"\n'
        "GEMINI_TIMEOUT_SECONDS=4.25\n"
        "INVALID_LINE_WITHOUT_EQUALS\n"
        "LOG_LEVEL='debug'\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GEMINI_MODEL", "existing-wins")
    monkeypatch.delenv("GEMINI_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    _load_dotenv(tmp_path / "missing.env")
    settings = load_settings(env_file)
    assert settings.gemini_model == "existing-wins"
    assert settings.gemini_timeout_seconds == 4.25
    assert settings.log_level == "DEBUG"

    monkeypatch.setenv("BAD_FLOAT", "not-a-number")
    assert _float_env("BAD_FLOAT", 3.5) == 3.5
    assert _float_env("MISSING_FLOAT", 3.5) == 3.5


def test_threshold_validation_guards(monkeypatch) -> None:
    """Inverted risk thresholds or transfer weights not summing to 1 raise ValueError."""
    import mediflow.config.params as params_mod

    monkeypatch.setattr(params_mod, "RISK_CRITICAL_DAYS", 12.0)
    with pytest.raises(ValueError, match="increase"):
        forecast_params()

    monkeypatch.setattr(params_mod, "SCORE_URGENCY", 0.9)
    with pytest.raises(ValueError, match="sum to 1"):
        transfer_limits()

    assert procurement_params().safety_z > 0
    assert expiry_params().fefo_window_days > 0


def test_fixed_clock_bounds_and_hour_property(sim_date) -> None:
    """FixedClock rejects out-of-range hours and exposes the configured departure hour."""
    clock = FixedClock(sim_date, 9)
    assert clock.hour == 9
    assert clock.now().hour == 9
    with pytest.raises(ValueError, match="0 and 23"):
        FixedClock(sim_date, -1)
    with pytest.raises(ValueError, match="0 and 23"):
        FixedClock(sim_date, 24)


def test_repository_add_batch_inbound_conflicts_and_sequence(sim_date) -> None:
    """add_batch, duplicate add_inbound, and next_batch_id enforce uniqueness."""
    repo = InMemoryRepository(build_seed(sim_date))
    first_id = repo.next_batch_id()
    second_id = repo.next_batch_id()
    assert first_id != second_id
    assert first_id.startswith("B-RCV-")

    batch = StockBatch(
        id=first_id,
        facility_id="FAC-A",
        medicine_id="MED-X",
        batch_number="LOT-RCV-1",
        quantity=10,
        expiry_date=sim_date + timedelta(days=90),
    )
    repo.add_batch(batch)
    with pytest.raises(ConflictError, match="already exists"):
        repo.add_batch(batch)

    order = InboundOrder(
        id="PO-TEST-999",
        facility_id="FAC-A",
        medicine_id="MED-X",
        quantity=15,
        eta=sim_date + timedelta(days=3),
        source=InboundSource.PURCHASE,
    )
    repo.add_inbound(order)
    with pytest.raises(ConflictError, match="already exists"):
        repo.add_inbound(order)


def test_configure_logging_unknown_level_falls_back() -> None:
    """Unknown log level names safely fall back to INFO without crashing."""
    configure_logging("NOT_A_LEVEL")


def test_snapshot_cache_and_rate_limiter_classes(seeded_engine) -> None:
    """SnapshotCache caches by version and SlidingWindowRateLimiter expires old hits."""
    cache = SnapshotCache()
    calls = 0
    snap = seeded_engine.snapshot()

    def build_once(ver: int) -> NetworkSnapshot:
        nonlocal calls
        calls += 1
        return snap

    assert cache.get_or_build(1, build_once) is snap
    assert cache.get_or_build(1, build_once) is snap
    assert calls == 1
    cache.invalidate()
    assert cache.get_or_build(1, build_once) is snap
    assert calls == 2

    now = 100.0
    limiter = SlidingWindowRateLimiter(max_calls=2, window_seconds=10, time_fn=lambda: now)
    limiter.check("127.0.0.1")
    limiter.check("127.0.0.1")
    with pytest.raises(RateLimitError):
        limiter.check("127.0.0.1")
    now = 111.0
    limiter.check("127.0.0.1")
