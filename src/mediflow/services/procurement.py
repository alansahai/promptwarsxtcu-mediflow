"""Intelligent procurement planning with transfer-aware net stock positioning."""

import math
from collections import defaultdict
from dataclasses import dataclass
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
from mediflow.services.common import active_inbound_by_pair

_URGENCY_RANK = {Urgency.IMMEDIATE: 0, Urgency.SOON: 1, Urgency.PLANNED: 2}


@dataclass(frozen=True, slots=True)
class _ProcCtx:
    """Pre-indexed transfer and order positions for procurement evaluation."""

    in_tx: dict[tuple[str, str], int]
    in_orders: dict[tuple[str, str], int]
    out_tx: dict[tuple[str, str], int]
    as_of: date
    params: ProcurementParams


def plan_procurement(
    facilities: list[Facility],
    medicines: list[Medicine],
    forecasts: dict[tuple[str, str], ItemForecast],
    proposals: list[TransferProposal],
    inbound: list[InboundOrder],
    as_of: date,
    params: ProcurementParams,
) -> list[ProcurementRecommendation]:
    """Recommend purchase orders without double-counting transfers or in-transit orders."""
    in_tx, out_tx = _aggregate_pending_transfers(proposals)
    ctx = _ProcCtx(in_tx, active_inbound_by_pair(inbound, as_of), out_tx, as_of, params)
    recs = _collect_recommendations(facilities, medicines, forecasts, ctx)
    return sorted(recs, key=_proc_sort_key)


def _proc_sort_key(item: ProcurementRecommendation) -> tuple[int, date, str, str]:
    """Sort recommendations by urgency, order-by date, facility, and medicine."""
    return (_URGENCY_RANK[item.urgency], item.order_by, item.facility_id, item.medicine_id)


def _aggregate_pending_transfers(
    proposals: list[TransferProposal],
) -> tuple[dict[tuple[str, str], int], dict[tuple[str, str], int]]:
    """Sum pending inbound and outbound transfer units per (facility, medicine)."""
    in_tx: dict[tuple[str, str], int] = defaultdict(int)
    out_tx: dict[tuple[str, str], int] = defaultdict(int)
    for prop in proposals:
        if prop.status == TransferStatus.PENDING_APPROVAL:
            in_tx[(prop.receiver_facility_id, prop.medicine_id)] += prop.quantity
            out_tx[(prop.donor_facility_id, prop.medicine_id)] += prop.quantity
    return in_tx, out_tx


def _collect_recommendations(
    facilities: list[Facility],
    medicines: list[Medicine],
    forecasts: dict[tuple[str, str], ItemForecast],
    ctx: _ProcCtx,
) -> list[ProcurementRecommendation]:
    """Evaluate every active pair and collect recommendations."""
    recs: list[ProcurementRecommendation] = []
    for facility in facilities:
        for medicine in medicines:
            fc = forecasts.get((facility.id, medicine.id))
            if fc is None or fc.average_daily_demand <= ctx.params.demand_epsilon:
                continue
            rec = _evaluate_pair(facility.id, medicine, fc, ctx)
            if rec is not None:
                recs.append(rec)
    return recs


def _evaluate_pair(
    facility_id: str, medicine: Medicine, forecast: ItemForecast, ctx: _ProcCtx
) -> ProcurementRecommendation | None:
    """Compute reorder point, net position, and order quantity for one pair."""
    key = (facility_id, medicine.id)
    in_tx = ctx.in_tx.get(key, 0)
    in_orders = ctx.in_orders.get(key, 0)
    out_tx = ctx.out_tx.get(key, 0)
    demand, lead = forecast.average_daily_demand, medicine.lead_time_days
    safety = ctx.params.safety_z * forecast.demand_std * math.sqrt(lead)
    rop = demand * lead + safety
    net_pos = float(forecast.usable_stock + in_tx + in_orders - out_tx)
    if net_pos > rop:
        return None
    order_up_to = max(rop, demand * ctx.params.order_cover_days + safety)
    urgency, order_by = _classify_urgency(net_pos, demand, lead, ctx.as_of, ctx.params)
    reason = _build_reason(
        net_pos, forecast.usable_stock, in_tx, in_orders, out_tx, rop, lead, safety
    )
    return _assemble_rec(
        facility_id,
        medicine,
        forecast,
        (in_tx, in_orders, out_tx),
        (safety, rop, order_up_to, net_pos),
        order_by,
        urgency,
        reason,
    )


def _assemble_rec(
    facility_id: str,
    medicine: Medicine,
    forecast: ItemForecast,
    flows: tuple[int, int, int],
    levels: tuple[float, float, float, float],
    order_by: date,
    urgency: Urgency,
    reason: str,
) -> ProcurementRecommendation:
    """Build a validated ProcurementRecommendation object."""
    payload = _rec_flow_fields(facility_id, medicine, forecast, flows)
    payload.update(_rec_level_fields(levels, order_by, urgency, reason))
    return ProcurementRecommendation.model_validate(payload)


def _rec_flow_fields(
    facility_id: str,
    medicine: Medicine,
    forecast: ItemForecast,
    flows: tuple[int, int, int],
) -> dict[str, object]:
    """Build stock and transfer-flow fields for a procurement recommendation."""
    in_tx, in_orders, out_tx = flows
    return {
        "facility_id": facility_id,
        "medicine_id": medicine.id,
        "average_daily_demand": round(forecast.average_daily_demand, 3),
        "demand_std": round(forecast.demand_std, 3),
        "lead_time_days": medicine.lead_time_days,
        "usable_stock": forecast.usable_stock,
        "inbound_transfers": in_tx,
        "inbound_orders": in_orders,
        "outbound_transfers": out_tx,
    }


def _rec_level_fields(
    levels: tuple[float, float, float, float],
    order_by: date,
    urgency: Urgency,
    reason: str,
) -> dict[str, object]:
    """Build reorder-level and order-sizing fields for a procurement recommendation."""
    safety, rop, order_up_to, net_pos = levels
    return {
        "safety_stock": round(safety, 2),
        "reorder_point": round(rop, 2),
        "order_up_to": round(order_up_to, 2),
        "net_position": round(net_pos, 2),
        "order_quantity": max(1, math.ceil(order_up_to - net_pos)),
        "order_by": order_by,
        "urgency": urgency,
        "reason": reason,
    }


def _classify_urgency(
    net_position: float,
    demand: float,
    lead: int,
    as_of: date,
    params: ProcurementParams,
) -> tuple[Urgency, date]:
    """Determine order urgency and latest order-by date from net stock slack."""
    slack = max(0.0, net_position / demand) - lead
    if slack <= 0.0:
        return Urgency.IMMEDIATE, as_of
    order_by = as_of + timedelta(days=math.floor(slack))
    urgency = Urgency.SOON if slack <= params.soon_margin_days else Urgency.PLANNED
    return urgency, order_by


def _build_reason(
    net_position: float,
    usable: int,
    in_tx: int,
    in_orders: int,
    out_tx: int,
    reorder_point: float,
    lead: int,
    safety_stock: float,
) -> str:
    """Format a plain-language procurement justification."""
    return (
        f"Net stock position {net_position:.1f} units (on-hand {usable} + pending transfers "
        f"{in_tx} + in-transit orders {in_orders} - outbound {out_tx}) is at or below reorder "
        f"point {reorder_point:.1f} ({lead}d lead time + {safety_stock:.1f} safety stock)."
    )
