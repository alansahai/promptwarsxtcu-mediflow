"""Pydantic domain models shared by services and the API."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from mediflow.domain.enums import (
    ExpiryAction,
    FacilityType,
    InboundSource,
    RecommendedAction,
    RiskLevel,
    TransferStatus,
    Urgency,
)
from mediflow.domain.insights import (
    DashboardSummary,
    HealthStatus,
    Insight,
    KpiDelta,
    ProjectionPoint,
)

__all__ = [
    "AuditEntry",
    "ConsumptionRecord",
    "DashboardSummary",
    "ExpiryAction",
    "ExpiryAssessment",
    "Facility",
    "FacilityType",
    "HealthStatus",
    "InboundOrder",
    "InboundSource",
    "Insight",
    "ItemForecast",
    "KpiDelta",
    "Medicine",
    "ProcurementRecommendation",
    "ProjectionPoint",
    "RecommendedAction",
    "RiskLevel",
    "SpikeResult",
    "StockBatch",
    "TransferProposal",
    "TransferStatus",
    "Urgency",
]


class _Model(BaseModel):
    """Frozen model that rejects unexpected fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Facility(_Model):
    """A hospital, primary health centre, or community pharmacy.

    Args:
        id: Stable facility code.
        name: Display name of the facility.
        facility_type: Role in the network.
        latitude: WGS84 latitude.
        longitude: WGS84 longitude.
        district: District label inside the fictional region.
    """

    id: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=80)
    facility_type: FacilityType
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    district: str = Field(min_length=2, max_length=40)
    cold_chain_capable: bool = True


class Medicine(_Model):
    """An essential medicine tracked as a single stock-keeping unit.

    Args:
        id: Stable medicine code.
        name: Generic name and strength.
        form: Pack or dose form.
        unit_value: Value of one unit in unnamed currency units.
        lead_time_days: Supplier lead time used for reorder points.
    """

    id: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=80)
    form: str = Field(min_length=2, max_length=40)
    unit_value: float = Field(ge=0)
    lead_time_days: int = Field(ge=1, le=60)
    cold_chain_required: bool = False


class StockBatch(_Model):
    """A physical batch sitting at one facility.

    Args:
        id: Stable batch identifier.
        facility_id: Where the batch is held.
        medicine_id: What it contains.
        batch_number: Human-readable lot number.
        quantity: Units still on hand. Expired units stay here until removed.
        expiry_date: Last day the batch may be dispensed.
    """

    id: str = Field(min_length=2, max_length=64)
    facility_id: str
    medicine_id: str
    batch_number: str = Field(min_length=2, max_length=40)
    quantity: int = Field(ge=0)
    expiry_date: date


class ConsumptionRecord(_Model):
    """Units dispensed at a facility on one day.

    Args:
        facility_id: Facility that dispensed the stock.
        medicine_id: Medicine dispensed.
        day: Calendar day of consumption.
        quantity: Units dispensed. Zero means the facility was open but idle.
    """

    facility_id: str
    medicine_id: str
    day: date
    quantity: int = Field(ge=0)


class InboundOrder(_Model):
    """Stock that has been ordered or approved but is not yet on the shelf.

    Args:
        id: Stable order identifier.
        facility_id: Destination facility.
        medicine_id: Medicine on the way.
        quantity: Units in transit.
        eta: Date the stock is expected to become usable.
        source: Purchase or approved transfer.
        expiry_date: Expiry of a transferred batch, when known.
    """

    id: str
    facility_id: str
    medicine_id: str
    quantity: int = Field(gt=0)
    eta: date
    source: InboundSource
    expiry_date: date | None = None


class ItemForecast(_Model):
    """Demand and stockout projection for one facility and medicine.

    Args:
        facility_id: Facility the forecast belongs to.
        medicine_id: Medicine the forecast belongs to.
        usable_stock: Units whose expiry date is still today or later.
        expired_stock: Units already past expiry. Excluded from usable stock.
        average_daily_demand: Mean of the forward daily forecast.
        history_mean: Mean of recent daily consumption.
        demand_std: Sample standard deviation of recent daily consumption.
        trend_per_day: Damped least-squares slope in units per day.
        spike_detected: Whether the latest days are a demand spike.
        days_to_stockout: How long usable stock lasts. None if demand is ~0.
        stockout_date: First date the facility is out of usable stock.
        risk: Band derived from days of cover.
        confidence: Forecast confidence in the closed interval [0, 1].
        daily_forecast: Forward daily demand. Hidden from API responses.
    """

    facility_id: str
    medicine_id: str
    usable_stock: int = Field(ge=0)
    expired_stock: int = Field(ge=0)
    average_daily_demand: float = Field(ge=0)
    history_mean: float = Field(ge=0)
    demand_std: float = Field(ge=0)
    trend_per_day: float
    spike_detected: bool
    days_to_stockout: float | None = Field(default=None, ge=0)
    stockout_date: date | None = None
    risk: RiskLevel
    confidence: float = Field(ge=0, le=1)
    daily_forecast: list[float] = Field(default_factory=list, exclude=True)


