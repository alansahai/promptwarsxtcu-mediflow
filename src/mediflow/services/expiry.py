"""FEFO batch expiry intelligence and wastage-prevention recommendations."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import ExpiryParams, TransferLimits
from mediflow.domain.models import (
    ExpiryAction,
    ExpiryAssessment,
    Facility,
    ItemForecast,
    Medicine,
    RiskLevel,
    StockBatch,
)
from mediflow.services.utils import cold_chain_transfer_allowed, transit_days_between


@dataclass(frozen=True, slots=True)
class ExpiryRequest:
    """Inputs required to evaluate FEFO batch expiry across the network."""

    facilities: list[Facility]
    batches: list[StockBatch]
    forecasts: dict[tuple[str, str], ItemForecast]
    as_of: date
    params: ExpiryParams
    limits: TransferLimits
    medicines: list[Medicine] | tuple[Medicine, ...] = ()


@dataclass(frozen=True, slots=True)
class _ExpiryCtx:
    """Shared context passed through expiry-assessment helpers."""

    fac_map: dict[str, Facility]
    med_map: dict[str, Medicine]
    as_of: date
    params: ExpiryParams
    limits: TransferLimits


def assess_expiry(req: ExpiryRequest) -> list[ExpiryAssessment]:
    """Evaluate every non-empty batch for consumption before expiry."""
    ctx = _ExpiryCtx(
        {fac.id: fac for fac in req.facilities},
        {med.id: med for med in req.medicines},
        req.as_of,
        req.params,
        req.limits,
    )
    grouped = _group_nonzero_batches(req.batches)
    forecasts_by_med = _index_forecasts_by_medicine(req.forecasts)
    assessments: list[ExpiryAssessment] = []
    for (fac_id, med_id), pair_batches in grouped.items():
        assessments.extend(
            _assess_pair_batches(
                pair_batches,
                req.forecasts.get((fac_id, med_id)),
                forecasts_by_med.get(med_id, []),
                ctx,
            )
        )
    return sorted(assessments, key=_expiry_sort_key)


def _group_nonzero_batches(batches: list[StockBatch]) -> dict[tuple[str, str], list[StockBatch]]:
    """Group non-empty batches by (facility_id, medicine_id)."""
    grouped: dict[tuple[str, str], list[StockBatch]] = defaultdict(list)
    for batch in batches:
        if batch.quantity > 0:
            grouped[(batch.facility_id, batch.medicine_id)].append(batch)
    return grouped


def _index_forecasts_by_medicine(
    forecasts: dict[tuple[str, str], ItemForecast],
) -> dict[str, list[ItemForecast]]:
    """Pre-index forecasts by medicine_id to avoid cross-network scans."""
    by_med: dict[str, list[ItemForecast]] = defaultdict(list)
    for fc in forecasts.values():
        by_med[fc.medicine_id].append(fc)
    return by_med


def _expiry_sort_key(item: ExpiryAssessment) -> tuple[int, int, str, str, str]:
    """Sort highest at-risk quantity and earliest expiry first."""
    return (
        -item.at_risk_quantity,
        item.days_to_expiry,
        item.facility_id,
        item.medicine_id,
        item.batch_id,
    )


def _assess_pair_batches(
    pair_batches: list[StockBatch],
    local_forecast: ItemForecast | None,
    peer_forecasts: list[ItemForecast],
    ctx: _ExpiryCtx,
) -> list[ExpiryAssessment]:
    """Simulate FEFO consumption across one facility-medicine pair's batches."""
    sorted_batches = sorted(pair_batches, key=lambda b: (b.expiry_date, b.id))
    expired = [b for b in sorted_batches if b.expiry_date < ctx.as_of]
    usable = [b for b in sorted_batches if b.expiry_date >= ctx.as_of]
    results = [_expired_assessment(b, (b.expiry_date - ctx.as_of).days) for b in expired]
    if not usable:
        return results
    consumed = _simulate_fefo_consumption(usable, local_forecast, ctx.as_of, ctx.params)
    for batch in usable:
        results.append(
            _usable_assessment(
                batch, consumed.get(batch.id, 0.0), (local_forecast, peer_forecasts), ctx
            )
        )
    return results


def _expired_assessment(batch: StockBatch, days_left: int) -> ExpiryAssessment:
    """Build an ExpiryAssessment for an already-expired lot."""
    return ExpiryAssessment(
        batch_id=batch.id,
        batch_number=batch.batch_number,
        facility_id=batch.facility_id,
        medicine_id=batch.medicine_id,
        quantity=batch.quantity,
        expiry_date=batch.expiry_date,
        days_to_expiry=days_left,
        projected_consumption=0,
        at_risk_quantity=batch.quantity,
        action=ExpiryAction.DISCOUNT_OR_RETURN,
        reason="Batch is already expired and excluded from usable stock.",
    )


def _usable_assessment(
    batch: StockBatch,
    raw_consumed: float,
    forecasts_pair: tuple[ItemForecast | None, list[ItemForecast]],
    ctx: _ExpiryCtx,
) -> ExpiryAssessment:
    """Build an ExpiryAssessment for a non-expired lot."""
    days_left = (batch.expiry_date - ctx.as_of).days
    consumed = min(batch.quantity, round(raw_consumed))
    at_risk = max(0, batch.quantity - consumed)
    action, reason = _recommend_action(batch, (days_left, at_risk), forecasts_pair, ctx)
    return ExpiryAssessment(
        batch_id=batch.id,
        batch_number=batch.batch_number,
        facility_id=batch.facility_id,
        medicine_id=batch.medicine_id,
        quantity=batch.quantity,
        expiry_date=batch.expiry_date,
        days_to_expiry=days_left,
        projected_consumption=consumed,
        at_risk_quantity=at_risk,
        action=action,
        reason=reason,
    )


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
    max_days = min(params.sim_cap_days, max((b.expiry_date - as_of).days for b in usable) + 1)
    for day_idx in range(max_days):
        if _step_fefo_day(usable, (remaining, consumed), forecast, (as_of, day_idx, params)):
            break
    return consumed


