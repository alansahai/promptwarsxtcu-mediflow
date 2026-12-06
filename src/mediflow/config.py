"""All thresholds, weights, and scenario constants.

Services receive the frozen parameter objects built here. Numeric literals
that change behaviour do not appear in service code.
"""

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

SIMULATION_AS_OF = date(2026, 12, 6)
RANDOM_SEED = 20261206
HISTORY_DAYS = 90
GENERATED_FACILITY_COUNT = 8
DEPARTURE_HOUR = 8
EARTH_RADIUS_KM = 6371.0
HUB_LATITUDE = 17.40
HUB_LONGITUDE = 78.50
LATITUDE_SPREAD = 1.35
LONGITUDE_SPREAD = 1.35

FORECAST_HORIZON_DAYS = 30
WMA_WINDOW = 14
TREND_WINDOW = 28
DOW_LOOKBACK = 56
STD_WINDOW = 28
MIN_HISTORY_DAYS = 14
TREND_DAMPING = 0.5
DOW_FACTOR_MIN = 0.75
DOW_FACTOR_MAX = 1.35
SPIKE_RATIO = 2.0
SPIKE_ABSOLUTE = 5.0
SPIKE_RECENT_DAYS = 3
SPIKE_PRIOR_DAYS = 28
SPIKE_HORIZON_DAYS = 4
SPIKE_DECAY = 0.8
SPIKE_CONFIDENCE_PENALTY = 0.75
CONFIDENCE_MIN = 0.2
CONFIDENCE_MAX = 0.95
EMPTY_HISTORY_CONFIDENCE = 0.35
DEMAND_EPSILON = 0.05
FORECAST_CAP_MULTIPLIER = 4.0
RISK_CRITICAL_DAYS = 5.0
RISK_HIGH_DAYS = 10.0
RISK_MEDIUM_DAYS = 21.0

SAFETY_Z = 1.65
TRANSFER_COVER_DAYS = 14
ORDER_COVER_DAYS = 28
SOON_MARGIN_DAYS = 7
MAX_TRANSFER_DISTANCE_KM = 150.0
VEHICLE_SPEED_KMH = 45.0
MIN_TRANSIT_HOURS = 1.5
VEHICLE_CAPACITY_UNITS = 80
MAX_TRIPS_PER_PAIR = 3
SCORE_URGENCY = 0.40
SCORE_EXPIRY = 0.25
SCORE_PROXIMITY = 0.20
SCORE_FILL = 0.15
EXPIRY_SCORE_HORIZON_DAYS = 180
HIGHER_DEMAND_RATIO = 1.25
FEFO_WINDOW_DAYS = 60
EXPIRY_WATCH_DAYS = 90
EXPIRY_SIM_CAP_DAYS = 800

RATE_LIMIT_CALLS = 20
RATE_LIMIT_WINDOW_SECONDS = 60
MAX_BODY_BYTES = 65_536
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

GEMINI_MODEL = "gemini-2.0-flash"
GEMINI_TIMEOUT_SECONDS = 2.5
GEMINI_MAX_CHARS = 2000
LOG_LEVEL = "INFO"

REVIEWER_PATTERN = r"^[A-Za-z][A-Za-z .'\-]{1,79}$"
REASON_MIN_LENGTH = 3
REASON_MAX_LENGTH = 400
FACILITY_ID_PATTERN = r"^FAC-[A-Z0-9]{1,8}$"
MEDICINE_ID_PATTERN = r"^MED-[A-Z0-9]{1,8}$"
PROPOSAL_ID_PATTERN = r"^[A-Z0-9-]{4,120}$"

CORS_ORIGINS = ("http://127.0.0.1:8000", "http://localhost:8000")
CSP_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)


