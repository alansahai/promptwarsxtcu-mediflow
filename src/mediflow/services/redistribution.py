"""Priority-queue greedy redistribution matching across the regional network.

Complexity:
    Receiver urgency ordering uses a min-heap (O(R log R)), donor batches are
    sorted once per medicine by expiry date (O(B log B)), and matching scans
    only donor batches of the same medicine with remaining surplus.
"""

import heapq
import math
from collections import defaultdict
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
    TransferStatus,
)
from mediflow.services.geo import estimate_transit_hours, haversine_km


def propose_transfers(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[StockBatch],
    forecasts: dict[tuple[str, str], ItemForecast],
    inbound: list[InboundOrder],
    rejected_pairs: set[str],
    clock: Clock,
    limits: TransferLimits,
) -> list[TransferProposal]:
    """Match surplus donor batches to shortage facilities under safety and transit rules.

    Args:
        facilities: All network facilities.
        medicines: Medicine catalogue.
        batches: All stock batches on hand.
        forecasts: Precomputed forecasts for all pairs.
        inbound: Existing in-transit purchase orders and approved transfers.
        rejected_pairs: Pair keys previously rejected by an authorised reviewer.
        clock: Simulation clock used for arrival calculations and timestamps.
        limits: Distance, speed, capacity, safety, and scoring constants.

    Returns:
        Pending transfer proposals ordered by descending match score.
    """
    as_of = clock.today()
    fac_map = {fac.id: fac for fac in facilities}
    med_map = {med.id: med for med in medicines}
    inbound_qty = _index_inbound(inbound, as_of)

    batch_rem, donor_exportable, donor_batches_by_med = _build_donor_pools(
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        forecasts=forecasts,
        as_of=as_of,
        limits=limits,
    )

    heap = _build_receiver_heap(forecasts, inbound_qty, limits)
    proposals: list[TransferProposal] = []

    while heap:
        _, _, receiver_id, medicine_id, needed_qty = heapq.heappop(heap)
        receiver_fc = forecasts[(receiver_id, medicine_id)]
        receiver_fac = fac_map[receiver_id]
        med = med_map[medicine_id]
        remaining_need = needed_qty
        trips = 0

        while remaining_need > 0 and trips < limits.max_trips:
            best = _pick_best_batch(
                receiver_fac=receiver_fac,
                receiver_fc=receiver_fc,
                remaining_need=remaining_need,
                donor_batches=donor_batches_by_med.get(medicine_id, []),
                batch_rem=batch_rem,
                donor_exportable=donor_exportable,
                fac_map=fac_map,
                rejected_pairs=rejected_pairs,
                clock=clock,
                limits=limits,
            )
            if best is None:
                break
            score, batch, qty, dist_km, hours, arrival_date, is_emergency = best
            trips += 1
            batch_rem[batch.id] -= qty
            donor_exportable[(batch.facility_id, medicine_id)] -= qty
            remaining_need -= qty

            proposals.append(
                _make_proposal(
                    medicine=med,
                    batch=batch,
                    receiver_id=receiver_id,
                    qty=qty,
                    dist_km=dist_km,
                    hours=hours,
                    arrival_date=arrival_date,
                    score=score,
                    trip_idx=trips,
                    receiver_fc=receiver_fc,
                    clock=clock,
                    is_emergency=is_emergency,
                )
            )

    return sorted(proposals, key=lambda item: (-item.score, item.id))


def _index_inbound(inbound: list[InboundOrder], as_of: date) -> dict[tuple[str, str], int]:
    """Sum active inbound quantities per (facility_id, medicine_id)."""
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for order in inbound:
        if order.eta >= as_of:
            totals[(order.facility_id, order.medicine_id)] += order.quantity
    return totals


