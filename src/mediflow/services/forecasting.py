"""Explainable demand forecasting and stockout risk classification.

Forecasting combines four transparent components without heavy ML dependencies:
1. Linearly weighted moving average (WMA) over recent days.
2. Damped least-squares linear trend over the trailing trend window.
3. Clamped day-of-week seasonal factor from trailing weeks.
4. Recent spike detection that temporarily elevates near-term demand and decays.
"""

import math
from collections import defaultdict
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


def forecast_network(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
    as_of: date,
    params: ForecastParams,
) -> dict[tuple[str, str], ItemForecast]:
    """Compute forecasts for every facility-medicine pair in the network.

    Args:
        facilities: All facilities.
        medicines: All medicines.
        batches: All stock batches, including expired ones.
        consumption: Historical consumption rows.
        as_of: Current simulation date.
        params: Forecasting hyperparameters.

    Returns:
        Mapping from (facility_id, medicine_id) to its ItemForecast.
    """
    batches_by_pair: dict[tuple[str, str], list[StockBatch]] = defaultdict(list)
    for batch in batches:
        batches_by_pair[(batch.facility_id, batch.medicine_id)].append(batch)

    records_by_pair: dict[tuple[str, str], list[ConsumptionRecord]] = defaultdict(list)
    for record in consumption:
        if record.day < as_of:
            records_by_pair[(record.facility_id, record.medicine_id)].append(record)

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