def _step_fefo_day(
    usable: list[StockBatch],
    pools: tuple[dict[str, float], dict[str, float]],
    forecast: ItemForecast,
    step: tuple[date, int, ExpiryParams],
) -> bool:
    """Run one FEFO day and return True when all usable lots are depleted."""
    remaining, consumed = pools
    as_of, day_idx, params = step
    demand = _demand_for_day(forecast, day_idx)
    if demand > params.demand_epsilon:
        _consume_one_day(usable, remaining, consumed, (demand, as_of + timedelta(days=day_idx)))
    return all(val <= 0.0 for val in remaining.values())


def _demand_for_day(forecast: ItemForecast, day_idx: int) -> float:
    """Return forecast demand on day `day_idx`, falling back to mean beyond horizon."""
    if day_idx < len(forecast.daily_forecast):
        return forecast.daily_forecast[day_idx]
    return forecast.average_daily_demand


def _consume_one_day(
    usable: list[StockBatch],
    remaining: dict[str, float],
    consumed: dict[str, float],
    day_spec: tuple[float, date],
) -> None:
    """Deduct one day's demand across usable lots in FEFO order."""
    to_consume, current_day = day_spec
    for batch in usable:
        if to_consume <= 0.0:
            break
        if batch.expiry_date < current_day or remaining[batch.id] <= 0.0:
            continue
        take = min(remaining[batch.id], to_consume)
        remaining[batch.id] -= take
        consumed[batch.id] += take
        to_consume -= take


def _recommend_action(
    batch: StockBatch,
    counts: tuple[int, int],
    forecasts_pair: tuple[ItemForecast | None, list[ItemForecast]],
    ctx: _ExpiryCtx,
) -> tuple[ExpiryAction, str]:
    """Pick the operational expiry action for a usable batch."""
    days_left, at_risk = counts
    if at_risk > 0:
        target = _find_higher_demand_target(batch, days_left, forecasts_pair, ctx)
        if target is not None:
            return ExpiryAction.TRANSFER, _transfer_reason(at_risk, days_left, target)
        return ExpiryAction.DISCOUNT_OR_RETURN, _return_reason(at_risk, batch.quantity, days_left)
    if days_left <= ctx.params.fefo_window_days:
        return (
            ExpiryAction.USE_FIRST,
            f"Dispense first (FEFO): expires in {days_left}d; demand consumes all units.",
        )
    return (
        ExpiryAction.MONITOR,
        f"Projected demand consumes batch well ahead of {days_left}d expiry.",
    )


def _transfer_reason(at_risk: int, days_left: int, target: tuple[str, float]) -> str:
    """Format expiry transfer justification."""
    return (
        f"{at_risk} units risk expiring in {days_left}d; transfer to {target[0]} "
        f"(demand {target[1]:.2f}/day)."
    )


def _return_reason(at_risk: int, total: int, days_left: int) -> str:
    """Format expiry discount/return justification."""
    return (
        f"{at_risk} of {total} units projected unused before expiry in {days_left}d; "
        "discount or return."
    )


def _find_higher_demand_target(
    batch: StockBatch,
    days_left: int,
    forecasts_pair: tuple[ItemForecast | None, list[ItemForecast]],
    ctx: _ExpiryCtx,
) -> tuple[str, float] | None:
    """Locate a nearby facility with higher demand to absorb at-risk stock."""
    local_forecast, peer_forecasts = forecasts_pair
    origin = ctx.fac_map.get(batch.facility_id)
    if origin is None:
        return None
    local_demand = local_forecast.average_daily_demand if local_forecast else 0.0
    min_demand = max(ctx.params.demand_epsilon, local_demand * ctx.params.higher_demand_ratio)
    best: tuple[tuple[int, float, float], str, float] | None = None
    for candidate in peer_forecasts:
        rank = _score_expiry_peer(days_left, (origin, min_demand), candidate, ctx)
        if rank is not None and (best is None or rank < best[0]):
            best = (rank, candidate.facility_id, candidate.average_daily_demand)
    return (best[1], best[2]) if best is not None else None


def _score_expiry_peer(
    days_left: int,
    origin_spec: tuple[Facility, float],
    candidate: ItemForecast,
    ctx: _ExpiryCtx,
) -> tuple[int, float, float] | None:
    """Return a deterministic priority rank for a candidate transfer target, or None."""
    origin, min_demand = origin_spec
    if (
        candidate.facility_id == origin.id
        or candidate.average_daily_demand <= ctx.params.demand_epsilon
    ):
        return None
    dest = ctx.fac_map.get(candidate.facility_id)
    if dest is None or not cold_chain_transfer_allowed(
        origin, dest, ctx.med_map.get(candidate.medicine_id)
    ):
        return None
    dist, transit_days = transit_days_between(origin, dest, ctx.limits, ctx.params.hours_per_day)
    if (
        dist > ctx.limits.max_distance_km
        or days_left <= transit_days + ctx.params.transfer_buffer_days
    ):
        return None
    if not _peer_qualifies(candidate, min_demand):
        return None
    return (0 if candidate.risk == RiskLevel.CRITICAL else 1, -candidate.average_daily_demand, dist)


def _peer_qualifies(candidate: ItemForecast, min_demand: float) -> bool:
    """Return True when a peer's demand or risk justifies receiving near-expiry stock."""
    return candidate.average_daily_demand >= min_demand or candidate.risk in {
        RiskLevel.CRITICAL,
        RiskLevel.HIGH,
    }
