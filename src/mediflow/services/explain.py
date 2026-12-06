"""Deterministic AI decision explainer with optional silent-fallback Gemini rewrite."""

import json
import logging
import urllib.error
import urllib.request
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
from mediflow.services.geo import haversine_km

logger = logging.getLogger(__name__)
_GEMINI_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)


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
    """Build a full decision insight and optionally rewrite its narrative via Gemini.

    Args:
        facility: Target facility.
        medicine: Target medicine.
        forecast: Forecast for (facility, medicine).
        all_forecasts: Network forecasts used to identify peer risk and block reasons.
        facilities: All facilities for distance diagnostics.
        batches: All batches in the network.
        proposals: Current pending transfer proposals.
        procurement: Procurement recommendation for this pair, if any.
        as_of: Current simulation date.
        limits: Transfer limits used to explain transfer blocks.
        settings: Application settings containing optional Gemini credentials.

    Returns:
        Structured Insight with explanation, drivers, and projection points.
    """
    deterministic = _deterministic_insight(
        facility=facility,
        medicine=medicine,
        forecast=forecast,
        all_forecasts=all_forecasts,
        facilities=facilities,
        batches=batches,
        proposals=proposals,
        procurement=procurement,
        as_of=as_of,
        limits=limits,
    )
    if not settings.gemini_api_key:
        return deterministic

    rewritten = _rewrite_with_gemini(deterministic, facility, medicine, settings)
    if rewritten is None:
        return deterministic
    return deterministic.model_copy(
        update={"explanation": rewritten, "explanation_source": "gemini"}
    )


def _deterministic_insight(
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
) -> Insight:
    """Generate a transparent rule-based decision insight without network calls."""
    inbound_props = [
        p
        for p in proposals
        if p.receiver_facility_id == facility.id
        and p.medicine_id == medicine.id
        and p.status == TransferStatus.PENDING_APPROVAL
    ]
    inbound_props.sort(key=lambda item: (-item.score, item.id))
    best_transfer = inbound_props[0] if inbound_props else None
    transfer_qty = sum(p.quantity for p in inbound_props)
    proc_qty = procurement.order_quantity if procurement else 0

    action = _choose_action(forecast.risk, transfer_qty, proc_qty)
    affected = sorted(
        fac_id
        for (fac_id, med_id), fc in all_forecasts.items()
        if med_id == medicine.id and fc.risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}
    )
    block_reason = _diagnose_transfer_block(
        facility=facility,
        medicine=medicine,
        forecast=forecast,
        best_transfer=best_transfer,
        all_forecasts=all_forecasts,
        facilities=facilities,
        limits=limits,
    )
    drivers = _build_drivers(
        facility=facility,
        medicine=medicine,
        forecast=forecast,
        best_transfer=best_transfer,
        transfer_qty=transfer_qty,
        procurement=procurement,
        block_reason=block_reason,
    )
    explanation = _compose_narrative(
        facility=facility,
        medicine=medicine,
        forecast=forecast,
        action=action,
        best_transfer=best_transfer,
        transfer_qty=transfer_qty,
        procurement=procurement,
        affected=affected,
        block_reason=block_reason,
    )
    expiry_marker = _earliest_usable_expiry(batches, facility.id, medicine.id, as_of)
    projection = _build_projection(forecast, as_of)

    return Insight(
        facility_id=facility.id,
        medicine_id=medicine.id,
        risk=forecast.risk,
        recommended_action=action,
        explanation=explanation,
        explanation_source="deterministic",
        drivers=drivers,
        affected_facility_ids=affected,
        usable_stock=forecast.usable_stock,
        average_daily_demand=forecast.average_daily_demand,
        trend_per_day=forecast.trend_per_day,
        days_to_stockout=forecast.days_to_stockout,
        stockout_date=forecast.stockout_date,
        confidence=forecast.confidence,
        lead_time_days=medicine.lead_time_days,
        transfer_quantity=transfer_qty,
        transfer_from_facility_id=best_transfer.donor_facility_id if best_transfer else None,
        transfer_arrival=best_transfer.arrival_date if best_transfer else None,
        procurement_quantity=proc_qty,
        order_by=procurement.order_by if procurement else None,
        projection=projection,
        expiry_marker=expiry_marker,
        block_reason=block_reason,
    )