def forecast_pair(
    facility_id: str,
    medicine_id: str,
    batches: list[StockBatch],
    records: list[ConsumptionRecord],
    as_of: date,
    params: ForecastParams,
) -> ItemForecast:
    """Forecast daily demand and stockout timing for one facility-medicine pair.

    Args:
        facility_id: Facility identifier.
        medicine_id: Medicine identifier.
        batches: Batches held at the facility for this medicine.
        records: Historical consumption records before `as_of`.
        as_of: Current simulation date.
        params: Forecasting hyperparameters.

    Returns:
        An ItemForecast containing usable/expired stock, demand metrics, and risk.
    """
    usable_stock = sum(b.quantity for b in batches if b.expiry_date >= as_of)
    expired_stock = sum(b.quantity for b in batches if b.expiry_date < as_of)
    days, series = _build_dense_series(records, as_of)

    if not series:
        return ItemForecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            usable_stock=usable_stock,
            expired_stock=expired_stock,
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

    history_mean, demand_std = _recent_stats(series, params.std_window)
    slope = _damped_slope(series, params.trend_window, params.trend_damping)
    spike_detected, recent_mean = _detect_spike(series, params)
    daily_forecast = _project_daily_demand(
        days, series, slope, spike_detected, recent_mean, as_of, params
    )

    avg_demand = sum(daily_forecast) / len(daily_forecast)
    if avg_demand <= params.demand_epsilon:
        avg_demand = 0.0
        daily_forecast = [0.0] * params.horizon_days

    days_left, out_date = _estimate_stockout(
        usable_stock, daily_forecast, avg_demand, as_of, params
    )
    risk = _classify_risk(days_left, params)
    confidence = _compute_confidence(series, spike_detected, params)

    return ItemForecast(
        facility_id=facility_id,
        medicine_id=medicine_id,
        usable_stock=usable_stock,
        expired_stock=expired_stock,
        average_daily_demand=round(avg_demand, 3),
        history_mean=round(history_mean, 3),
        demand_std=round(demand_std, 3),
        trend_per_day=round(slope, 4),
        spike_detected=spike_detected,
        days_to_stockout=None if days_left is None else round(days_left, 2),
        stockout_date=out_date,
        risk=risk,
        confidence=round(confidence, 2),
        daily_forecast=[round(val, 4) for val in daily_forecast],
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
    values = [float(by_day.get(day, 0)) for day in days]
    return days, values


def _weighted_moving_average(values: list[float], window: int) -> float:
    """Compute linearly weighted moving average over the trailing window."""
    tail = values[-window:]
    if not tail:
        return 0.0
    total_weight = len(tail) * (len(tail) + 1) / 2.0
    weighted_sum = sum((idx + 1) * val for idx, val in enumerate(tail))
    return weighted_sum / total_weight


def _damped_slope(values: list[float], window: int, damping: float) -> float:
    """Compute damped ordinary least-squares slope per day."""
    tail = values[-window:]
    n = len(tail)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(tail) / n
    denom = sum((idx - x_mean) ** 2 for idx in range(n))
    if denom <= 0.0:
        return 0.0
    numer = sum((idx - x_mean) * (val - y_mean) for idx, val in enumerate(tail))
    return (numer / denom) * damping


def _weekday_factors(
    days: list[date], values: list[float], params: ForecastParams
) -> dict[int, float]:
    """Compute clamped day-of-week multipliers from trailing observations."""
    tail_days = days[-params.dow_lookback :]
    tail_vals = values[-params.dow_lookback :]
    overall_mean = sum(tail_vals) / len(tail_vals) if tail_vals else 0.0
    if overall_mean <= params.demand_epsilon:
        return dict.fromkeys(range(7), 1.0)

    buckets: dict[int, list[float]] = defaultdict(list)
    for day, val in zip(tail_days, tail_vals, strict=True):
        buckets[day.weekday()].append(val)

    factors: dict[int, float] = {}
    for wd in range(7):
        samples = buckets.get(wd, [])
        if len(samples) < 2:
            factors[wd] = 1.0
            continue
        raw = (sum(samples) / len(samples)) / overall_mean
        factors[wd] = max(params.dow_min, min(params.dow_max, raw))
    return factors


def _detect_spike(values: list[float], params: ForecastParams) -> tuple[bool, float]:
    """Compare recent mean demand against the preceding baseline median."""
    recent = values[-params.spike_recent_days :]
    recent_mean = sum(recent) / len(recent)
    prior_end = max(0, len(values) - params.spike_recent_days)
    prior_start = max(0, prior_end - params.spike_prior_days)
    prior = sorted(values[prior_start:prior_end])
    if not prior:
        return False, recent_mean
    mid = len(prior) // 2
    prior_median = prior[mid] if len(prior) % 2 == 1 else (prior[mid - 1] + prior[mid]) / 2.0
    if prior_median > params.demand_epsilon:
        is_spike = recent_mean >= params.spike_ratio * prior_median
    else:
        is_spike = recent_mean >= params.spike_absolute
    return is_spike, recent_mean


def _project_daily_demand(
    days: list[date],
    series: list[float],
    slope: float,
    spike_detected: bool,
    recent_mean: float,
    as_of: date,
    params: ForecastParams,
) -> list[float]:
    """Build daily forward demand combining WMA, trend, weekday, and spike decay."""
    wma = _weighted_moving_average(series, params.wma_window)
    dow = _weekday_factors(days, series, params)
    cap = max(recent_mean, wma, 1.0) * params.cap_multiplier

    forecast: list[float] = []
    for offset in range(params.horizon_days):
        target_day = as_of + timedelta(days=offset)
        base = max(0.0, (wma + slope * (offset + 1)) * dow[target_day.weekday()])
        if spike_detected:
            spike_level = recent_mean * (params.spike_decay**offset)
            val = (
                max(base, spike_level)
                if offset < params.spike_horizon_days
                else max(base, (base + spike_level) / 2.0)
            )
        else:
            val = base
        forecast.append(min(cap, max(0.0, val)))
    return forecast


def _recent_stats(values: list[float], window: int) -> tuple[float, float]:
    """Compute sample mean and standard deviation over the trailing window."""
    tail = values[-window:]
    n = len(tail)
    mean = sum(tail) / n
    if n < 2:
        return mean, 0.0
    variance = sum((x - mean) ** 2 for x in tail) / (n - 1)
    return mean, math.sqrt(variance)


def _estimate_stockout(
    usable_stock: int,
    daily_forecast: list[float],
    avg_demand: float,
    as_of: date,
    params: ForecastParams,
) -> tuple[float | None, date | None]:
    """Project fractional days until usable stock reaches zero."""
    if avg_demand <= params.demand_epsilon:
        return None, None
    if usable_stock <= 0:
        return 0.0, as_of

    remaining = float(usable_stock)
    for idx, day_demand in enumerate(daily_forecast):
        if day_demand > params.demand_epsilon and remaining <= day_demand:
            days_left = idx + (remaining / day_demand)
            return days_left, as_of + timedelta(days=int(math.floor(days_left)))
        remaining = max(0.0, remaining - day_demand)

    days_left = len(daily_forecast) + (remaining / avg_demand)
    return days_left, as_of + timedelta(days=int(math.floor(days_left)))


def _classify_risk(days_to_stockout: float | None, params: ForecastParams) -> RiskLevel:
    """Map days of cover to the four-tier risk scale."""
    if days_to_stockout is None:
        return RiskLevel.LOW
    if days_to_stockout <= params.critical_days:
        return RiskLevel.CRITICAL
    if days_to_stockout <= params.high_days:
        return RiskLevel.HIGH
    if days_to_stockout <= params.medium_days:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _compute_confidence(series: list[float], spike_detected: bool, params: ForecastParams) -> float:
    """Estimate forecast confidence from trailing one-step WMA error and history depth."""
    n = len(series)
    eval_start = max(1, n - params.wma_window)
    errors: list[float] = []
    actuals: list[float] = []
    for idx in range(eval_start, n):
        pred = _weighted_moving_average(series[:idx], params.wma_window)
        errors.append(abs(series[idx] - pred))
        actuals.append(series[idx])

    if errors:
        mae = sum(errors) / len(errors)
        scale = max(sum(actuals) / len(actuals), 1.0)
        base = 1.0 - min(0.8, mae / scale)
    else:
        base = params.empty_confidence

    if n < params.min_history_days:
        base *= n / params.min_history_days
    if spike_detected:
        base *= params.spike_confidence_penalty

    return max(params.confidence_min, min(params.confidence_max, base))