@dataclass(frozen=True, slots=True)
class ForecastParams:
    """Knobs for the explainable forecast.

    Args:
        horizon_days: Days of forward demand to build.
        wma_window: Trailing days in the weighted moving average.
        trend_window: Trailing days used for the least-squares slope.
        dow_lookback: Trailing days used for weekday factors.
        std_window: Trailing days used for the demand standard deviation.
        min_history_days: Below this, confidence is scaled down.
        trend_damping: Fraction of the slope applied so trends do not run away.
        dow_min: Lower clamp for a weekday factor.
        dow_max: Upper clamp for a weekday factor.
        spike_ratio: Recent mean must exceed this times the prior median.
        spike_absolute: Spike threshold used when the prior median is zero.
        spike_recent_days: Length of the recent window.
        spike_prior_days: Length of the baseline window before it.
        spike_horizon_days: Near days that keep the elevated spike demand.
        spike_decay: Per-day decay of the spike level.
        spike_confidence_penalty: Multiplier applied to confidence during a spike.
        confidence_min: Floor for the published confidence.
        confidence_max: Ceiling for the published confidence.
        empty_confidence: Confidence used when there is no history.
        demand_epsilon: Demand at or below this is treated as zero.
        cap_multiplier: Forecast cap as a multiple of recent demand.
        critical_days: Days of cover at or below this are CRITICAL.
        high_days: Days of cover at or below this are HIGH.
        medium_days: Days of cover at or below this are MEDIUM.
    """

    horizon_days: int
    wma_window: int
    trend_window: int
    dow_lookback: int
    std_window: int
    min_history_days: int
    trend_damping: float
    dow_min: float
    dow_max: float
    spike_ratio: float
    spike_absolute: float
    spike_recent_days: int
    spike_prior_days: int
    spike_horizon_days: int
    spike_decay: float
    spike_confidence_penalty: float
    confidence_min: float
    confidence_max: float
    empty_confidence: float
    demand_epsilon: float
    cap_multiplier: float
    critical_days: float
    high_days: float
    medium_days: float


@dataclass(frozen=True, slots=True)
class TransferLimits:
    """Constraints and score weights for redistribution.

    Args:
        max_distance_km: Pairs farther apart are not eligible.
        speed_kmh: Assumed vehicle speed.
        min_transit_hours: Floor on door-to-door time.
        vehicle_capacity: Maximum units on one trip.
        max_trips: Maximum trips proposed per receiver and medicine.
        cover_days: Target days of cover used to size a receiver's need.
        medium_days: Only stockouts inside this window are matched.
        safety_z: Service-level coefficient for donor reserve.
        w_urgency: Score weight for how soon the receiver stocks out.
        w_expiry: Score weight for how close the batch is to expiry.
        w_proximity: Score weight for shorter distance.
        w_fill: Score weight for covering more of the need.
        expiry_horizon_days: Days used to scale the expiry score component.
        demand_epsilon: Minimum destination demand that can accept stock.
        earth_radius_km: Radius used by the haversine formula.
        higher_demand_ratio: Ratio that counts as higher demand for expiry.
        departure_hour: Hour of day a vehicle is assumed to leave.
    """

    max_distance_km: float
    speed_kmh: float
    min_transit_hours: float
    vehicle_capacity: int
    max_trips: int
    cover_days: int
    medium_days: float
    safety_z: float
    w_urgency: float
    w_expiry: float
    w_proximity: float
    w_fill: float
    expiry_horizon_days: int
    demand_epsilon: float
    earth_radius_km: float
    higher_demand_ratio: float
    departure_hour: int


@dataclass(frozen=True, slots=True)
class ProcurementParams:
    """Knobs for reorder points and order quantities.

    Args:
        safety_z: Service-level coefficient.
        order_cover_days: Days of demand in the order-up-to level.
        soon_margin_days: Extra days beyond lead time that still count as soon.
        demand_epsilon: Demand at or below this does not raise an order.
    """

    safety_z: float
    order_cover_days: int
    soon_margin_days: int
    demand_epsilon: float


