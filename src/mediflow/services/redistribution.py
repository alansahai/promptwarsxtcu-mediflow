"""Priority-queue greedy redistribution matching across the regional network."""

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import TransferLimits
from mediflow.domain.clock import Clock
from mediflow.domain.models import (
    Facility,
    InboundOrder,
    ItemForecast,
    Medicine,
    StockBatch,
    TransferProposal,
)
from mediflow.services.redistribution_scoring import (
    ProposalDraft,
    ScoreInput,
    lane_key,
    make_proposal,
    score_candidate,
    usable_transfer_quantity,
)
from mediflow.services.utils import (
    active_inbound_by_pair,
    cold_chain_transfer_allowed,
    estimate_transit_hours,
    haversine_km,
)


@dataclass(frozen=True, slots=True)
class TransferRequest:
    """Inputs required to generate optimal inter-facility transfer proposals."""

    facilities: list[Facility]
    medicines: list[Medicine]
    batches: list[StockBatch]
    forecasts: dict[tuple[str, str], ItemForecast]
    inbound: list[InboundOrder]
    rejected_pairs: set[str]
    clock: Clock
    limits: TransferLimits


@dataclass(frozen=True, slots=True)
class _MatchCandidate:
    """Evaluated donor-batch transfer option for one trip."""

    score: float
    batch: StockBatch
    qty: int
    dist_km: float
    hours: float
    arrival_date: date
    is_emergency: bool


@dataclass(slots=True)
class _DonorPools:
    """Mutable remaining batch and donor-exportable stock balances."""

    batch_rem: dict[str, int]
    donor_exportable: dict[tuple[str, str], int]
    batches_by_med: dict[str, list[StockBatch]]


@dataclass(frozen=True, slots=True)
class _MatchCtx:
    """Shared lookup tables and constraints during matching."""

    pools: _DonorPools
    fac_map: dict[str, Facility]
    med_map: dict[str, Medicine]
    rejected_pairs: set[str]
    clock: Clock
    limits: TransferLimits


def propose_transfers(req: TransferRequest) -> list[TransferProposal]:
    """Match surplus donor batches to shortage facilities under safety and transit rules."""
    fac_map = {fac.id: fac for fac in req.facilities}
    med_map = {med.id: med for med in req.medicines}
    pools = _build_donor_pools(req)
    ctx = _MatchCtx(pools, fac_map, med_map, req.rejected_pairs, req.clock, req.limits)
    inbound_qty = active_inbound_by_pair(req.inbound, req.clock.today())
    heap = _build_receiver_heap(req.forecasts, inbound_qty, req.limits)
    proposals: list[TransferProposal] = []
    while heap:
        _, _, fac_id, med_id, needed = heapq.heappop(heap)
        proposals.extend(
            _match_receiver(
                (fac_map[fac_id], med_map[med_id]), req.forecasts[(fac_id, med_id)], needed, ctx
            )
        )
    return sorted(proposals, key=lambda item: (-item.score, item.id))


def _match_receiver(
    pair: tuple[Facility, Medicine],
    receiver_fc: ItemForecast,
    needed_qty: int,
    ctx: _MatchCtx,
) -> list[TransferProposal]:
    """Allocate up to `max_trips` donor batches for one urgent receiver."""
    receiver_fac, medicine = pair
    if medicine.cold_chain_required and not receiver_fac.cold_chain_capable:
        return []
    created: list[TransferProposal] = []
    remaining_need = needed_qty
    for trip_idx in range(1, ctx.limits.max_trips + 1):
        cand = (
            _pick_best_batch(receiver_fac, receiver_fc, remaining_need, ctx)
            if remaining_need > 0
            else None
        )
        if cand is None:
            break
        ctx.pools.batch_rem[cand.batch.id] -= cand.qty
        ctx.pools.donor_exportable[(cand.batch.facility_id, medicine.id)] -= cand.qty
        remaining_need -= cand.qty
        created.append(
            _to_proposal((medicine, receiver_fac.id), receiver_fc, (cand, trip_idx), ctx.clock)
        )
    return created


def _to_proposal(
    pair: tuple[Medicine, str],
    receiver_fc: ItemForecast,
    match_info: tuple[_MatchCandidate, int],
    clock: Clock,
) -> TransferProposal:
    """Convert a matched candidate into a TransferProposal."""
    medicine, receiver_id = pair
    cand, trip_idx = match_info
    draft = ProposalDraft(
        medicine,
        cand.batch,
        receiver_id,
        cand.qty,
        cand.dist_km,
        cand.hours,
        cand.arrival_date,
        cand.score,
        trip_idx,
        receiver_fc,
        cand.is_emergency,
    )
    return make_proposal(draft, clock)


def _build_donor_pools(req: TransferRequest) -> _DonorPools:
    """Calculate each donor's exportable stock above safety stock + lead-time demand."""
    as_of = req.clock.today()
    batch_rem: dict[str, int] = {}
    batches_by_med: dict[str, list[StockBatch]] = defaultdict(list)
    for batch in req.batches:
        if batch.quantity > 0 and batch.expiry_date >= as_of:
            batch_rem[batch.id] = batch.quantity
            batches_by_med[batch.medicine_id].append(batch)
    for med_id in batches_by_med:
        batches_by_med[med_id].sort(key=lambda b: (b.expiry_date, b.id))
    donor_exportable = _compute_exportable(req.facilities, req.medicines, req.forecasts, req.limits)
    return _DonorPools(
        batch_rem=batch_rem, donor_exportable=donor_exportable, batches_by_med=batches_by_med
    )


