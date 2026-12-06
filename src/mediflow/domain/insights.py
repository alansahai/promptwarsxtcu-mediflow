"""Decision insight, projection, summary, and health models."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from mediflow.domain.enums import RecommendedAction, RiskLevel


class _Model(BaseModel):
    """Frozen model that rejects unexpected fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ProjectionPoint(_Model):
    """One point on the stock-projection chart."""

    day: int = Field(ge=0)
    on: date
    stock: float = Field(ge=0)


class Insight(_Model):
    """Why an item is at risk and which action reduces that risk most."""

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


_ADDRESSABLE_DESC = (
    "At-risk items with a pending or approved action that covers demand through "
    "the replenishment lead time. Not yet executed."
)


class DashboardSummary(_Model):
    """Region-wide indicators for the coordinator's home view."""

    as_of: date
    items_at_risk: int = Field(ge=0)
    critical_items: int = Field(ge=0)
    high_items: int = Field(ge=0)
    stockouts_addressable: int = Field(ge=0, description=_ADDRESSABLE_DESC)
    stockouts_prevented: int = Field(ge=0, description=_ADDRESSABLE_DESC)
    wastage_avoided_units: int = Field(ge=0)
    wastage_avoided_value: float = Field(ge=0)
    open_proposals: int = Field(ge=0)
    facilities: int = Field(ge=0)
    medicines: int = Field(ge=0)
    data_version: int = Field(ge=1)


class SpikeResult(_Model):
    """What changed after a simulated demand surge."""

    facility_id: str
    medicine_id: str
    units_injected: int = Field(ge=1)
    days: int = Field(ge=1)
    risk: RiskLevel
    days_to_stockout: float | None = None
    stockout_date: date | None = None


class HealthStatus(_Model):
    """Liveness payload."""

    status: str
    service: str
    as_of: date
    data_version: int = Field(ge=1)