class ExpiryAssessment(_Model):
    """Whether a batch will be used before it expires.

    Args:
        batch_id: Batch being assessed.
        batch_number: Lot number for display.
        facility_id: Facility holding the batch.
        medicine_id: Medicine in the batch.
        quantity: Units on hand.
        expiry_date: Last usable day.
        days_to_expiry: Days from today until expiry. Negative if already expired.
        projected_consumption: Units of this batch expected to be used in time.
        at_risk_quantity: Units projected to expire unused.
        action: Recommended handling.
        reason: Short explanation of the action.
    """

    batch_id: str
    batch_number: str
    facility_id: str
    medicine_id: str
    quantity: int = Field(ge=0)
    expiry_date: date
    days_to_expiry: int
    projected_consumption: int = Field(ge=0)
    at_risk_quantity: int = Field(ge=0)
    action: ExpiryAction
    reason: str


class AuditEntry(_Model):
    """One approval or rejection recorded against a proposal.

    Args:
        action: Resulting status.
        reviewer: Name attested by the caller.
        reason: Why the reviewer decided.
        at: When the decision was recorded.
    """

    action: TransferStatus
    reviewer: str
    reason: str
    at: datetime


class TransferProposal(_Model):
    """A suggested movement of one batch between two facilities.

    Args:
        id: Deterministic proposal id.
        medicine_id: Medicine to move.
        donor_facility_id: Facility giving stock.
        receiver_facility_id: Facility receiving stock.
        batch_id: Donor batch the units come from.
        batch_number: Lot number.
        quantity: Units to move.
        distance_km: Great-circle distance.
        transit_hours: Door-to-door time.
        arrival_date: Calendar date the stock arrives.
        expiry_date: Expiry of the moved batch.
        score: 0-100 match score. Higher is a better use of the trip.
        status: Approval state.
        rationale: Why this pair was proposed.
        pair_key: Identity used to stop a rejected move being re-proposed.
        created_at: When the proposal was created.
        audits: Decisions recorded against it.
        is_emergency: True when receiver already had zero usable stock.
    """

    id: str
    medicine_id: str
    donor_facility_id: str
    receiver_facility_id: str
    batch_id: str
    batch_number: str
    quantity: int = Field(gt=0)
    distance_km: float = Field(ge=0)
    transit_hours: float = Field(ge=0)
    arrival_date: date
    expiry_date: date
    score: float = Field(ge=0, le=100)
    status: TransferStatus
    rationale: str
    pair_key: str
    created_at: datetime
    audits: list[AuditEntry] = Field(default_factory=list)
    is_emergency: bool = False


class ProcurementRecommendation(_Model):
    """A purchase suggestion that does not double-count inbound stock.

    Args:
        facility_id: Facility that should order.
        medicine_id: Medicine to order.
        average_daily_demand: Forward daily demand used in the formulas.
        demand_std: Recent demand standard deviation.
        lead_time_days: Supplier lead time.
        safety_stock: z * sigma * sqrt(lead time).
        reorder_point: Lead-time demand plus safety stock.
        order_up_to: Target stock position.
        usable_stock: On-hand usable units.
        inbound_transfers: Units in pending transfer proposals.
        inbound_orders: Units already in transit.
        outbound_transfers: Units this facility is proposing to give away.
        net_position: On-hand plus inbound minus outbound.
        order_quantity: Units to order.
        order_by: Latest date to place the order.
        urgency: How soon the order must go out.
        reason: Plain-language justification.
    """

    facility_id: str
    medicine_id: str
    average_daily_demand: float = Field(ge=0)
    demand_std: float = Field(ge=0)
    lead_time_days: int = Field(ge=1)
    safety_stock: float = Field(ge=0)
    reorder_point: float = Field(ge=0)
    order_up_to: float = Field(ge=0)
    usable_stock: int = Field(ge=0)
    inbound_transfers: int = Field(ge=0)
    inbound_orders: int = Field(ge=0)
    outbound_transfers: int = Field(ge=0)
    net_position: float
    order_quantity: int = Field(gt=0)
    order_by: date
    urgency: Urgency
    reason: str


class SpikeResult(_Model):
    """Outcome of a non-mutating what-if demand surge simulation."""

    facility_id: str
    medicine_id: str
    units_injected: int = Field(ge=1)
    days: int = Field(ge=1)
    simulated_only: bool = True
    risk: RiskLevel
    days_to_stockout: float | None = None
    stockout_date: date | None = None
    forecast: ItemForecast
    proposals: list[TransferProposal]
    kpi_deltas: KpiDelta
