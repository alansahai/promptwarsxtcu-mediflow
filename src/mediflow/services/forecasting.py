"""Explainable demand forecasting and stockout risk classification."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import ForecastParams
from mediflow.domain.models import (
    ConsumptionRecord,
    Facility,
    ItemForecast,
    Medicine,
    RiskLevel,
    StockBatch,
)
from mediflow.services.forecast_math import (
    classify_risk,
    compute_confidence,
    damped_slope,
    detect_spike,
    estimate_stockout,
    project_daily_demand,
    recent_stats,
)


def forecast_network(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
    as_of: date,
    params: ForecastParams,
) -> dict[tuple[str, str], ItemForecast]:
    """Compute forecasts for every facility-medicine pair in the network."""
    batches_by_pair = _group_batches(batches)
    records_by_pair = _group_records(consumption, as_of)
    results: dict[tuple[str, str], ItemForecast] = {}
    for facility in facilities:
        for medicine in medicines:
            key = (facility.id, medicine.id)
            results[key] = forecast_pair(
                facility_id=facility.id,
                medicine_id=medicine.id,
                batches=batches_by_pair.get(key, []),
                records=records_by_pair.get(key, []),
                as_of=as_of,
                params=params,
            )
    return results


def _group_batches(batches: list[StockBatch]) -> dict[tuple[str, str], list[StockBatch]]:
    """Index batches by (facility_id, medicine_id)."""
    grouped: dict[tuple[str, str], list[StockBatch]] = defaultdict(list)
    for batch in batches:
        grouped[(batch.facility_id, batch.medicine_id)].append(batch)
    return grouped


def _group_records(
    consumption: list[ConsumptionRecord], as_of: date
) -> dict[tuple[str, str], list[ConsumptionRecord]]:
    """Index historical consumption rows strictly prior to `as_of`."""
    grouped: dict[tuple[str, str], list[ConsumptionRecord]] = defaultdict(list)
    for record in consumption:
        if record.day < as_of:
            grouped[(record.facility_id, record.medicine_id)].append(record)
    return grouped


@dataclass(frozen=True, slots=True)
class _StockCounts:
    """Usable and expired opening stock for one facility-medicine pair."""

    facility_id: str
    medicine_id: str
    usable: int
    expired: int


def forecast_pair(
    facility_id: str,
    medicine_id: str,
    batches: list[StockBatch],
    records: list[ConsumptionRecord],
    as_of: date,
    params: ForecastParams,
) -> ItemForecast:
    """Forecast daily demand and stockout timing for one facility-medicine pair."""
    counts = _StockCounts(
        facility_id=facility_id,
        medicine_id=medicine_id,
        usable=sum(b.quantity for b in batches if b.expiry_date >= as_of),
        expired=sum(b.quantity for b in batches if b.expiry_date < as_of),
    )
    days, series = _build_dense_series(records, as_of)
    if not series:
        return _empty_history_forecast(counts, params)
    return _build_active_forecast(counts, days, series, as_of, params)


def _empty_history_forecast(counts: _StockCounts, params: ForecastParams) -> ItemForecast:
    """Return a zero-demand forecast when no consumption history exists."""
    return ItemForecast(
        facility_id=counts.facility_id,
        medicine_id=counts.medicine_id,
        usable_stock=counts.usable,
        expired_stock=counts.expired,
        average_daily_demand=0.0,
        history_mean=0.0,
        demand_std=0.0,
        trend_per_day=0.0,
        spike_detected=False,
        days_to_stockout=None,
        stockout_date=None,
        risk=RiskLevel.LOW,
        confidence=round(params.empty_confidence, 2),
        daily_forecast=[0.0] * params.horizon_days,
    )


def _build_active_forecast(
    counts: _StockCounts,
    days: list[date],
    series: list[float],
    as_of: date,
    params: ForecastParams,
) -> ItemForecast:
    """Compute active-history demand projection, risk, and confidence."""
    history_mean, demand_std = recent_stats(series, params.std_window)
    slope = damped_slope(series, params.trend_window, params.trend_damping)
    spike_detected, recent_mean = detect_spike(series, params)
    daily = project_daily_demand(days, series, slope, spike_detected, recent_mean, as_of, params)
    avg_demand = sum(daily) / len(daily)
    if avg_demand <= params.demand_epsilon:
        avg_demand, daily = 0.0, [0.0] * params.horizon_days
    days_left, out_date = estimate_stockout(counts.usable, daily, avg_demand, as_of, params)
    conf = round(compute_confidence(series, spike_detected, params), 2)
    return _assemble_active_forecast(
        counts,
        (avg_demand, history_mean, demand_std, slope),
        spike_detected,
        days_left,
        out_date,
        conf,
        daily,
        params,
    )


def _assemble_active_forecast(
    counts: _StockCounts,
    metrics: tuple[float, float, float, float],
    spike_detected: bool,
    days_left: float | None,
    out_date: date | None,
    conf: float,
    daily: list[float],
    params: ForecastParams,
) -> ItemForecast:
    """Construct the validated ItemForecast model from computed metrics."""
    avg_demand, history_mean, demand_std, slope = metrics
    return ItemForecast(
        facility_id=counts.facility_id,
        medicine_id=counts.medicine_id,
        usable_stock=counts.usable,
        expired_stock=counts.expired,
        average_daily_demand=round(avg_demand, 3),
        history_mean=round(history_mean, 3),
        demand_std=round(demand_std, 3),
        trend_per_day=round(slope, 4),
        spike_detected=spike_detected,
        days_to_stockout=None if days_left is None else round(days_left, 2),
        stockout_date=out_date,
        risk=classify_risk(days_left, params),
        confidence=conf,
        daily_forecast=[round(val, 4) for val in daily],
    )


def _build_dense_series(
    records: list[ConsumptionRecord], as_of: date
) -> tuple[list[date], list[float]]:
    """Build a contiguous daily consumption series from the first recorded day."""
    by_day: dict[date, int] = {}
    for row in records:
        if row.day < as_of:
            by_day[row.day] = by_day.get(row.day, 0) + row.quantity
    if not by_day:
        return [], []
    first_day = min(by_day)
    total_days = (as_of - first_day).days
    days = [first_day + timedelta(days=offset) for offset in range(total_days)]
    return days, [float(by_day.get(day, 0)) for day in days]
