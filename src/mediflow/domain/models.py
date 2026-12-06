"""Pydantic domain models shared by services and the API."""

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    """Frozen model that rejects unexpected fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class FacilityType(str, Enum):
    """Kind of supply point in the regional network."""

    HOSPITAL = "HOSPITAL"
    PHC = "PHC"
    PHARMACY = "PHARMACY"


class RiskLevel(str, Enum):
    """How soon usable stock is projected to run out."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ExpiryAction(str, Enum):
    """What to do with a batch that may not be used before it expires."""

    USE_FIRST = "FEFO"
    TRANSFER = "TRANSFER"
    DISCOUNT_OR_RETURN = "DISCOUNT_OR_RETURN"
    MONITOR = "MONITOR"


class TransferStatus(str, Enum):
    """Approval state of a redistribution proposal."""

    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RecommendedAction(str, Enum):
    """Action that most reduces shortage or wastage risk."""

    TRANSFER = "TRANSFER"
    PROCURE = "PROCURE"
    BOTH = "BOTH"
    MONITOR = "MONITOR"


class Urgency(str, Enum):
    """How quickly a purchase order needs to be placed."""

    IMMEDIATE = "IMMEDIATE"
    SOON = "SOON"
    PLANNED = "PLANNED"


class InboundSource(str, Enum):
    """Why stock is on its way to a facility."""

    PURCHASE = "PURCHASE"
    TRANSFER = "TRANSFER"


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


class ProjectionPoint(_Model):
    """One point on the stock-projection chart.

    Args:
        day: 0 is today, before today's demand is consumed.
        on: Calendar date of the point.
        stock: Projected usable units, floored at zero.
    """

    day: int = Field(ge=0)
    on: date
    stock: float = Field(ge=0)


class Insight(_Model):
    """Why an item is at risk and which action reduces that risk most.

    Args:
        facility_id: Facility being explained.
        medicine_id: Medicine being explained.
        risk: Current risk band.
        recommended_action: Transfer, procure, both, or monitor.
        explanation: Plain-language rationale.
        explanation_source: deterministic or gemini.
        drivers: Short bullets behind the narrative.
        affected_facility_ids: Other facilities at high risk for this medicine.
        usable_stock: On-hand usable units.
        average_daily_demand: Forward daily demand.
        trend_per_day: Demand slope.
        days_to_stockout: Days of cover, if demand is positive.
        stockout_date: Projected stockout date.
        confidence: Forecast confidence.
        lead_time_days: Supplier lead time.
        transfer_quantity: Units in the best inbound proposal.
        transfer_from_facility_id: Donor for that proposal.
        transfer_arrival: Arrival date of that proposal.
        procurement_quantity: Recommended order, or zero.
        order_by: Purchase deadline, if an order is recommended.
        projection: Daily stock path for the chart.
        expiry_marker: Earliest expiry among usable batches.
        block_reason: Why no transfer could be proposed, if that is the case.
    """

    facility_id: str
    medicine_id: str
    risk: RiskLevel
    recommended_action: RecommendedAction
    explanation: str
    explanation_source: str = Field(pattern="^(deterministic|gemini)$")
    drivers: list[str]
    affected_facility_ids: list[str]
    usable_stock: int = Field(ge=0)
    average_daily_demand: float = Field(ge=0)
    trend_per_day: float
    days_to_stockout: float | None = None
    stockout_date: date | None = None
    confidence: float = Field(ge=0, le=1)
    lead_time_days: int = Field(ge=1)
    transfer_quantity: int = Field(ge=0)
    transfer_from_facility_id: str | None = None
    transfer_arrival: date | None = None
    procurement_quantity: int = Field(ge=0)
    order_by: date | None = None
    projection: list[ProjectionPoint]
    expiry_marker: date | None = None
    block_reason: str | None = None


class DashboardSummary(_Model):
    """Region-wide indicators for the coordinator's home view.

    Args:
        as_of: Simulation date the numbers were computed for.
        items_at_risk: Facility-medicine pairs at CRITICAL or HIGH risk.
        critical_items: Pairs at CRITICAL risk.
        high_items: Pairs at HIGH risk.
        stockouts_prevented: At-risk pairs covered in time, plus approved moves.
        wastage_avoided_units: Near-expiry units named in a transfer.
        wastage_avoided_value: Those units times medicine unit value.
        open_proposals: Proposals still waiting for approval.
        facilities: Facilities in the network.
        medicines: Medicines in the catalogue.
        data_version: Repository version used for this snapshot.
    """

    as_of: date
    items_at_risk: int = Field(ge=0)
    critical_items: int = Field(ge=0)
    high_items: int = Field(ge=0)
    stockouts_prevented: int = Field(ge=0)
    wastage_avoided_units: int = Field(ge=0)
    wastage_avoided_value: float = Field(ge=0)
    open_proposals: int = Field(ge=0)
    facilities: int = Field(ge=0)
    medicines: int = Field(ge=0)
    data_version: int = Field(ge=1)


class SpikeResult(_Model):
    """What changed after a simulated demand surge.

    Args:
        facility_id: Facility that absorbed the surge.
        medicine_id: Medicine affected.
        units_injected: Extra units added to recent history.
        days: How many recent days were lifted.
        risk: Risk band after the forecast was recomputed.
        days_to_stockout: Days of cover after the surge.
        stockout_date: New stockout date, if any.
    """

    facility_id: str
    medicine_id: str
    units_injected: int = Field(ge=1)
    days: int = Field(ge=1)
    risk: RiskLevel
    days_to_stockout: float | None = None
    stockout_date: date | None = None


class HealthStatus(_Model):
    """Liveness payload.

    Args:
        status: Always 'ok' when the process can answer.
        service: Service name.
        as_of: Simulation date.
        data_version: Current repository version.
    """

    status: str
    service: str
    as_of: date
    data_version: int = Field(ge=1)
