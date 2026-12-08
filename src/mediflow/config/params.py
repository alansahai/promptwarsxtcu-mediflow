"""Frozen parameter dataclasses and environment loaders."""

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from mediflow.config.constants import (
    CONFIDENCE_ERROR_CAP,
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    CORS_ORIGINS,
    DEMAND_EPSILON,
    DEPARTURE_HOUR,
    DOW_FACTOR_MAX,
    DOW_FACTOR_MIN,
    DOW_LOOKBACK,
    EARTH_RADIUS_KM,
    EMPTY_HISTORY_CONFIDENCE,
    EXPIRY_SCORE_HORIZON_DAYS,
    EXPIRY_SIM_CAP_DAYS,
    EXPIRY_TRANSFER_BUFFER_DAYS,
    EXPIRY_WATCH_DAYS,
    EXPLAIN_TREND_THRESHOLD,
    FEFO_WINDOW_DAYS,
    FORECAST_CAP_MULTIPLIER,
    FORECAST_HORIZON_DAYS,
    GEMINI_MAX_CHARS,
    GEMINI_MAX_OUTPUT_TOKENS,
    GEMINI_MODEL,
    GEMINI_TEMPERATURE,
    GEMINI_TIMEOUT_SECONDS,
    HIGHER_DEMAND_RATIO,
    HISTORY_DAYS,
    HOURS_PER_DAY,
    LOG_LEVEL,
    MAX_BODY_BYTES,
    MAX_TRANSFER_DISTANCE_KM,
    MAX_TRIPS_PER_PAIR,
    MIN_HISTORY_DAYS,
    MIN_TRANSIT_HOURS,
    ORDER_COVER_DAYS,
    RATE_LIMIT_CALLS,
    RATE_LIMIT_WINDOW_SECONDS,
    RISK_CRITICAL_DAYS,
    RISK_HIGH_DAYS,
    RISK_MEDIUM_DAYS,
    SAFETY_Z,
    SCORE_EXPIRY,
    SCORE_FILL,
    SCORE_PROXIMITY,
    SCORE_URGENCY,
    SIMULATION_AS_OF,
    SOON_MARGIN_DAYS,
    SPIKE_ABSOLUTE,
    SPIKE_CONFIDENCE_PENALTY,
    SPIKE_DECAY,
    SPIKE_HORIZON_DAYS,
    SPIKE_PRIOR_DAYS,
    SPIKE_RATIO,
    SPIKE_RECENT_DAYS,
    STD_WINDOW,
    TRANSFER_COVER_DAYS,
    TREND_DAMPING,
    TREND_WINDOW,
    VEHICLE_CAPACITY_UNITS,
    VEHICLE_SPEED_KMH,
    WMA_WINDOW,
)


@dataclass(frozen=True, slots=True)
class ForecastParams:
    """Knobs for the explainable demand forecast and risk classifier."""

    horizon_days: int = FORECAST_HORIZON_DAYS
    wma_window: int = WMA_WINDOW
    trend_window: int = TREND_WINDOW
    dow_lookback: int = DOW_LOOKBACK
    std_window: int = STD_WINDOW
    min_history_days: int = MIN_HISTORY_DAYS
    trend_damping: float = TREND_DAMPING
    dow_min: float = DOW_FACTOR_MIN
    dow_max: float = DOW_FACTOR_MAX
    spike_ratio: float = SPIKE_RATIO
    spike_absolute: float = SPIKE_ABSOLUTE
    spike_recent_days: int = SPIKE_RECENT_DAYS
    spike_prior_days: int = SPIKE_PRIOR_DAYS
    spike_horizon_days: int = SPIKE_HORIZON_DAYS
    spike_decay: float = SPIKE_DECAY
    spike_confidence_penalty: float = SPIKE_CONFIDENCE_PENALTY
    confidence_min: float = CONFIDENCE_MIN
    confidence_max: float = CONFIDENCE_MAX
    error_cap: float = CONFIDENCE_ERROR_CAP
    empty_confidence: float = EMPTY_HISTORY_CONFIDENCE
    demand_epsilon: float = DEMAND_EPSILON
    cap_multiplier: float = FORECAST_CAP_MULTIPLIER
    critical_days: float = RISK_CRITICAL_DAYS
    high_days: float = RISK_HIGH_DAYS
    medium_days: float = RISK_MEDIUM_DAYS


@dataclass(frozen=True, slots=True)
class TransferLimits:
    """Constraints and score weights for inter-facility redistribution."""

    max_distance_km: float = MAX_TRANSFER_DISTANCE_KM
    speed_kmh: float = VEHICLE_SPEED_KMH
    min_transit_hours: float = MIN_TRANSIT_HOURS
    vehicle_capacity: int = VEHICLE_CAPACITY_UNITS
    max_trips: int = MAX_TRIPS_PER_PAIR
    cover_days: int = TRANSFER_COVER_DAYS
    medium_days: float = RISK_MEDIUM_DAYS
    safety_z: float = SAFETY_Z
    w_urgency: float = SCORE_URGENCY
    w_expiry: float = SCORE_EXPIRY
    w_proximity: float = SCORE_PROXIMITY
    w_fill: float = SCORE_FILL
    expiry_horizon_days: int = EXPIRY_SCORE_HORIZON_DAYS
    demand_epsilon: float = DEMAND_EPSILON
    earth_radius_km: float = EARTH_RADIUS_KM
    higher_demand_ratio: float = HIGHER_DEMAND_RATIO
    departure_hour: int = DEPARTURE_HOUR