def _choose_action(risk: RiskLevel, transfer_qty: int, procurement_qty: int) -> RecommendedAction:
    """Determine which action reduces risk most."""
    if transfer_qty > 0 and procurement_qty > 0:
        return RecommendedAction.BOTH
    if transfer_qty > 0:
        return RecommendedAction.TRANSFER
    if procurement_qty > 0:
        return RecommendedAction.PROCURE
    if risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
        return RecommendedAction.PROCURE
    return RecommendedAction.MONITOR


def _diagnose_transfer_block(
    facility: Facility,
    medicine: Medicine,
    forecast: ItemForecast,
    best_transfer: TransferProposal | None,
    all_forecasts: dict[tuple[str, str], ItemForecast],
    facilities: list[Facility],
    limits: TransferLimits,
) -> str | None:
    """Explain why no transfer was proposed when an item is at risk."""
    if best_transfer is not None or forecast.risk == RiskLevel.LOW:
        return None
    if forecast.average_daily_demand <= limits.demand_epsilon:
        return "Demand is effectively zero; no replenishment transfer is warranted."

    nearby_surplus = False
    any_surplus = False
    for peer in facilities:
        if peer.id == facility.id:
            continue
        peer_fc = all_forecasts.get((peer.id, medicine.id))
        if peer_fc is None:
            continue
        min_keep = medicine.lead_time_days * peer_fc.average_daily_demand
        if peer_fc.usable_stock > min_keep + 1:
            any_surplus = True
            dist = haversine_km(peer, facility, limits.earth_radius_km)
            if dist <= limits.max_distance_km:
                nearby_surplus = True
                break

    if not any_surplus:
        return "No facility holds surplus above its own safety stock and lead-time reserve."
    if not nearby_surplus:
        return (
            f"Surplus exists only beyond the {limits.max_distance_km:.0f} km "
            "maximum transfer distance."
        )
    return (
        "Nearby surplus could not arrive before stockout or lacked sufficient remaining shelf life."
    )


def _build_drivers(
    facility: Facility,
    medicine: Medicine,
    forecast: ItemForecast,
    best_transfer: TransferProposal | None,
    transfer_qty: int,
    procurement: ProcurementRecommendation | None,
    block_reason: str | None,
) -> list[str]:
    """Assemble concise quantitative bullet drivers."""
    drivers: list[str] = [
        f"Stock vs demand: {forecast.usable_stock} usable units at {facility.id} vs "
        f"{forecast.average_daily_demand:.2f} units/day (confidence {forecast.confidence:.0%})."
    ]
    if forecast.expired_stock > 0:
        drivers.append(
            f"Expired stock excluded: {forecast.expired_stock} expired units removed "
            "from usable balance."
        )
    if forecast.spike_detected:
        drivers.append(
            "Demand spike detected in the latest 3-day window; near-term demand elevated."
        )
    elif abs(forecast.trend_per_day) >= 0.02:
        direction = "upward" if forecast.trend_per_day > 0 else "downward"
        drivers.append(
            f"Consumption shows a {direction} trend of {forecast.trend_per_day:+.3f} units/day."
        )
    if best_transfer is not None:
        prefix = "Emergency same-day relief" if best_transfer.is_emergency else "Fastest relief"
        drivers.append(
            f"{prefix}: transfer {transfer_qty} units (lot from "
            f"{best_transfer.donor_facility_id}, arriving "
            f"{best_transfer.arrival_date.isoformat()}, score {best_transfer.score:.1f}/100)."
        )
    elif block_reason is not None:
        drivers.append(f"Transfer constraint: {block_reason}")
    if procurement is not None:
        drivers.append(
            f"Procurement: order {procurement.order_quantity} units of {medicine.name} by "
            f"{procurement.order_by.isoformat()} ({medicine.lead_time_days}d supplier lead time)."
        )
    return drivers


