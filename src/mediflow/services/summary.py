"""Dashboard KPI aggregation helper shared by SupplyEngine."""

from collections import defaultdict
from datetime import date

from mediflow.domain.models import (
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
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
    procurement: list[ProcurementRecommendation],
    approved_wastage: dict[str, int],
) -> DashboardSummary:
    """Aggregate network KPIs without double-counting batches or overstated cover."""
    med_values = {med.id: med.unit_value for med in medicines}
    batch_at_risk = {item.batch_id: item.at_risk_quantity for item in expiry}
    crit = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.CRITICAL)
    high = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.HIGH)
    inbound_by_pair, open_cnt, units, value = _accumulate_proposal_kpis(
        proposals, forecasts, med_values, batch_at_risk, approved_wastage, as_of
    )
    addressable = _count_addressable_stockouts(
        forecasts, inbound_by_pair, {med.id: med.lead_time_days for med in medicines}, procurement
    )
    return _assemble_summary(
        (version, as_of, len(facilities), len(medicines)),
        (crit, high, addressable, open_cnt, units, value),
    )


def _assemble_summary(
    meta: tuple[int, date, int, int],
    metrics: tuple[int, int, int, int, int, float],
) -> DashboardSummary:
    """Construct a validated DashboardSummary model."""
    version, as_of, fac_count, med_count = meta
    crit, high, addressable, open_cnt, units, value = metrics
    return DashboardSummary(
        as_of=as_of,
        items_at_risk=crit + high,
        critical_items=crit,
        high_items=high,
        stockouts_addressable=addressable,
        stockouts_prevented=addressable,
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
) -> tuple[dict[tuple[str, str], int], int, int, float]:
    """Sum in-time proposed inbound units per pair, open proposal count, and avoided wastage."""
    inbound_by_pair: dict[tuple[str, str], int] = defaultdict(int)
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
        key = (prop.receiver_facility_id, prop.medicine_id)
        if _arrives_before_stockout(prop, forecasts.get(key), as_of):
            inbound_by_pair[key] += prop.quantity
    return inbound_by_pair, open_count, waste_units, waste_value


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


def _arrives_before_stockout(prop: TransferProposal, fc: ItemForecast | None, as_of: date) -> bool:
    """Check whether `prop` arrives before `fc`'s stockout (or same-day for zero stock)."""
    if fc is None or fc.risk not in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
        return False
    if prop.is_emergency and prop.arrival_date == as_of:
        return True
    return fc.stockout_date is not None and prop.arrival_date < fc.stockout_date


def _count_addressable_stockouts(
    forecasts: dict[tuple[str, str], ItemForecast],
    inbound_by_pair: dict[tuple[str, str], int],
    med_leads: dict[str, int],
    procurement: list[ProcurementRecommendation],
) -> int:
    """Count CRITICAL/HIGH pairs covered through lead time by transfers or procurement."""
    procured = {(rec.facility_id, rec.medicine_id) for rec in procurement}
    addressable = 0
    for (fac_id, med_id), fc in forecasts.items():
        if fc.risk not in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
            continue
        if (fac_id, med_id) in procured:
            addressable += 1
            continue
        inbound_qty = inbound_by_pair.get((fac_id, med_id), 0)
        if inbound_qty > 0 and fc.average_daily_demand > 0:
            days_cover = (fc.usable_stock + inbound_qty) / fc.average_daily_demand
            if days_cover >= med_leads.get(med_id, 0):
                addressable += 1
    return addressable