@dataclass(frozen=True, slots=True)
class ProcurementParams:
    """Knobs for reorder points, safety stock, and order quantities."""

    safety_z: float = SAFETY_Z
    order_cover_days: int = ORDER_COVER_DAYS
    soon_margin_days: int = SOON_MARGIN_DAYS
    demand_epsilon: float = DEMAND_EPSILON


@dataclass(frozen=True, slots=True)
class ExpiryParams:
    """Knobs for batch expiry actions and transfer eligibility."""

    fefo_window_days: int = FEFO_WINDOW_DAYS
    higher_demand_ratio: float = HIGHER_DEMAND_RATIO
    sim_cap_days: int = EXPIRY_SIM_CAP_DAYS
    demand_epsilon: float = DEMAND_EPSILON
    watch_days: int = EXPIRY_WATCH_DAYS
    hours_per_day: float = HOURS_PER_DAY
    transfer_buffer_days: float = EXPIRY_TRANSFER_BUFFER_DAYS


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Process settings resolved from environment variables or defaults."""

    simulation_as_of: date
    gemini_api_key: str | None
    gemini_model: str
    gemini_timeout_seconds: float
    gemini_max_chars: int
    log_level: str
    rate_limit_calls: int
    rate_limit_window_seconds: int
    max_body_bytes: int
    cors_origins: tuple[str, ...]
    history_days: int
    gemini_temperature: float = GEMINI_TEMPERATURE
    gemini_max_output_tokens: int = GEMINI_MAX_OUTPUT_TOKENS
    explain_trend_threshold: float = EXPLAIN_TREND_THRESHOLD


@dataclass(frozen=True, slots=True)
class EngineParams:
    """Bundled domain tuning parameters injected into SupplyEngine."""

    forecast: ForecastParams = field(default_factory=ForecastParams)
    expiry: ExpiryParams = field(default_factory=ExpiryParams)
    transfer: TransferLimits = field(default_factory=TransferLimits)
    procurement: ProcurementParams = field(default_factory=ProcurementParams)


def configure_logging(level: str) -> None:
    """Configure the root logger once without using print."""
    resolved = getattr(logging, level.upper(), None)
    if not isinstance(resolved, int):
        resolved = logging.INFO
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=resolved,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
    root.setLevel(resolved)


def forecast_params() -> ForecastParams:
    """Return validated forecast parameters."""
    if not RISK_CRITICAL_DAYS < RISK_HIGH_DAYS < RISK_MEDIUM_DAYS:
        raise ValueError("Risk day thresholds must increase.")
    return ForecastParams()


def transfer_limits() -> TransferLimits:
    """Return validated transfer limits and score weights."""
    total = SCORE_URGENCY + SCORE_EXPIRY + SCORE_PROXIMITY + SCORE_FILL
    if abs(total - 1.0) > 1e-6:
        raise ValueError("Transfer score weights must sum to 1.")
    return TransferLimits()


def procurement_params() -> ProcurementParams:
    """Return procurement parameters."""
    return ProcurementParams()


def expiry_params() -> ExpiryParams:
    """Return expiry parameters."""
    return ExpiryParams()


def load_settings(env_path: Path | None = None) -> AppSettings:
    """Load process settings from environment variables and an optional `.env` file."""
    _load_dotenv(env_path or Path(".env"))
    raw_key = os.environ.get("GEMINI_API_KEY", "").strip()
    timeout = _float_env("GEMINI_TIMEOUT_SECONDS", GEMINI_TIMEOUT_SECONDS)
    return AppSettings(
        simulation_as_of=SIMULATION_AS_OF,
        gemini_api_key=raw_key or None,
        gemini_model=os.environ.get("GEMINI_MODEL", GEMINI_MODEL).strip() or GEMINI_MODEL,
        gemini_timeout_seconds=timeout if timeout > 0 else GEMINI_TIMEOUT_SECONDS,
        gemini_max_chars=GEMINI_MAX_CHARS,
        gemini_temperature=GEMINI_TEMPERATURE,
        gemini_max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
        explain_trend_threshold=EXPLAIN_TREND_THRESHOLD,
        log_level=os.environ.get("LOG_LEVEL", LOG_LEVEL).strip().upper() or LOG_LEVEL,
        rate_limit_calls=RATE_LIMIT_CALLS,
        rate_limit_window_seconds=RATE_LIMIT_WINDOW_SECONDS,
        max_body_bytes=MAX_BODY_BYTES,
        cors_origins=CORS_ORIGINS,
        history_days=HISTORY_DAYS,
    )


def _load_dotenv(path: Path) -> None:
    """Populate unset environment variables from a dotenv file."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        key = name.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


def _float_env(name: str, default: float) -> float:
    """Parse a float environment variable, falling back when absent or invalid."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default