def _build_donor_pools(
    facilities: list[Facility],
    medicines: list[Medicine],
    batches: list[StockBatch],
    forecasts: dict[tuple[str, str], ItemForecast],
    as_of: date,
    limits: TransferLimits,
) -> tuple[
    dict[str, int],
    dict[tuple[str, str], int],
    dict[str, list[StockBatch]],
]:
    """Calculate each donor's exportable stock above safety stock + lead-time demand."""
    med_map = {med.id: med for med in medicines}
    batch_rem: dict[str, int] = {}
    donor_batches_by_med: dict[str, list[StockBatch]] = defaultdict(list)
    for batch in batches:
        if batch.quantity > 0 and batch.expiry_date >= as_of:
            batch_rem[batch.id] = batch.quantity
            donor_batches_by_med[batch.medicine_id].append(batch)

    for med_id in donor_batches_by_med:
        donor_batches_by_med[med_id].sort(key=lambda b: (b.expiry_date, b.id))

    donor_exportable: dict[tuple[str, str], int] = {}
    for fac in facilities:
        for med in medicines:
            fc = forecasts.get((fac.id, med.id))
            if fc is None or fc.usable_stock <= 0:
                continue
            lead_demand = med_map[med.id].lead_time_days * fc.average_daily_demand
            safety = limits.safety_z * fc.demand_std * math.sqrt(med_map[med.id].lead_time_days)
            reserve = math.ceil(lead_demand + safety)
            exportable = max(0, fc.usable_stock - reserve)
            if exportable > 0:
                donor_exportable[(fac.id, med.id)] = exportable

    return batch_rem, donor_exportable, donor_batches_by_med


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
        target_units = math.ceil(limits.cover_days * fc.average_daily_demand)
        already_covered = fc.usable_stock + inbound_qty.get((fac_id, med_id), 0)
        needed = target_units - already_covered
        if needed <= 0:
            continue
        seq += 1
        heapq.heappush(heap, (fc.days_to_stockout, seq, fac_id, med_id, needed))
    return heap


def _pick_best_batch(
    receiver_fac: Facility,
    receiver_fc: ItemForecast,
    remaining_need: int,
    donor_batches: list[StockBatch],
    batch_rem: dict[str, int],
    donor_exportable: dict[tuple[str, str], int],
    fac_map: dict[str, Facility],
    rejected_pairs: set[str],
    clock: Clock,
    limits: TransferLimits,
) -> tuple[float, StockBatch, int, float, float, date, bool] | None:
    """Select the highest-scoring eligible donor batch for one trip."""
    as_of = clock.today()
    best_rank: tuple[float, float, date, str] | None = None
    best_result: tuple[float, StockBatch, int, float, float, date, bool] | None = None

    for batch in donor_batches:
        if batch.facility_id == receiver_fac.id:
            continue
        available_batch = batch_rem.get(batch.id, 0)
        available_donor = donor_exportable.get((batch.facility_id, batch.medicine_id), 0)
        if available_batch <= 0 or available_donor <= 0:
            continue

        pair_key = _pair_key(batch.medicine_id, batch.facility_id, receiver_fac.id)
        if pair_key in rejected_pairs:
            continue

        donor_fac = fac_map[batch.facility_id]
        dist_km = haversine_km(donor_fac, receiver_fac, limits.earth_radius_km)
        if dist_km > limits.max_distance_km:
            continue

        hours = estimate_transit_hours(dist_km, limits)
        arrival_date = (clock.now() + timedelta(hours=hours)).date()
        if receiver_fc.stockout_date is None:
            continue
        is_emergency = receiver_fc.usable_stock == 0 and arrival_date == as_of
        if not is_emergency and arrival_date >= receiver_fc.stockout_date:
            continue

        qty = _usable_transfer_quantity(
            batch=batch,
            arrival_date=arrival_date,
            receiver_demand=receiver_fc.average_daily_demand,
            max_candidates=min(
                remaining_need, available_batch, available_donor, limits.vehicle_capacity
            ),
        )
        if qty <= 0:
            continue

        score = _score_candidate(
            days_to_stockout=receiver_fc.days_to_stockout or 0.0,
            days_to_expiry=(batch.expiry_date - as_of).days,
            distance_km=dist_km,
            qty=qty,
            needed_qty=remaining_need,
            limits=limits,
        )
        rank = (score, -dist_km, batch.expiry_date, batch.id)
        if best_rank is None or (score, -dist_km) > (best_rank[0], best_rank[1]):
            best_rank = rank
            best_result = (score, batch, qty, dist_km, hours, arrival_date, is_emergency)

    return best_result


