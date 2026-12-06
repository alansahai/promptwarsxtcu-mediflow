"""FEFO batch expiry intelligence and wastage-prevention recommendations."""

from collections import defaultdict
from datetime import date, timedelta

from mediflow.config import ExpiryParams, TransferLimits
from mediflow.domain.models import (
    ExpiryAction,
    ExpiryAssessment,
    Facility,
    ItemForecast,
    RiskLevel,
    StockBatch,
)
from mediflow.services.geo import estimate_transit_hours, haversine_km


def assess_expiry(
    facilities: list[Facility],
    batches: list[StockBatch],
    forecasts: dict[tuple[str, str], ItemForecast],
    as_of: date,
    params: ExpiryParams,
    limits: TransferLimits,
) -> list[ExpiryAssessment]:
    """Evaluate every non-empty batch for consumption before expiry.

    Args:
        facilities: All network facilities for distance checks.
        batches: Current stock batches.
        forecasts: Precomputed forecasts per (facility_id, medicine_id).
        as_of: Current simulation date.
        params: Expiry assessment thresholds.
        limits: Transport distance and speed limits.

    Returns:
        Sorted list of ExpiryAssessment records.
    """
    fac_map = {fac.id: fac for fac in facilities}
    grouped: dict[tuple[str, str], list[StockBatch]] = defaultdict(list)
    for batch in batches:
        if batch.quantity > 0:
            grouped[(batch.facility_id, batch.medicine_id)].append(batch)

    assessments: list[ExpiryAssessment] = []
    for (facility_id, medicine_id), pair_batches in grouped.items():
        local_forecast = forecasts.get((facility_id, medicine_id))
        assessments.extend(
            _assess_pair_batches(
                facility_id=facility_id,
                medicine_id=medicine_id,
                pair_batches=pair_batches,
                local_forecast=local_forecast,
                forecasts=forecasts,
                fac_map=fac_map,
                as_of=as_of,
                params=params,
                limits=limits,
            )
        )

    return sorted(
        assessments,
        key=lambda item: (
            -item.at_risk_quantity,
            item.days_to_expiry,
            item.facility_id,
            item.medicine_id,
            item.batch_id,
        ),
    )


def _assess_pair_batches(
    facility_id: str,
    medicine_id: str,
    pair_batches: list[StockBatch],
    local_forecast: ItemForecast | None,
    forecasts: dict[tuple[str, str], ItemForecast],
    fac_map: dict[str, Facility],
    as_of: date,
    params: ExpiryParams,
    limits: TransferLimits,
) -> list[ExpiryAssessment]:
    """Simulate FEFO consumption across one facility-medicine pair's batches."""
    results: list[ExpiryAssessment] = []
    usable: list[StockBatch] = []

    for batch in sorted(pair_batches, key=lambda b: (b.expiry_date, b.id)):
        days_left = (batch.expiry_date - as_of).days
        if days_left < 0:
            results.append(
                ExpiryAssessment(
                    batch_id=batch.id,
                    batch_number=batch.batch_number,
                    facility_id=facility_id,
                    medicine_id=medicine_id,
                    quantity=batch.quantity,
                    expiry_date=batch.expiry_date,
                    days_to_expiry=days_left,
                    projected_consumption=0,
                    at_risk_quantity=batch.quantity,
                    action=ExpiryAction.DISCOUNT_OR_RETURN,
                    reason="Batch is already expired and excluded from usable stock.",
                )
            )
        else:
            usable.append(batch)

    if not usable:
        return results

    consumed_by_id = _simulate_fefo_consumption(usable, local_forecast, as_of, params)
    for batch in usable:
        days_left = (batch.expiry_date - as_of).days
        consumed = min(batch.quantity, round(consumed_by_id.get(batch.id, 0.0)))
        at_risk = max(0, batch.quantity - consumed)
        action, reason = _recommend_action(
            batch=batch,
            days_left=days_left,
            at_risk=at_risk,
            local_forecast=local_forecast,
            forecasts=forecasts,
            fac_map=fac_map,
            params=params,
            limits=limits,
        )
        results.append(
            ExpiryAssessment(
                batch_id=batch.id,
                batch_number=batch.batch_number,
                facility_id=facility_id,
                medicine_id=medicine_id,
                quantity=batch.quantity,
                expiry_date=batch.expiry_date,
                days_to_expiry=days_left,
                projected_consumption=consumed,
                at_risk_quantity=at_risk,
                action=action,
                reason=reason,
            )
        )
    return results