def _compute_exportable(
    facilities: list[Facility],
    medicines: list[Medicine],
    forecasts: dict[tuple[str, str], ItemForecast],
    limits: TransferLimits,
) -> dict[tuple[str, str], int]:
    """Compute surplus units above lead-time demand plus safety stock per donor pair."""
    exportable_map: dict[tuple[str, str], int] = {}
    for fac in facilities:
        for med in medicines:
            fc = forecasts.get((fac.id, med.id))
            if fc is None or fc.usable_stock <= 0:
                continue
            reserve = math.ceil(
                med.lead_time_days * fc.average_daily_demand
                + limits.safety_z * fc.demand_std * math.sqrt(med.lead_time_days)
            )
            surplus = max(0, fc.usable_stock - reserve)
            if surplus > 0:
                exportable_map[(fac.id, med.id)] = surplus
    return exportable_map


def _build_receiver_heap(
    forecasts: dict[tuple[str, str], ItemForecast],
    inbound_qty: dict[tuple[str, str], int],
    limits: TransferLimits,
) -> list[tuple[float, int, str, str, int]]:
    """Build a min-heap of at-risk pairs ordered by shortest days to stockout."""
    heap: list[tuple[float, int, str, str, int]] = []
    seq = 0
    for (fac_id, med_id), fc in forecasts.items():
        if fc.days_to_stockout is None or fc.days_to_stockout > limits.medium_days:
            continue
        if fc.average_daily_demand <= limits.demand_epsilon:
            continue
        needed = math.ceil(limits.cover_days * fc.average_daily_demand) - (
            fc.usable_stock + inbound_qty.get((fac_id, med_id), 0)
        )
        if needed > 0:
            seq += 1
            heapq.heappush(heap, (fc.days_to_stockout, seq, fac_id, med_id, needed))
    return heap


def _pick_best_batch(
    receiver_fac: Facility, receiver_fc: ItemForecast, remaining_need: int, ctx: _MatchCtx
) -> _MatchCandidate | None:
    """Select the highest-scoring eligible donor batch for one trip."""
    best: _MatchCandidate | None = None
    best_key: tuple[float, float] | None = None
    for batch in ctx.pools.batches_by_med.get(receiver_fc.medicine_id, []):
        cand = _evaluate_batch((batch, receiver_fac), receiver_fc, remaining_need, ctx)
        if cand is None:
            continue
        rank_key = (cand.score, -cand.dist_km)
        if best_key is None or rank_key > best_key:
            best_key = rank_key
            best = cand
    return best


def _evaluate_batch(
    sites: tuple[StockBatch, Facility],
    receiver_fc: ItemForecast,
    remaining_need: int,
    ctx: _MatchCtx,
) -> _MatchCandidate | None:
    """Validate pool, distance, and rejection rules for one donor batch."""
    batch, receiver_fac = sites
    if batch.facility_id == receiver_fac.id:
        return None
    donor_fac = ctx.fac_map[batch.facility_id]
    if not cold_chain_transfer_allowed(donor_fac, receiver_fac, ctx.med_map.get(batch.medicine_id)):
        return None
    avail_batch = ctx.pools.batch_rem.get(batch.id, 0)
    avail_donor = ctx.pools.donor_exportable.get((batch.facility_id, batch.medicine_id), 0)
    if avail_batch <= 0 or avail_donor <= 0:
        return None
    if lane_key(batch.medicine_id, batch.facility_id, receiver_fac.id) in ctx.rejected_pairs:
        return None
    dist_km = haversine_km(ctx.fac_map[batch.facility_id], receiver_fac, ctx.limits.earth_radius_km)
    if dist_km > ctx.limits.max_distance_km or receiver_fc.stockout_date is None:
        return None
    return _build_timed_candidate(
        batch, receiver_fc, (remaining_need, avail_batch, avail_donor), (dist_km, ctx)
    )


def _build_timed_candidate(
    batch: StockBatch,
    receiver_fc: ItemForecast,
    caps: tuple[int, int, int],
    env: tuple[float, _MatchCtx],
) -> _MatchCandidate | None:
    """Check arrival deadline, shelf-life usability, and compute match score."""
    remaining_need, avail_batch, avail_donor = caps
    dist_km, ctx = env
    as_of = ctx.clock.today()
    hours = estimate_transit_hours(dist_km, ctx.limits)
    arrival_date = (ctx.clock.now() + timedelta(hours=hours)).date()
    is_emergency = receiver_fc.usable_stock == 0 and arrival_date == as_of
    if not is_emergency and (
        receiver_fc.stockout_date is None or arrival_date >= receiver_fc.stockout_date
    ):
        return None
    cap = min(remaining_need, avail_batch, avail_donor, ctx.limits.vehicle_capacity)
    qty = usable_transfer_quantity(batch, arrival_date, receiver_fc.average_daily_demand, cap)
    if qty <= 0:
        return None
    score_in = ScoreInput(
        receiver_fc.days_to_stockout or 0.0,
        (batch.expiry_date - as_of).days,
        dist_km,
        qty,
        remaining_need,
    )
    score = score_candidate(score_in, ctx.limits)
    return _MatchCandidate(score, batch, qty, dist_km, hours, arrival_date, is_emergency)
