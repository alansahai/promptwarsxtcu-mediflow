"""Pure time-series helpers for WMA, damped trend, weekday factors, spikes, and confidence."""

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import ForecastParams
from mediflow.domain.models import RiskLevel


@dataclass(frozen=True, slots=True)
class SeriesProjectionInput:
    """Intermediate series statistics passed to forward daily projection."""

    days: list[date]
    series: list[float]
    slope: float
    spike_detected: bool
    recent_mean: float
    as_of: date


def weighted_moving_average(values: list[float], window: int) -> float:
    """Compute linearly weighted moving average over the trailing window."""
    tail = values[-window:]
    if not tail:
        return 0.0
    total_weight = len(tail) * (len(tail) + 1) / 2.0
    weighted_sum = sum((idx + 1) * val for idx, val in enumerate(tail))
    return weighted_sum / total_weight


def damped_slope(values: list[float], window: int, damping: float) -> float:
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


def weekday_factors(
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
    return {wd: _clamp_weekday_ratio(buckets.get(wd, []), overall_mean, params) for wd in range(7)}


def _clamp_weekday_ratio(
    samples: list[float], overall_mean: float, params: ForecastParams
) -> float:
    """Clamp one weekday's mean ratio relative to overall mean."""
    if len(samples) < 2:
        return 1.0
    raw = (sum(samples) / len(samples)) / overall_mean
    return max(params.dow_min, min(params.dow_max, raw))


def detect_spike(values: list[float], params: ForecastParams) -> tuple[bool, float]:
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
        return recent_mean >= params.spike_ratio * prior_median, recent_mean
    return recent_mean >= params.spike_absolute, recent_mean


def project_daily_demand(data: SeriesProjectionInput, params: ForecastParams) -> list[float]:
    """Build daily forward demand combining WMA, trend, weekday, and spike decay."""
    wma = weighted_moving_average(data.series, params.wma_window)
    dow = weekday_factors(data.days, data.series, params)
    cap = max(data.recent_mean, wma, 1.0) * params.cap_multiplier
    forecast: list[float] = []
    for offset in range(params.horizon_days):
        wd = (data.as_of + timedelta(days=offset)).weekday()
        base = max(0.0, (wma + data.slope * (offset + 1)) * dow[wd])
        val = _apply_spike_step(base, offset, data, params)
        forecast.append(min(cap, max(0.0, val)))
    return forecast


def _apply_spike_step(
    base: float, offset: int, data: SeriesProjectionInput, params: ForecastParams
) -> float:
    """Blend decaying spike demand into a single forecast day."""
    if not data.spike_detected:
        return base
    spike_level = data.recent_mean * (params.spike_decay**offset)
    if offset < params.spike_horizon_days:
        return max(base, spike_level)
    return max(base, (base + spike_level) / 2.0)


def recent_stats(values: list[float], window: int) -> tuple[float, float]:
    """Compute sample mean and standard deviation over the trailing window."""
    tail = values[-window:]
    n = len(tail)
    mean = sum(tail) / n
    if n < 2:
        return mean, 0.0
    variance = sum((x - mean) ** 2 for x in tail) / (n - 1)
    return mean, math.sqrt(variance)


def estimate_stockout(
    usable_stock: int,
    daily_forecast: list[float],
    avg_demand: float,
    ctx: tuple[date, ForecastParams],
) -> tuple[float | None, date | None]:
    """Project fractional days until usable stock reaches zero."""
    as_of, params = ctx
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


def classify_risk(days_to_stockout: float | None, params: ForecastParams) -> RiskLevel:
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


def compute_confidence(series: list[float], spike_detected: bool, params: ForecastParams) -> float:
    """Estimate forecast confidence from trailing one-step WMA error and history depth."""
    n = len(series)
    eval_start = max(1, n - params.wma_window)
    errors = [
        abs(series[idx] - weighted_moving_average(series[:idx], params.wma_window))
        for idx in range(eval_start, n)
    ]
    actuals = series[eval_start:n]
    if errors:
        mae = sum(errors) / len(errors)
        scale = max(sum(actuals) / len(actuals), 1.0)
        base = 1.0 - min(params.error_cap, mae / scale)
    else:
        base = params.empty_confidence
    if n < params.min_history_days:
        base *= n / params.min_history_days
    if spike_detected:
        base *= params.spike_confidence_penalty
    return max(params.confidence_min, min(params.confidence_max, base))