@dataclass(frozen=True, slots=True)
class ExpiryParams:
    """Knobs for batch expiry actions.

    Args:
        fefo_window_days: Earliest batches inside this window are 'use first'.
        higher_demand_ratio: Another site must exceed local demand by this factor.
        sim_cap_days: Maximum days to simulate when projecting batch use.
        demand_epsilon: Demand at or below this consumes nothing.
        watch_days: Near-expiry window used for the wastage-avoided KPI.
    """

    fefo_window_days: int
    higher_demand_ratio: float
    sim_cap_days: int
    demand_epsilon: float
    watch_days: int


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Process settings that may come from the environment.

    Args:
        simulation_as_of: Frozen 'today' for the demo.
        gemini_api_key: Optional key. Empty disables the remote rewrite.
        gemini_model: Model id used when a key is present.
        gemini_timeout_seconds: Socket and wait timeout for one rewrite.
        gemini_max_chars: Maximum rewritten length accepted.
        log_level: Root log level name.
        rate_limit_calls: Mutations allowed per window and client.
        rate_limit_window_seconds: Length of the rate-limit window.
        max_body_bytes: Maximum accepted request body.
        cors_origins: Browser origins allowed to call the API.
        history_days: Length of the seeded history.
    """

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


@dataclass(frozen=True, slots=True)
class MedicineSpec:
    """Catalogue row used by the seeder.

    Args:
        id: Medicine code.
        name: Generic name.
        form: Dose form.
        unit_value: Value of one unit.
        lead_time_days: Supplier lead time.
    """

    id: str
    name: str
    form: str
    unit_value: float
    lead_time_days: int


@dataclass(frozen=True, slots=True)
class FacilitySpec:
    """Fixed facility used by the demo scenario.

    Args:
        id: Facility code.
        name: Display name.
        facility_type: HOSPITAL, PHC, or PHARMACY.
        latitude: WGS84 latitude.
        longitude: WGS84 longitude.
        district: District label.
    """

    id: str
    name: str
    facility_type: str
    latitude: float
    longitude: float
    district: str


@dataclass(frozen=True, slots=True)
class BatchSpec:
    """One opening batch in the demo scenario.

    Args:
        facility_id: Holding facility.
        medicine_id: Medicine.
        suffix: Short lot suffix.
        quantity: Opening units.
        expiry_offset_days: Days from the simulation date. Negative means expired.
    """

    facility_id: str
    medicine_id: str
    suffix: str
    quantity: int
    expiry_offset_days: int


@dataclass(frozen=True, slots=True)
class InboundSpec:
    """One seeded purchase already on the road.

    Args:
        id: Order id.
        facility_id: Destination.
        medicine_id: Medicine.
        quantity: Units.
        eta_offset_days: Days from the simulation date until arrival.
    """

    id: str
    facility_id: str
    medicine_id: str
    quantity: int
    eta_offset_days: int


def forecast_params() -> ForecastParams:
    """Return the forecast parameters, rejecting an inverted risk scale.

    Returns:
        The frozen forecast parameters.

    Raises:
        ValueError: If the risk day-thresholds are not strictly increasing.
    """
    if not RISK_CRITICAL_DAYS < RISK_HIGH_DAYS < RISK_MEDIUM_DAYS:
        raise ValueError("Risk day thresholds must increase.")
    return ForecastParams(
        horizon_days=FORECAST_HORIZON_DAYS,
        wma_window=WMA_WINDOW,
        trend_window=TREND_WINDOW,
        dow_lookback=DOW_LOOKBACK,
        std_window=STD_WINDOW,
        min_history_days=MIN_HISTORY_DAYS,
        trend_damping=TREND_DAMPING,
        dow_min=DOW_FACTOR_MIN,
        dow_max=DOW_FACTOR_MAX,
        spike_ratio=SPIKE_RATIO,
        spike_absolute=SPIKE_ABSOLUTE,
        spike_recent_days=SPIKE_RECENT_DAYS,
        spike_prior_days=SPIKE_PRIOR_DAYS,
        spike_horizon_days=SPIKE_HORIZON_DAYS,
        spike_decay=SPIKE_DECAY,
        spike_confidence_penalty=SPIKE_CONFIDENCE_PENALTY,
        confidence_min=CONFIDENCE_MIN,
        confidence_max=CONFIDENCE_MAX,
        empty_confidence=EMPTY_HISTORY_CONFIDENCE,
        demand_epsilon=DEMAND_EPSILON,
        cap_multiplier=FORECAST_CAP_MULTIPLIER,
        critical_days=RISK_CRITICAL_DAYS,
        high_days=RISK_HIGH_DAYS,
        medium_days=RISK_MEDIUM_DAYS,
    )


def transfer_limits() -> TransferLimits:
    """Return transfer constraints, rejecting weights that do not sum to one.

    Returns:
        The frozen transfer limits.

    Raises:
        ValueError: If the four score weights do not sum to 1.
    """
    total = SCORE_URGENCY + SCORE_EXPIRY + SCORE_PROXIMITY + SCORE_FILL
    if abs(total - 1.0) > 1e-6:
        raise ValueError("Transfer score weights must sum to 1.")
    return TransferLimits(
        max_distance_km=MAX_TRANSFER_DISTANCE_KM,
        speed_kmh=VEHICLE_SPEED_KMH,
        min_transit_hours=MIN_TRANSIT_HOURS,
        vehicle_capacity=VEHICLE_CAPACITY_UNITS,
        max_trips=MAX_TRIPS_PER_PAIR,
        cover_days=TRANSFER_COVER_DAYS,
        medium_days=RISK_MEDIUM_DAYS,
        safety_z=SAFETY_Z,
        w_urgency=SCORE_URGENCY,
        w_expiry=SCORE_EXPIRY,
        w_proximity=SCORE_PROXIMITY,
        w_fill=SCORE_FILL,
        expiry_horizon_days=EXPIRY_SCORE_HORIZON_DAYS,
        demand_epsilon=DEMAND_EPSILON,
        earth_radius_km=EARTH_RADIUS_KM,
        higher_demand_ratio=HIGHER_DEMAND_RATIO,
        departure_hour=DEPARTURE_HOUR,
    )


def procurement_params() -> ProcurementParams:
    """Return procurement parameters.

    Returns:
        The frozen procurement parameters.
    """
    return ProcurementParams(
        safety_z=SAFETY_Z,
        order_cover_days=ORDER_COVER_DAYS,
        soon_margin_days=SOON_MARGIN_DAYS,
        demand_epsilon=DEMAND_EPSILON,
    )


def expiry_params() -> ExpiryParams:
    """Return expiry parameters.

    Returns:
        The frozen expiry parameters.
    """
    return ExpiryParams(
        fefo_window_days=FEFO_WINDOW_DAYS,
        higher_demand_ratio=HIGHER_DEMAND_RATIO,
        sim_cap_days=EXPIRY_SIM_CAP_DAYS,
        demand_epsilon=DEMAND_EPSILON,
        watch_days=EXPIRY_WATCH_DAYS,
    )


def load_settings(env_path: Path | None = None) -> AppSettings:
    """Load process settings from the environment and an optional `.env` file.

    Existing environment variables win over the file. A missing file is ignored.
    The Gemini key is never logged.

    Args:
        env_path: Dotenv file. Defaults to `.env` in the working directory.

    Returns:
        Frozen application settings.
    """
    _load_dotenv(env_path or Path(".env"))
    raw_key = os.environ.get("GEMINI_API_KEY", "").strip()
    timeout = _float_env("GEMINI_TIMEOUT_SECONDS", GEMINI_TIMEOUT_SECONDS)
    return AppSettings(
        simulation_as_of=SIMULATION_AS_OF,
        gemini_api_key=raw_key or None,
        gemini_model=os.environ.get("GEMINI_MODEL", GEMINI_MODEL).strip() or GEMINI_MODEL,
        gemini_timeout_seconds=timeout if timeout > 0 else GEMINI_TIMEOUT_SECONDS,
        gemini_max_chars=GEMINI_MAX_CHARS,
        log_level=os.environ.get("LOG_LEVEL", LOG_LEVEL).strip().upper() or LOG_LEVEL,
        rate_limit_calls=RATE_LIMIT_CALLS,
        rate_limit_window_seconds=RATE_LIMIT_WINDOW_SECONDS,
        max_body_bytes=MAX_BODY_BYTES,
        cors_origins=CORS_ORIGINS,
        history_days=HISTORY_DAYS,
    )


def _load_dotenv(path: Path) -> None:
    """Set unset environment variables from a dotenv file.

    Args:
        path: File to read. Missing files are ignored.
    """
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
    """Read a float environment variable, falling back when it is absent or invalid.

    Args:
        name: Environment variable name.
        default: Value used when the variable is missing or not a float.

    Returns:
        The parsed float, or the default.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


