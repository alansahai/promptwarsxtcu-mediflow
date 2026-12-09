"""Deterministic AI decision explainer with optional silent-fallback Gemini rewrite."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType

from mediflow.config import AppSettings, TransferLimits
from mediflow.domain.models import (
    Facility,
    Insight,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    ProjectionPoint,
    RecommendedAction,
    RiskLevel,
    StockBatch,
    TransferProposal,
    TransferStatus,
)
from mediflow.services.gemini_adapter import rewrite_with_gemini
from mediflow.services.utils import haversine_km


@dataclass(frozen=True, slots=True)
class InsightRequest:
    """Bundled inputs for deterministic decision explanation and optional rewrite."""

    facility: Facility
    medicine: Medicine
    forecast: ItemForecast
    all_forecasts: dict[tuple[str, str], ItemForecast]
    facilities: list[Facility]
    batches: list[StockBatch]
    proposals: list[TransferProposal]
    procurement: ProcurementRecommendation | None
    as_of: date
    limits: TransferLimits
    settings: AppSettings


@dataclass(frozen=True, slots=True)
class _ActionContext:
    """Summarized transfer, procurement, and constraint details for one pair."""

    action: RecommendedAction
    best_tx: TransferProposal | None
    tx_qty: int
    proc_qty: int
    affected: list[str]
    block_reason: str | None


def build_insight(req: InsightRequest) -> Insight:
    """Build a decision insight and optionally rewrite its narrative via Gemini."""
    return _maybe_rewrite(build_deterministic_insight(req), req)


def _maybe_rewrite(deterministic: Insight, req: InsightRequest) -> Insight:
    """Polish `deterministic` via Gemini when a key is present, falling back silently."""
    if not req.settings.gemini_api_key:
        return deterministic
    rewritten = rewrite_with_gemini(deterministic, req.facility, req.medicine, req.settings)
    if rewritten is None:
        return deterministic
    return deterministic.model_copy(
        update={"explanation": rewritten, "explanation_source": "gemini"}
    )


def build_deterministic_insight(req: InsightRequest) -> Insight:
    """Generate a transparent rule-based decision insight without network calls."""
    inbound = _inbound_proposals_for_pair(req.proposals, req.facility.id, req.medicine.id)
    best_tx = inbound[0] if inbound else None
    tx_qty = sum(p.quantity for p in inbound)
    proc_qty = req.procurement.order_quantity if req.procurement else 0
    action = _choose_action(req.forecast.risk, tx_qty, proc_qty)
    affected = _affected_facilities(req.all_forecasts, req.medicine.id)
    block = _diagnose_transfer_block(req, best_tx)
    act_ctx = _ActionContext(action, best_tx, tx_qty, proc_qty, affected, block)
    drivers = _build_drivers(req, act_ctx)
    narrative = _compose_narrative(req, act_ctx)
    return _assemble_insight(req, act_ctx, narrative, drivers)


def _inbound_proposals_for_pair(
    proposals: list[TransferProposal], facility_id: str, medicine_id: str
) -> list[TransferProposal]:
    """Return pending inbound proposals for one pair, highest score first."""
    matches = [
        p
        for p in proposals
        if p.receiver_facility_id == facility_id
        and p.medicine_id == medicine_id
        and p.status == TransferStatus.PENDING_APPROVAL
    ]
    return sorted(matches, key=lambda item: (-item.score, item.id))


def _affected_facilities(
    all_forecasts: dict[tuple[str, str], ItemForecast], medicine_id: str
) -> list[str]:
    """List sorted facility IDs currently at CRITICAL or HIGH risk for `medicine_id`."""
    return sorted(
        fac_id
        for (fac_id, med_id), fc in all_forecasts.items()
        if med_id == medicine_id and fc.risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}
    )


def _assemble_insight(
    req: InsightRequest, act: _ActionContext, explanation: str, drivers: list[str]
) -> Insight:
    """Assemble the frozen Insight response object."""
    payload = _base_insight_fields(req, act, explanation, drivers)
    payload.update(_action_insight_fields(req, act))
    return Insight.model_validate(payload)


def _base_insight_fields(
    req: InsightRequest, act: _ActionContext, explanation: str, drivers: list[str]
) -> dict[str, object]:
    """Build core demand and risk fields for an Insight."""
    fc = req.forecast
    return {
        "facility_id": req.facility.id,
        "medicine_id": req.medicine.id,
        "risk": fc.risk,
        "recommended_action": act.action,
        "explanation": explanation,
        "explanation_source": "deterministic",
        "drivers": drivers,
        "affected_facility_ids": act.affected,
        "usable_stock": fc.usable_stock,
        "average_daily_demand": fc.average_daily_demand,
        "trend_per_day": fc.trend_per_day,
        "days_to_stockout": fc.days_to_stockout,
        "stockout_date": fc.stockout_date,
        "confidence": fc.confidence,
        "lead_time_days": req.medicine.lead_time_days,
    }


def _action_insight_fields(req: InsightRequest, act: _ActionContext) -> dict[str, object]:
    """Build transfer, procurement, projection, and expiry fields for an Insight."""
    expiry = _earliest_usable_expiry(req.batches, req.facility.id, req.medicine.id, req.as_of)
    best_tx = act.best_tx
    return {
        "transfer_quantity": act.tx_qty,
        "transfer_from_facility_id": best_tx.donor_facility_id if best_tx else None,
        "transfer_arrival": best_tx.arrival_date if best_tx else None,
        "procurement_quantity": act.proc_qty,
        "order_by": req.procurement.order_by if req.procurement else None,
        "projection": _build_projection(req.forecast, req.as_of),
        "expiry_marker": expiry,
        "block_reason": act.block_reason,
    }


def _choose_action(risk: RiskLevel, transfer_qty: int, procurement_qty: int) -> RecommendedAction:
    """Determine which action reduces risk most."""
    if transfer_qty > 0 and procurement_qty > 0:
        return RecommendedAction.BOTH
    if transfer_qty > 0:
        return RecommendedAction.TRANSFER
    if procurement_qty > 0 or risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
        return RecommendedAction.PROCURE
    return RecommendedAction.MONITOR


def _diagnose_transfer_block(req: InsightRequest, best_tx: TransferProposal | None) -> str | None:
    """Explain why no transfer was proposed when an item is at risk."""
    if best_tx is not None or req.forecast.risk == RiskLevel.LOW:
        return None
    if req.forecast.average_daily_demand <= req.limits.demand_epsilon:
        return "Demand is effectively zero; no replenishment transfer is warranted."
    if req.medicine.cold_chain_required and not req.facility.cold_chain_capable:
        return (
            f"{req.medicine.name} requires 2-8C cold-chain storage, which "
            f"{req.facility.name} ({req.facility.id}) does not support."
        )
    any_surplus, capable_nearby, cold_blocked = _scan_peer_surplus(req)
    if not any_surplus:
        return "No facility holds surplus above its own safety stock and lead-time reserve."
    if cold_blocked and not capable_nearby:
        return (
            f"Nearby surplus of {req.medicine.name} is at facilities without required "
            "2-8C cold-chain capability."
        )
    if not capable_nearby:
        return (
            f"Surplus exists only beyond the {req.limits.max_distance_km:.0f} km "
            "maximum transfer distance."
        )
    return "Nearby surplus could not arrive before stockout or lacked sufficient shelf life."


def _scan_peer_surplus(req: InsightRequest) -> tuple[bool, bool, bool]:
    """Check whether peers hold surplus, nearby cold-chain-capable peers, or blocked peers."""
    any_surplus = False
    cold_blocked = False
    for peer in req.facilities:
        if peer.id == req.facility.id:
            continue
        peer_fc = req.all_forecasts.get((peer.id, req.medicine.id))
        if peer_fc is None or peer_fc.usable_stock <= (
            req.medicine.lead_time_days * peer_fc.average_daily_demand + 1
        ):
            continue
        any_surplus = True
        dist = haversine_km(peer, req.facility, req.limits.earth_radius_km)
        if dist <= req.limits.max_distance_km:
            if req.medicine.cold_chain_required and not peer.cold_chain_capable:
                cold_blocked = True
            else:
                return True, True, cold_blocked
    return any_surplus, False, cold_blocked


def _build_drivers(req: InsightRequest, act: _ActionContext) -> list[str]:
    """Assemble concise quantitative bullet drivers."""
    fc = req.forecast
    drivers = [
        f"Stock vs demand: {fc.usable_stock} usable units at {req.facility.id} vs "
        f"{fc.average_daily_demand:.2f} units/day (confidence {fc.confidence:.0%})."
    ]
    if fc.expired_stock > 0:
        drivers.append(f"Expired stock excluded: {fc.expired_stock} expired units removed.")
    _append_trend_driver(drivers, fc, req.settings.explain_trend_threshold)
    _append_action_drivers(drivers, req, act)
    return drivers


def _append_trend_driver(
    drivers: list[str], forecast: ItemForecast, trend_threshold: float
) -> None:
    """Append spike or slope bullet to `drivers` when noteworthy."""
    if forecast.spike_detected:
        drivers.append(
            "Demand spike detected in the latest 3-day window; near-term demand elevated."
        )
    elif abs(forecast.trend_per_day) >= trend_threshold:
        direction = "upward" if forecast.trend_per_day > 0 else "downward"
        drivers.append(
            f"Consumption shows a {direction} trend of {forecast.trend_per_day:+.3f} units/day."
        )


def _append_action_drivers(drivers: list[str], req: InsightRequest, act: _ActionContext) -> None:
    """Append transfer, constraint, and procurement bullets to `drivers`."""
    if act.best_tx is not None:
        prefix = "Emergency same-day relief" if act.best_tx.is_emergency else "Fastest relief"
        drivers.append(
            f"{prefix}: transfer {act.tx_qty} units (lot from {act.best_tx.donor_facility_id}, "
            f"arrives {act.best_tx.arrival_date.isoformat()}, score {act.best_tx.score:.1f}/100)."
        )
    elif act.block_reason is not None:
        drivers.append(f"Transfer constraint: {act.block_reason}")
    if req.procurement is not None:
        proc = req.procurement
        drivers.append(
            f"Procurement: order {proc.order_quantity} units of {req.medicine.name} by "
            f"{proc.order_by.isoformat()} ({req.medicine.lead_time_days}d supplier lead time)."
        )


def _compose_narrative(req: InsightRequest, act: _ActionContext) -> str:
    """Compose a clear plain-language explanation with all key metrics."""
    fc = req.forecast
    if fc.days_to_stockout is None:
        return (
            f"{req.facility.name} ({req.facility.id}) holds {fc.usable_stock} usable units of "
            f"{req.medicine.name} with negligible demand ({fc.average_daily_demand:.2f}/day). "
            f"Risk is {fc.risk.value}; continue routine monitoring."
        )
    parts = _narrative_context(req, act.affected)
    parts.append(_narrative_action(req.procurement, act))
    return " ".join(parts)


def _narrative_context(req: InsightRequest, affected: list[str]) -> list[str]:
    """Build opening status, spike, and affected-peer sentences."""
    fc = req.forecast
    out_date = fc.stockout_date.isoformat() if fc.stockout_date else "N/A"
    days_str = f"{fc.days_to_stockout:.1f}" if fc.days_to_stockout is not None else "N/A"
    parts = [
        f"{req.facility.name} ({req.facility.id}) is at {fc.risk.value} risk for "
        f"{req.medicine.name}: {fc.usable_stock} usable units cover {days_str} days "
        f"(stockout {out_date} at {fc.average_daily_demand:.2f} units/day, "
        f"lead time {req.medicine.lead_time_days}d)."
    ]
    if fc.spike_detected:
        parts.append("A recent consumption spike lifted the short-term demand forecast.")
    if len(affected) > 1:
        parts.append(
            f"Other facilities at HIGH/CRITICAL risk for this medicine: {', '.join(affected)}."
        )
    return parts


def _fmt_transfer_action(_proc: ProcurementRecommendation | None, act: _ActionContext) -> str:
    """Format narrative sentence when action is TRANSFER."""
    tx = act.best_tx
    if tx is None:
        return _fmt_monitor_action(_proc, act)
    emerg = "emergency same-day " if tx.is_emergency else ""
    return (
        f"Best action is TRANSFER: approve {emerg}move of {act.tx_qty} units from "
        f"{tx.donor_facility_id} (arrives {tx.arrival_date.isoformat()}) "
        "to bridge coverage immediately."
    )


def _fmt_both_action(proc: ProcurementRecommendation | None, act: _ActionContext) -> str:
    """Format narrative sentence when action is BOTH."""
    tx = act.best_tx
    if tx is None or proc is None:
        return _fmt_monitor_action(proc, act)
    emerg = "emergency same-day " if tx.is_emergency else ""
    return (
        f"Best action is BOTH: approve {emerg}transfer of {act.tx_qty} units from "
        f"{tx.donor_facility_id} (arrives {tx.arrival_date.isoformat()}) "
        f"and order {proc.order_quantity} units by {proc.order_by.isoformat()}."
    )


def _fmt_procure_action(proc: ProcurementRecommendation | None, act: _ActionContext) -> str:
    """Format narrative sentence when action is PROCURE."""
    if proc is None:
        return _fmt_monitor_action(proc, act)
    detail = f" ({act.block_reason})" if act.block_reason else ""
    return (
        f"Best action is PROCURE{detail}: order {proc.order_quantity} units by "
        f"{proc.order_by.isoformat()} ({proc.urgency.value})."
    )


def _fmt_monitor_action(_proc: ProcurementRecommendation | None, _act: _ActionContext) -> str:
    """Format narrative sentence when action is MONITOR."""
    return "Continue monitoring; stock position remains within acceptable cover thresholds."


_ActionFormatter = Callable[[ProcurementRecommendation | None, _ActionContext], str]
_ACTION_FORMATTERS: MappingProxyType[RecommendedAction, _ActionFormatter] = MappingProxyType(
    {
        RecommendedAction.TRANSFER: _fmt_transfer_action,
        RecommendedAction.BOTH: _fmt_both_action,
        RecommendedAction.PROCURE: _fmt_procure_action,
        RecommendedAction.MONITOR: _fmt_monitor_action,
    }
)


def _narrative_action(procurement: ProcurementRecommendation | None, act: _ActionContext) -> str:
    """Dispatch the closing recommended-action sentence via lookup strategy."""
    formatter = _ACTION_FORMATTERS.get(act.action, _fmt_monitor_action)
    return formatter(procurement, act)


def _earliest_usable_expiry(
    batches: list[StockBatch], facility_id: str, medicine_id: str, as_of: date
) -> date | None:
    """Return earliest expiry date among usable lots for this pair."""
    dates = [
        b.expiry_date
        for b in batches
        if b.facility_id == facility_id
        and b.medicine_id == medicine_id
        and b.quantity > 0
        and b.expiry_date >= as_of
    ]
    return min(dates) if dates else None


def _build_projection(forecast: ItemForecast, as_of: date) -> list[ProjectionPoint]:
    """Build daily stock trajectory from today over the forecast horizon."""
    points = [ProjectionPoint(day=0, on=as_of, stock=float(forecast.usable_stock))]
    remaining = float(forecast.usable_stock)
    for idx, daily in enumerate(forecast.daily_forecast, start=1):
        remaining = max(0.0, remaining - daily)
        points.append(
            ProjectionPoint(day=idx, on=as_of + timedelta(days=idx), stock=round(remaining, 2))
        )
    return points