def _usable_transfer_quantity(
    batch: StockBatch,
    arrival_date: date,
    receiver_demand: float,
    max_candidates: int,
) -> int:
    """Cap transfer quantity so remaining shelf life exceeds time to consume at destination."""
    if max_candidates <= 0 or batch.expiry_date <= arrival_date:
        return 0
    shelf_days_at_arrival = (batch.expiry_date - arrival_date).days
    # Must have remaining shelf life > transit + destination days-to-consume:
    # strictly greater than ceil(qty / receiver_demand) at arrival.
    max_consumable = math.floor((shelf_days_at_arrival - 1e-9) * receiver_demand)
    if max_consumable <= 0:
        return 0
    qty = min(max_candidates, max_consumable)
    while qty > 0 and math.ceil(qty / receiver_demand) >= shelf_days_at_arrival:
        qty -= 1
    return qty


def _score_candidate(
    days_to_stockout: float,
    days_to_expiry: int,
    distance_km: float,
    qty: int,
    needed_qty: int,
    limits: TransferLimits,
) -> float:
    """Compute weighted 0-100 transfer priority score."""
    urgency = max(0.0, 1.0 - days_to_stockout / limits.medium_days)
    expiry = max(
        0.0,
        1.0 - min(days_to_expiry, limits.expiry_horizon_days) / limits.expiry_horizon_days,
    )
    proximity = max(0.0, 1.0 - distance_km / limits.max_distance_km)
    fill = min(1.0, qty / max(1, needed_qty))
    raw = (
        limits.w_urgency * urgency
        + limits.w_expiry * expiry
        + limits.w_proximity * proximity
        + limits.w_fill * fill
    )
    return round(100.0 * raw, 2)


def _pair_key(medicine_id: str, donor_id: str, receiver_id: str) -> str:
    """Build deterministic lane key used to suppress re-proposal after rejection."""
    return f"{medicine_id}:{donor_id}->{receiver_id}"


def _make_proposal(
    medicine: Medicine,
    batch: StockBatch,
    receiver_id: str,
    qty: int,
    dist_km: float,
    hours: float,
    arrival_date: date,
    score: float,
    trip_idx: int,
    receiver_fc: ItemForecast,
    clock: Clock,
    is_emergency: bool = False,
) -> TransferProposal:
    """Assemble a validated TransferProposal domain object."""
    med_slug = medicine.id.removeprefix("MED-")
    donor_slug = batch.facility_id.removeprefix("FAC-")
    recv_slug = receiver_id.removeprefix("FAC-")
    lot_slug = batch.id.split("-")[-1]
    prop_id = f"PROP-{med_slug}-{donor_slug}-{recv_slug}-{lot_slug}-{trip_idx}".upper()
    days_left = receiver_fc.days_to_stockout
    if is_emergency:
        rationale = (
            f"[EMERGENCY] Same-day transfer: move {qty} units of {medicine.name} from "
            f"{batch.facility_id} (lot {batch.batch_number}, exp {batch.expiry_date.isoformat()}) "
            f"to {receiver_id} ({dist_km:.1f} km, {hours:.1f}h transit) while usable stock is 0."
        )
    elif days_left is not None:
        rationale = (
            f"Move {qty} units of {medicine.name} from {batch.facility_id} "
            f"(lot {batch.batch_number}, exp {batch.expiry_date.isoformat()}) to {receiver_id} "
            f"({dist_km:.1f} km, {hours:.1f}h transit) before stockout in {days_left:.1f}d."
        )
    else:
        rationale = f"Move {qty} units from {batch.facility_id} to {receiver_id}."
    return TransferProposal(
        id=prop_id,
        medicine_id=medicine.id,
        donor_facility_id=batch.facility_id,
        receiver_facility_id=receiver_id,
        batch_id=batch.id,
        batch_number=batch.batch_number,
        quantity=qty,
        distance_km=round(dist_km, 2),
        transit_hours=round(hours, 2),
        arrival_date=arrival_date,
        expiry_date=batch.expiry_date,
        score=score,
        status=TransferStatus.PENDING_APPROVAL,
        rationale=rationale,
        pair_key=_pair_key(medicine.id, batch.facility_id, receiver_id),
        created_at=clock.now(),
        audits=[],
        is_emergency=is_emergency,
    )