DEMO_MEDICINES: tuple[MedicineSpec, ...] = (
    MedicineSpec("MED-X", "Medicine X", "unit", 25.0, 10),
    MedicineSpec("MED-Y", "Medicine Y", "unit", 40.0, 6),
    MedicineSpec("MED-Z", "Medicine Z", "unit", 18.0, 8),
)

ESSENTIAL_MEDICINES: tuple[MedicineSpec, ...] = (
    MedicineSpec("MED-PARA", "Paracetamol 500mg", "tablet", 2.0, 5),
    MedicineSpec("MED-AMOX", "Amoxicillin 500mg", "capsule", 8.0, 7),
    MedicineSpec("MED-ORS", "ORS (WHO formula)", "sachet", 3.0, 4),
    MedicineSpec("MED-INSU", "Soluble insulin 100 IU/ml", "vial", 120.0, 14),
    MedicineSpec("MED-METF", "Metformin 500mg", "tablet", 4.0, 6),
    MedicineSpec("MED-AMLO", "Amlodipine 5mg", "tablet", 5.0, 6),
    MedicineSpec("MED-SALB", "Salbutamol inhaler 100mcg", "inhaler", 35.0, 8),
    MedicineSpec("MED-OXYT", "Oxytocin 10 IU/ml", "ampoule", 15.0, 5),
    MedicineSpec("MED-ZINC", "Zinc sulfate 20mg", "tablet", 2.0, 4),
    MedicineSpec("MED-ARTA", "Artemether-lumefantrine", "tablet", 18.0, 10),
    MedicineSpec("MED-CIPR", "Ciprofloxacin 500mg", "tablet", 7.0, 7),
    MedicineSpec("MED-ADRN", "Adrenaline 1mg/ml", "ampoule", 20.0, 3),
)

