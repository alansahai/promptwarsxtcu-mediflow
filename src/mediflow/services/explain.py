"""Deterministic AI decision explainer with optional silent-fallback Gemini rewrite."""

from dataclasses import dataclass
from datetime import date, timedelta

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
from mediflow.services.geo import haversine_km


@dataclass(frozen=True, slots=True)
class _ExplainCtx:
    """Bundled inputs for deterministic decision explanation."""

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


def build_insight(
    facility: Facility,
    medicine: Medicine,
    forecast: ItemForecast,
    all_forecasts: dict[tuple[str, str], ItemForecast],
    facilities: list[Facility],
    batches: list[StockBatch],
    proposals: list[TransferProposal],
    procurement: ProcurementRecommendation | None,
    as_of: date,
    limits: TransferLimits,
    settings: AppSettings,
) -> Insight:
    """Build a decision insight and optionally rewrite its narrative via Gemini."""
    ctx = _ExplainCtx(
        facility,
        medicine,
        forecast,
        all_forecasts,
        facilities,
        batches,
        proposals,
        procurement,
        as_of,
        limits,
        settings,
    )
    return _maybe_rewrite(_deterministic_insight(ctx), ctx)


def _maybe_rewrite(deterministic: Insight, ctx: _ExplainCtx) -> Insight:
    """Polish `deterministic` via Gemini when a key is present, falling back silently."""
    if not ctx.settings.gemini_api_key:
        return deterministic
    rewritten = rewrite_with_gemini(deterministic, ctx.facility, ctx.medicine, ctx.settings)
    if rewritten is None:
        return deterministic
    return deterministic.model_copy(
        update={"explanation": rewritten, "explanation_source": "gemini"}
    )


def _deterministic_insight(ctx: _ExplainCtx) -> Insight:
    """Generate a transparent rule-based decision insight without network calls."""
    inbound = _inbound_proposals_for_pair(ctx.proposals, ctx.facility.id, ctx.medicine.id)
    best_tx = inbound[0] if inbound else None
    tx_qty = sum(p.quantity for p in inbound)
    proc_qty = ctx.procurement.order_quantity if ctx.procurement else 0
    action = _choose_action(ctx.forecast.risk, tx_qty, proc_qty)
    affected = _affected_facilities(ctx.all_forecasts, ctx.medicine.id)
    block = _diagnose_transfer_block(ctx, best_tx)
    drivers = _build_drivers(ctx, best_tx, tx_qty, block)
    narrative = _compose_narrative(ctx, action, best_tx, tx_qty, affected, block)
    return _assemble_insight(
        ctx, action, narrative, drivers, affected, best_tx, tx_qty, proc_qty, block
    )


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
    ctx: _ExplainCtx,
    action: RecommendedAction,
    explanation: str,
    drivers: list[str],
    affected: list[str],
    best_tx: TransferProposal | None,
    tx_qty: int,
    proc_qty: int,
    block_reason: str | None,
) -> Insight:
    """Assemble the frozen Insight response object."""
    payload = _base_insight_fields(ctx, action, explanation, drivers, affected)
    payload.update(_action_insight_fields(ctx, best_tx, tx_qty, proc_qty, block_reason))
    return Insight.model_validate(payload)


def _base_insight_fields(
    ctx: _ExplainCtx,
    action: RecommendedAction,
    explanation: str,
    drivers: list[str],
    affected: list[str],
) -> dict[str, object]:
    """Build core demand and risk fields for an Insight."""
    fc = ctx.forecast
    return {
        "facility_id": ctx.facility.id,
        "medicine_id": ctx.medicine.id,
        "risk": fc.risk,
        "recommended_action": action,
        "explanation": explanation,
        "explanation_source": "deterministic",
        "drivers": drivers,
        "affected_facility_ids": affected,
        "usable_stock": fc.usable_stock,
        "average_daily_demand": fc.average_daily_demand,
        "trend_per_day": fc.trend_per_day,
        "days_to_stockout": fc.days_to_stockout,
        "stockout_date": fc.stockout_date,
        "confidence": fc.confidence,
        "lead_time_days": ctx.medicine.lead_time_days,
    }


