"""Intelligent procurement planning with transfer-aware net stock positioning."""

import math
from collections import defaultdict
from datetime import date, timedelta

from mediflow.config import ProcurementParams
from mediflow.domain.models import (
    Facility,
    InboundOrder,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    TransferProposal,
    TransferStatus,
    Urgency,
)

_URGENCY_RANK = {
    Urgency.IMMEDIATE: 0,
    Urgency.SOON: 1,
    Urgency.PLANNED: 2,
}


def plan_procurement(
    facilities: list[Facility],
    medicines: list[Medicine],
    forecasts: dict[tuple[str, str], ItemForecast],
    proposals: list[TransferProposal],
    inbound: list[InboundOrder],
    as_of: date,
    params: ProcurementParams,
) -> list[ProcurementRecommendation]:
    """Recommend purchase orders without double-counting transfers or in-transit orders.

    Args:
        facilities: All network facilities.
        medicines: Medicine catalogue with supplier lead times.
        forecasts: Precomputed forecasts for all pairs.
        proposals: Current pending transfer proposals.
        inbound: Active purchase orders and approved transfers in transit.
        as_of: Current simulation date.
        params: Safety-stock and order-up-to parameters.

    Returns:
        Procurement recommendations sorted by urgency and order-by date.
    """
    inbound_transfers: dict[tuple[str, str], int] = defaultdict(int)
    outbound_transfers: dict[tuple[str, str], int] = defaultdict(int)
    for prop in proposals:
        if prop.status == TransferStatus.PENDING_APPROVAL:
            inbound_transfers[(prop.receiver_facility_id, prop.medicine_id)] += prop.quantity
            outbound_transfers[(prop.donor_facility_id, prop.medicine_id)] += prop.quantity

    inbound_orders: dict[tuple[str, str], int] = defaultdict(int)
    for order in inbound:
        if order.eta >= as_of:
            inbound_orders[(order.facility_id, order.medicine_id)] += order.quantity

    med_map = {med.id: med for med in medicines}
    recommendations: list[ProcurementRecommendation] = []
    for facility in facilities:
        for medicine in medicines:
            key = (facility.id, medicine.id)
            fc = forecasts.get(key)
            if fc is None or fc.average_daily_demand <= params.demand_epsilon:
                continue
            rec = _evaluate_pair(
                facility_id=facility.id,
                medicine=med_map[medicine.id],
                forecast=fc,
                in_transfers=inbound_transfers.get(key, 0),
                in_orders=inbound_orders.get(key, 0),
                out_transfers=outbound_transfers.get(key, 0),
                as_of=as_of,
                params=params,
            )
            if rec is not None:
                recommendations.append(rec)

    return sorted(
        recommendations,
        key=lambda item: (
            _URGENCY_RANK[item.urgency],
            item.order_by,
            item.facility_id,
            item.medicine_id,
        ),
    )


def _evaluate_pair(
    facility_id: str,
    medicine: Medicine,
    forecast: ItemForecast,
    in_transfers: int,
    in_orders: int,
    out_transfers: int,
    as_of: date,
    params: ProcurementParams,
) -> ProcurementRecommendation | None:
    """Compute reorder point, net position, and order quantity for one pair."""
    demand = forecast.average_daily_demand
    lead = medicine.lead_time_days
    safety_stock = params.safety_z * forecast.demand_std * math.sqrt(lead)
    reorder_point = demand * lead + safety_stock
    order_up_to = max(reorder_point, demand * params.order_cover_days + safety_stock)
    net_position = float(forecast.usable_stock + in_transfers + in_orders - out_transfers)

    if net_position > reorder_point:
        return None

    order_qty = max(1, math.ceil(order_up_to - net_position))
    effective_cover = max(0.0, net_position / demand)
    slack_days = effective_cover - lead
    if slack_days <= 0.0:
        urgency = Urgency.IMMEDIATE
        order_by = as_of
    elif slack_days <= params.soon_margin_days:
        urgency = Urgency.SOON
        order_by = as_of + timedelta(days=math.floor(slack_days))
    else:
        urgency = Urgency.PLANNED
        order_by = as_of + timedelta(days=math.floor(slack_days))

    reason = (
        f"Net stock position {net_position:.1f} units (on-hand {forecast.usable_stock} + "
        f"pending transfers {in_transfers} + in-transit orders {in_orders} - "
        f"outbound {out_transfers}) is at or below reorder point {reorder_point:.1f} "
        f"({lead}d lead time + {safety_stock:.1f} safety stock)."
    )
    return ProcurementRecommendation(
        facility_id=facility_id,
        medicine_id=medicine.id,
        average_daily_demand=round(demand, 3),
        demand_std=round(forecast.demand_std, 3),
        lead_time_days=lead,
        safety_stock=round(safety_stock, 2),
        reorder_point=round(reorder_point, 2),
        order_up_to=round(order_up_to, 2),
        usable_stock=forecast.usable_stock,
        inbound_transfers=in_transfers,
        inbound_orders=in_orders,
        outbound_transfers=out_transfers,
        net_position=round(net_position, 2),
        order_quantity=order_qty,
        order_by=order_by,
        urgency=urgency,
        reason=reason,
    )