def _simulate_fefo_consumption(
    usable: list[StockBatch],
    forecast: ItemForecast | None,
    as_of: date,
    params: ExpiryParams,
) -> dict[str, float]:
    """Allocate daily projected demand to earliest-expiring non-expired batches."""
    if forecast is None or forecast.average_daily_demand <= params.demand_epsilon:
        return {batch.id: 0.0 for batch in usable}

    remaining = {batch.id: float(batch.quantity) for batch in usable}
    consumed = {batch.id: 0.0 for batch in usable}
    max_days = min(
        params.sim_cap_days,
        max((batch.expiry_date - as_of).days for batch in usable) + 1,
    )

    for day_idx in range(max_days):
        current_day = as_of + timedelta(days=day_idx)
        demand = (
            forecast.daily_forecast[day_idx]
            if day_idx < len(forecast.daily_forecast)
            else forecast.average_daily_demand
        )
        if demand <= params.demand_epsilon:
            continue
        to_consume = demand
        for batch in usable:
            if to_consume <= 0.0:
                break
            if batch.expiry_date < current_day or remaining[batch.id] <= 0.0:
                continue
            take = min(remaining[batch.id], to_consume)
            remaining[batch.id] -= take
            consumed[batch.id] += take
            to_consume -= take
        if all(val <= 0.0 for val in remaining.values()):
            break
    return consumed


def _recommend_action(
    batch: StockBatch,
    days_left: int,
    at_risk: int,
    local_forecast: ItemForecast | None,
    forecasts: dict[tuple[str, str], ItemForecast],
    fac_map: dict[str, Facility],
    params: ExpiryParams,
    limits: TransferLimits,
) -> tuple[ExpiryAction, str]:
    """Pick the operational expiry action for a usable batch."""
    if at_risk > 0:
        target = _find_higher_demand_target(
            batch=batch,
            days_left=days_left,
            local_forecast=local_forecast,
            forecasts=forecasts,
            fac_map=fac_map,
            params=params,
            limits=limits,
        )
        if target is not None:
            target_id, target_demand = target
            return (
                ExpiryAction.TRANSFER,
                f"{at_risk} units risk expiring in {days_left}d; transfer to {target_id} "
                f"(demand {target_demand:.2f}/day).",
            )
        return (
            ExpiryAction.DISCOUNT_OR_RETURN,
            f"{at_risk} of {batch.quantity} units projected unused before expiry in {days_left}d; "
            "discount or return to supplier.",
        )

    if days_left <= params.fefo_window_days:
        return (
            ExpiryAction.USE_FIRST,
            f"Dispense first (FEFO): expires in {days_left}d; demand consumes all units.",
        )
    return (
        ExpiryAction.MONITOR,
        f"Projected demand consumes batch well ahead of {days_left}d expiry.",
    )


def _find_higher_demand_target(
    batch: StockBatch,
    days_left: int,
    local_forecast: ItemForecast | None,
    forecasts: dict[tuple[str, str], ItemForecast],
    fac_map: dict[str, Facility],
    params: ExpiryParams,
    limits: TransferLimits,
) -> tuple[str, float] | None:
    """Locate a nearby facility with sufficiently higher demand to absorb at-risk stock."""
    origin = fac_map.get(batch.facility_id)
    if origin is None:
        return None
    local_demand = local_forecast.average_daily_demand if local_forecast else 0.0
    min_target_demand = max(params.demand_epsilon, local_demand * params.higher_demand_ratio)

    best: tuple[float, str, float] | None = None
    for (fac_id, med_id), candidate in forecasts.items():
        if med_id != batch.medicine_id or fac_id == batch.facility_id:
            continue
        dest = fac_map.get(fac_id)
        if dest is None:
            continue
        dist = haversine_km(origin, dest, limits.earth_radius_km)
        if dist > limits.max_distance_km:
            continue
        transit_days = estimate_transit_hours(dist, limits) / 24.0
        if days_left <= transit_days + 1.0:
            continue
        qualifies = (
            candidate.average_daily_demand >= min_target_demand
            or candidate.risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}
        ) and candidate.average_daily_demand > params.demand_epsilon
        if not qualifies:
            continue
        rank = (
            0 if candidate.risk == RiskLevel.CRITICAL else 1,
            -candidate.average_daily_demand,
            dist,
        )
        if best is None or rank < (best[0], -best[2], dist):
            best = (float(rank[0]), fac_id, candidate.average_daily_demand)

    if best is None:
        return None
    return best[1], best[2]