def _action_insight_fields(
    ctx: _ExplainCtx,
    best_tx: TransferProposal | None,
    tx_qty: int,
    proc_qty: int,
    block_reason: str | None,
) -> dict[str, object]:
    """Build transfer, procurement, projection, and expiry fields for an Insight."""
    expiry = _earliest_usable_expiry(ctx.batches, ctx.facility.id, ctx.medicine.id, ctx.as_of)
    return {
        "transfer_quantity": tx_qty,
        "transfer_from_facility_id": best_tx.donor_facility_id if best_tx else None,
        "transfer_arrival": best_tx.arrival_date if best_tx else None,
        "procurement_quantity": proc_qty,
        "order_by": ctx.procurement.order_by if ctx.procurement else None,
        "projection": _build_projection(ctx.forecast, ctx.as_of),
        "expiry_marker": expiry,
        "block_reason": block_reason,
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


def _diagnose_transfer_block(ctx: _ExplainCtx, best_tx: TransferProposal | None) -> str | None:
    """Explain why no transfer was proposed when an item is at risk."""
    if best_tx is not None or ctx.forecast.risk == RiskLevel.LOW:
        return None
    if ctx.forecast.average_daily_demand <= ctx.limits.demand_epsilon:
        return "Demand is effectively zero; no replenishment transfer is warranted."
    any_surplus, nearby_surplus = _scan_peer_surplus(ctx)
    if not any_surplus:
        return "No facility holds surplus above its own safety stock and lead-time reserve."
    if not nearby_surplus:
        return (
            f"Surplus exists only beyond the {ctx.limits.max_distance_km:.0f} km "
            "maximum transfer distance."
        )
    return "Nearby surplus could not arrive before stockout or lacked sufficient shelf life."


def _scan_peer_surplus(ctx: _ExplainCtx) -> tuple[bool, bool]:
    """Check whether any peer or nearby peer holds stock above lead-time demand."""
    any_surplus = False
    for peer in ctx.facilities:
        if peer.id == ctx.facility.id:
            continue
        peer_fc = ctx.all_forecasts.get((peer.id, ctx.medicine.id))
        if peer_fc is None:
            continue
        min_keep = ctx.medicine.lead_time_days * peer_fc.average_daily_demand + 1
        if peer_fc.usable_stock <= min_keep:
            continue
        any_surplus = True
        if (
            haversine_km(peer, ctx.facility, ctx.limits.earth_radius_km)
            <= ctx.limits.max_distance_km
        ):
            return True, True
    return any_surplus, False


def _build_drivers(
    ctx: _ExplainCtx, best_tx: TransferProposal | None, tx_qty: int, block_reason: str | None
) -> list[str]:
    """Assemble concise quantitative bullet drivers."""
    fc = ctx.forecast
    drivers = [
        f"Stock vs demand: {fc.usable_stock} usable units at {ctx.facility.id} vs "
        f"{fc.average_daily_demand:.2f} units/day (confidence {fc.confidence:.0%})."
    ]
    if fc.expired_stock > 0:
        drivers.append(f"Expired stock excluded: {fc.expired_stock} expired units removed.")
    _append_trend_driver(drivers, fc, ctx.settings.explain_trend_threshold)
    _append_action_drivers(drivers, ctx.medicine, best_tx, tx_qty, ctx.procurement, block_reason)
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


def _append_action_drivers(
    drivers: list[str],
    medicine: Medicine,
    best_tx: TransferProposal | None,
    tx_qty: int,
    procurement: ProcurementRecommendation | None,
    block_reason: str | None,
) -> None:
    """Append transfer, constraint, and procurement bullets to `drivers`."""
    if best_tx is not None:
        prefix = "Emergency same-day relief" if best_tx.is_emergency else "Fastest relief"
        drivers.append(
            f"{prefix}: transfer {tx_qty} units (lot from {best_tx.donor_facility_id}, "
            f"arrives {best_tx.arrival_date.isoformat()}, score {best_tx.score:.1f}/100)."
        )
    elif block_reason is not None:
        drivers.append(f"Transfer constraint: {block_reason}")
    if procurement is not None:
        drivers.append(
            f"Procurement: order {procurement.order_quantity} units of {medicine.name} by "
            f"{procurement.order_by.isoformat()} ({medicine.lead_time_days}d supplier lead time)."
        )


def _compose_narrative(
    ctx: _ExplainCtx,
    action: RecommendedAction,
    best_tx: TransferProposal | None,
    tx_qty: int,
    affected: list[str],
    block_reason: str | None,
) -> str:
    """Compose a clear plain-language explanation with all key metrics."""
    fc = ctx.forecast
    if fc.days_to_stockout is None:
        return (
            f"{ctx.facility.name} ({ctx.facility.id}) holds {fc.usable_stock} usable units of "
            f"{ctx.medicine.name} with negligible demand ({fc.average_daily_demand:.2f}/day). "
            f"Risk is {fc.risk.value}; continue routine monitoring."
        )
    parts = _narrative_context(ctx.facility, ctx.medicine, fc, affected)
    parts.append(_narrative_action(action, best_tx, tx_qty, ctx.procurement, block_reason))
    return " ".join(parts)


def _narrative_context(
    facility: Facility, medicine: Medicine, forecast: ItemForecast, affected: list[str]
) -> list[str]:
    """Build opening status, spike, and affected-peer sentences."""
    out_date = forecast.stockout_date.isoformat() if forecast.stockout_date else "N/A"
    days_str = (
        f"{forecast.days_to_stockout:.1f}" if forecast.days_to_stockout is not None else "N/A"
    )
    parts = [
        f"{facility.name} ({facility.id}) is at {forecast.risk.value} risk for {medicine.name}: "
        f"{forecast.usable_stock} usable units cover {days_str} days (stockout {out_date} "
        f"at {forecast.average_daily_demand:.2f} units/day, lead time {medicine.lead_time_days}d)."
    ]
    if forecast.spike_detected:
        parts.append("A recent consumption spike lifted the short-term demand forecast.")
    if len(affected) > 1:
        parts.append(
            f"Other facilities at HIGH/CRITICAL risk for this medicine: {', '.join(affected)}."
        )
    return parts


def _narrative_action(
    action: RecommendedAction,
    best_tx: TransferProposal | None,
    tx_qty: int,
    procurement: ProcurementRecommendation | None,
    block_reason: str | None,
) -> str:
    """Build the closing recommended-action sentence."""
    if action == RecommendedAction.TRANSFER and best_tx is not None:
        emerg = "emergency same-day " if best_tx.is_emergency else ""
        return (
            f"Best action is TRANSFER: approve {emerg}move of {tx_qty} units from "
            f"{best_tx.donor_facility_id} (arrives {best_tx.arrival_date.isoformat()}) "
            "to bridge coverage immediately."
        )
    if action == RecommendedAction.BOTH and best_tx is not None and procurement is not None:
        emerg = "emergency same-day " if best_tx.is_emergency else ""
        return (
            f"Best action is BOTH: approve {emerg}transfer of {tx_qty} units from "
            f"{best_tx.donor_facility_id} (arrives {best_tx.arrival_date.isoformat()}) "
            f"and order {procurement.order_quantity} units by {procurement.order_by.isoformat()}."
        )
    if action == RecommendedAction.PROCURE and procurement is not None:
        detail = f" ({block_reason})" if block_reason else ""
        return (
            f"Best action is PROCURE{detail}: order {procurement.order_quantity} units by "
            f"{procurement.order_by.isoformat()} ({procurement.urgency.value})."
        )
    return "Continue monitoring; stock position remains within acceptable cover thresholds."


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