def _compose_narrative(
    facility: Facility,
    medicine: Medicine,
    forecast: ItemForecast,
    action: RecommendedAction,
    best_transfer: TransferProposal | None,
    transfer_qty: int,
    procurement: ProcurementRecommendation | None,
    affected: list[str],
    block_reason: str | None,
) -> str:
    """Compose a clear plain-language explanation with all key metrics."""
    if forecast.days_to_stockout is None:
        return (
            f"{facility.name} ({facility.id}) holds {forecast.usable_stock} usable units of "
            f"{medicine.name} with negligible demand ({forecast.average_daily_demand:.2f}/day). "
            f"Risk is {forecast.risk.value}; continue routine monitoring."
        )

    out_date = forecast.stockout_date.isoformat() if forecast.stockout_date else "N/A"
    parts = [
        f"{facility.name} ({facility.id}) is at {forecast.risk.value} risk for {medicine.name}: "
        f"{forecast.usable_stock} usable units cover {forecast.days_to_stockout:.1f} days "
        f"(projected stockout {out_date} at {forecast.average_daily_demand:.2f} units/day, "
        f"supplier lead time {medicine.lead_time_days} days)."
    ]
    if forecast.spike_detected:
        parts.append("A recent consumption spike lifted the short-term demand forecast.")
    if len(affected) > 1:
        parts.append(
            f"Other facilities at HIGH/CRITICAL risk for this medicine: {', '.join(affected)}."
        )

    if action == RecommendedAction.TRANSFER and best_transfer is not None:
        emerg = "emergency same-day " if best_transfer.is_emergency else ""
        parts.append(
            f"Best action is TRANSFER: approve {emerg}move of {transfer_qty} units from "
            f"{best_transfer.donor_facility_id} (arrives "
            f"{best_transfer.arrival_date.isoformat()}) to bridge coverage immediately."
        )
    elif action == RecommendedAction.BOTH and best_transfer is not None and procurement is not None:
        emerg = "emergency same-day " if best_transfer.is_emergency else ""
        parts.append(
            f"Best action is BOTH: approve {emerg}transfer of {transfer_qty} units from "
            f"{best_transfer.donor_facility_id} (arrives "
            f"{best_transfer.arrival_date.isoformat()}) for immediate relief, and order "
            f"{procurement.order_quantity} units by {procurement.order_by.isoformat()} "
            "to restore target stock."
        )
    elif action == RecommendedAction.PROCURE and procurement is not None:
        detail = f" ({block_reason})" if block_reason else ""
        parts.append(
            f"Best action is PROCURE{detail}: order {procurement.order_quantity} units by "
            f"{procurement.order_by.isoformat()} ({procurement.urgency.value})."
        )
    else:
        parts.append(
            "Continue monitoring; stock position remains within acceptable cover thresholds."
        )

    return " ".join(parts)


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
            ProjectionPoint(
                day=idx,
                on=as_of + timedelta(days=idx),
                stock=round(remaining, 2),
            )
        )
    return points


def _rewrite_with_gemini(
    insight: Insight,
    facility: Facility,
    medicine: Medicine,
    settings: AppSettings,
) -> str | None:
    """Optionally polish the deterministic explanation with Gemini, failing silently."""
    api_key = settings.gemini_api_key
    if not api_key:
        return None

    prompt = (
        "Rewrite this regional pharmacy supply decision into 2-3 concise sentences for a "
        "Regional Health Supply Coordinator. Preserve every number, date, and facility code. "
        "Do not invent facts.\n\n"
        f"Facility: {facility.id} ({facility.name})\n"
        f"Medicine: {medicine.id} ({medicine.name})\n"
        f"Recommended action: {insight.recommended_action.value}\n"
        f"Deterministic explanation: {insight.explanation}"
    )
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 256},
        }
    ).encode("utf-8")

    url = _GEMINI_URL_TEMPLATE.format(model=settings.gemini_model)
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.gemini_timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = (
            body.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        if not text or len(text) > settings.gemini_max_chars:
            return None
        return str(text)
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, OSError) as exc:
        logger.warning(
            "Gemini rewrite skipped (%s); using deterministic explanation.", type(exc).__name__
        )
        return None
