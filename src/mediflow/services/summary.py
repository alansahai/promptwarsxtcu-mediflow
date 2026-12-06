"""Dashboard KPI aggregation helper shared by SupplyEngine."""

from datetime import date

from mediflow.domain.models import (
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    ItemForecast,
    Medicine,
    RiskLevel,
    TransferProposal,
    TransferStatus,
)


def build_dashboard_summary(
    version: int,
    as_of: date,
    facilities: list[Facility],
    medicines: list[Medicine],
    expiry: list[ExpiryAssessment],
    forecasts: dict[tuple[str, str], ItemForecast],
    proposals: list[TransferProposal],
    approved_wastage: dict[str, int],
) -> DashboardSummary:
    """Aggregate network KPIs without double-counting batches or approved moves."""
    med_values = {med.id: med.unit_value for med in medicines}
    batch_at_risk = {item.batch_id: item.at_risk_quantity for item in expiry}
    crit = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.CRITICAL)
    high = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.HIGH)
    covered, open_cnt, units, value = _accumulate_proposal_kpis(
        proposals, forecasts, med_values, batch_at_risk, approved_wastage, as_of
    )
    return _assemble_summary(
        version,
        as_of,
        len(facilities),
        len(medicines),
        crit,
        high,
        len(covered),
        open_cnt,
        units,
        value,
    )


def _assemble_summary(
    version: int,
    as_of: date,
    fac_count: int,
    med_count: int,
    crit: int,
    high: int,
    prevented: int,
    open_cnt: int,
    units: int,
    value: float,
) -> DashboardSummary:
    """Construct a validated DashboardSummary model."""
    return DashboardSummary(
        as_of=as_of,
        items_at_risk=crit + high,
        critical_items=crit,
        high_items=high,
        stockouts_prevented=prevented,
        wastage_avoided_units=units,
        wastage_avoided_value=round(value, 2),
        open_proposals=open_cnt,
        facilities=fac_count,
        medicines=med_count,
        data_version=version,
    )


def _accumulate_proposal_kpis(
    proposals: list[TransferProposal],
    forecasts: dict[tuple[str, str], ItemForecast],
    med_values: dict[str, float],
    batch_at_risk: dict[str, int],
    approved_wastage: dict[str, int],
    as_of: date,
) -> tuple[set[tuple[str, str]], int, int, float]:
    """Sum covered at-risk pairs, open proposal count, and avoided wastage."""
    covered: set[tuple[str, str]] = set()
    open_count = 0
    waste_units = 0
    waste_value = 0.0
    for prop in proposals:
        avoided, is_open = _proposal_wastage_contribution(prop, batch_at_risk, approved_wastage)
        if avoided is None:
            continue
        open_count += int(is_open)
        waste_units += avoided
        waste_value += avoided * med_values.get(prop.medicine_id, 0.0)
        if _covers_at_risk_pair(
            prop, forecasts.get((prop.receiver_facility_id, prop.medicine_id)), as_of
        ):
            covered.add((prop.receiver_facility_id, prop.medicine_id))
    return covered, open_count, waste_units, waste_value


def _proposal_wastage_contribution(
    prop: TransferProposal,
    batch_at_risk: dict[str, int],
    approved_wastage: dict[str, int],
) -> tuple[int | None, bool]:
    """Return avoided wastage units and whether proposal is open, or None if rejected."""
    if prop.status == TransferStatus.PENDING_APPROVAL:
        available = batch_at_risk.get(prop.batch_id, 0)
        avoided = min(prop.quantity, available)
        batch_at_risk[prop.batch_id] = max(0, available - avoided)
        return avoided, True
    if prop.status == TransferStatus.APPROVED:
        return approved_wastage.get(prop.id, 0), False
    return None, False


def _covers_at_risk_pair(prop: TransferProposal, fc: ItemForecast | None, as_of: date) -> bool:
    """Check whether `prop` arrives in time to prevent a CRITICAL/HIGH stockout."""
    if fc is None or fc.risk not in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
        return False
    if prop.is_emergency and prop.arrival_date == as_of:
        return True
    return fc.stockout_date is not None and prop.arrival_date < fc.stockout_date