DEMO_FACILITIES: tuple[FacilitySpec, ...] = (
    FacilitySpec("FAC-A", "Riverside District Hospital", "HOSPITAL", 17.40, 78.50, "Riverside"),
    FacilitySpec("FAC-B", "Market Ward Pharmacy", "PHARMACY", 17.70, 78.50, "Market"),
    FacilitySpec("FAC-C", "Hillside Primary Health Centre", "PHC", 17.40, 79.15, "Hillside"),
)

GENERATED_FACILITIES: tuple[FacilitySpec, ...] = (
    FacilitySpec("FAC-04", "Cedar Hill Hospital", "HOSPITAL", 0.0, 0.0, "Cedar"),
    FacilitySpec("FAC-05", "Lakeside Primary Health Centre", "PHC", 0.0, 0.0, "Lakeside"),
    FacilitySpec("FAC-06", "Old Market Pharmacy", "PHARMACY", 0.0, 0.0, "Market"),
    FacilitySpec("FAC-07", "North Gate Hospital", "HOSPITAL", 0.0, 0.0, "North Gate"),
    FacilitySpec("FAC-08", "Riverbend Primary Health Centre", "PHC", 0.0, 0.0, "Riverbend"),
    FacilitySpec("FAC-09", "Station Road Pharmacy", "PHARMACY", 0.0, 0.0, "Station"),
    FacilitySpec("FAC-10", "Westfield Hospital", "HOSPITAL", 0.0, 0.0, "Westfield"),
    FacilitySpec("FAC-11", "Greenbelt Primary Health Centre", "PHC", 0.0, 0.0, "Greenbelt"),
)

DEMO_BATCHES: tuple[BatchSpec, ...] = (
    BatchSpec("FAC-A", "MED-X", "1", 5, 300),
    BatchSpec("FAC-B", "MED-X", "1", 40, 45),
    BatchSpec("FAC-B", "MED-X", "2", 60, 450),
    BatchSpec("FAC-C", "MED-X", "1", 20, 200),
    BatchSpec("FAC-A", "MED-Y", "1", 80, 400),
    BatchSpec("FAC-A", "MED-Y", "E", 5, -5),
    BatchSpec("FAC-B", "MED-Y", "1", 10, 220),
    BatchSpec("FAC-C", "MED-Y", "1", 15, 180),
    BatchSpec("FAC-A", "MED-Z", "1", 20, 260),
    BatchSpec("FAC-B", "MED-Z", "1", 15, 240),
    BatchSpec("FAC-C", "MED-Z", "1", 50, 30),
    BatchSpec("FAC-C", "MED-Z", "2", 70, 500),
)

# Repeating daily consumption. Averages are chosen so Facility A covers about
# four days of Medicine X, while B is long on X and C is short on X.
DEMO_DEMAND: dict[tuple[str, str], tuple[int, ...]] = {
    ("FAC-A", "MED-X"): (1, 1, 1, 2),
    ("FAC-B", "MED-X"): (0, 1),
    ("FAC-C", "MED-X"): (2,),
    ("FAC-A", "MED-Y"): (1, 1, 0),
    ("FAC-B", "MED-Y"): (2,),
    ("FAC-C", "MED-Y"): (1, 2),
    ("FAC-A", "MED-Z"): (1, 2),
    ("FAC-B", "MED-Z"): (1, 1, 2),
    ("FAC-C", "MED-Z"): (1, 0),
}

DEMO_INBOUND: tuple[InboundSpec, ...] = (InboundSpec("PO-1001", "FAC-B", "MED-Y", 6, 4),)

GENERATED_STOCK_MIN = 8
GENERATED_STOCK_MAX = 160
GENERATED_DEMAND_MIN = 0.4
GENERATED_DEMAND_MAX = 3.2
GENERATED_NOISE_MIN = 0.85
GENERATED_NOISE_MAX = 1.15
GENERATED_SEASON_AMPLITUDE = 0.12
GENERATED_EXPIRY_MIN_DAYS = 20
GENERATED_EXPIRY_MAX_DAYS = 420
GENERATED_EXPIRED_CHANCE = 0.08
GENERATED_EXPIRED_OFFSET_DAYS = -12
OVERRIDE_LOW_STOCK = 6
OVERRIDE_HIGH_DAILY = 4
OVERRIDE_NEAR_EXPIRY_QTY = 24
OVERRIDE_NEAR_EXPIRY_DAYS = 18
OVERRIDE_SPARSE_DAYS = 3
