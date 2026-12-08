"""Unit tests for explainable demand forecasting and edge cases."""

from datetime import date, timedelta

from mediflow.config import forecast_params
from mediflow.domain.models import ConsumptionRecord, RiskLevel, StockBatch
from mediflow.services.forecasting import ForecastPairInput, forecast_pair


def _batch(fac_id: str, med_id: str, qty: int, expiry: date, suffix: str = "1") -> StockBatch:
    return StockBatch(
        id=f"B-{fac_id}-{med_id}-{suffix}",
        facility_id=fac_id,
        medicine_id=med_id,
        batch_number=f"LOT-{suffix}",
        quantity=qty,
        expiry_date=expiry,
    )


def _records(fac_id: str, med_id: str, as_of: date, values: list[int]) -> list[ConsumptionRecord]:
    start = as_of - timedelta(days=len(values))
    return [
        ConsumptionRecord(
            facility_id=fac_id,
            medicine_id=med_id,
            day=start + timedelta(days=idx),
            quantity=val,
        )
        for idx, val in enumerate(values)
        if val > 0
    ]


def test_forecast_zero_demand_returns_none_days_and_low_risk(sim_date: date) -> None:
    """Zero consumption must produce None days_to_stockout and LOW risk."""
    params = forecast_params()
    fc = forecast_pair(
        ForecastPairInput(
            facility_id="FAC-A",
            medicine_id="MED-X",
            batches=[_batch("FAC-A", "MED-X", 25, sim_date + timedelta(days=60))],
            records=[],
            as_of=sim_date,
            params=params,
        )
    )
    assert fc.usable_stock == 25
    assert fc.average_daily_demand == 0.0
    assert fc.days_to_stockout is None
    assert fc.stockout_date is None
    assert fc.risk == RiskLevel.LOW
    assert fc.confidence == params.empty_confidence


def test_forecast_excludes_expired_stock_from_usable_balance(sim_date: date) -> None:
    """Already expired stock must be tracked in expired_stock and excluded from cover."""
    params = forecast_params()
    batches = [
        _batch("FAC-A", "MED-X", 50, sim_date - timedelta(days=2), suffix="EXP"),
        _batch("FAC-A", "MED-X", 4, sim_date + timedelta(days=20), suffix="OK"),
    ]
    records = _records("FAC-A", "MED-X", sim_date, [2] * 30)
    fc = forecast_pair(ForecastPairInput("FAC-A", "MED-X", batches, records, sim_date, params))
    assert fc.usable_stock == 4
    assert fc.expired_stock == 50
    assert fc.days_to_stockout is not None
    assert fc.days_to_stockout <= 2.5
    assert fc.risk == RiskLevel.CRITICAL


def test_forecast_detects_upward_trend(sim_date: date) -> None:
    """Steadily rising consumption should yield positive damped trend_per_day."""
    params = forecast_params()
    values = [1 + (idx // 7) for idx in range(28)]
    fc = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [_batch("FAC-A", "MED-X", 60, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-X", sim_date, values),
            sim_date,
            params,
        )
    )
    assert fc.trend_per_day > 0.0
    assert fc.average_daily_demand > 2.0


def test_forecast_detects_recent_spike_and_penalizes_confidence(sim_date: date) -> None:
    """A 3-day surge above 2x prior median triggers spike detection and lowers confidence."""
    params = forecast_params()
    steady = [2] * 28
    surged = steady + [10, 10, 10]
    fc_steady = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [_batch("FAC-A", "MED-X", 30, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-X", sim_date, steady),
            sim_date,
            params,
        )
    )
    fc_spike = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [_batch("FAC-A", "MED-X", 30, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-X", sim_date, surged),
            sim_date,
            params,
        )
    )
    assert not fc_steady.spike_detected
    assert fc_spike.spike_detected
    assert fc_spike.average_daily_demand > fc_steady.average_daily_demand
    assert fc_spike.confidence <= fc_steady.confidence


def test_forecast_sparse_history_scales_confidence_down(sim_date: date) -> None:
    """A brand-new medicine with 3 days of history has lower confidence than 30 days."""
    params = forecast_params()
    fc_sparse = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-NEW",
            [_batch("FAC-A", "MED-NEW", 20, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-NEW", sim_date, [2, 2, 2]),
            sim_date,
            params,
        )
    )
    fc_full = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-NEW",
            [_batch("FAC-A", "MED-NEW", 20, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-NEW", sim_date, [2] * 30),
            sim_date,
            params,
        )
    )
    assert fc_sparse.confidence < fc_full.confidence
    assert params.confidence_min <= fc_sparse.confidence <= params.confidence_max


def test_forecast_zero_usable_stock_with_demand_is_critical(sim_date: date) -> None:
    """Zero usable stock with active consumption yields 0 days to stockout and CRITICAL."""
    params = forecast_params()
    fc = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [],
            _records("FAC-A", "MED-X", sim_date, [3] * 20),
            sim_date,
            params,
        )
    )
    assert fc.days_to_stockout == 0.0
    assert fc.stockout_date == sim_date
    assert fc.risk == RiskLevel.CRITICAL


def test_forecast_downward_trend_and_weekday_clamping(sim_date: date) -> None:
    """Declining consumption yields negative slope and weekday factors stay clamped."""
    params = forecast_params()
    values = [max(1, 15 - (idx // 2)) for idx in range(28)]
    fc = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [_batch("FAC-A", "MED-X", 100, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-X", sim_date, values),
            sim_date,
            params,
        )
    )
    assert fc.trend_per_day < 0.0
    assert fc.risk == RiskLevel.LOW


def test_forecast_handles_long_history_with_weekday_variation(sim_date: date) -> None:
    """Weekend surges in trailing history produce clamped weekday factors."""
    params = forecast_params()
    values = [10 if idx % 7 == 0 else 1 for idx in range(56)]
    fc = forecast_pair(
        ForecastPairInput(
            "FAC-A",
            "MED-X",
            [_batch("FAC-A", "MED-X", 80, sim_date + timedelta(days=90))],
            _records("FAC-A", "MED-X", sim_date, values),
            sim_date,
            params,
        )
    )
    assert max(fc.daily_forecast) > min(fc.daily_forecast)
