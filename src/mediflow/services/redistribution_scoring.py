"""Scoring, shelf-life usability, and proposal construction helpers for redistribution."""

import math
from dataclasses import dataclass
from datetime import date

from mediflow.config import TransferLimits
from mediflow.domain.clock import Clock
from mediflow.domain.models import (
    ItemForecast,
    Medicine,
    StockBatch,
    TransferProposal,
    TransferStatus,
)


@dataclass(frozen=True, slots=True)
class ScoreInput:
    """Normalized metrics needed to score a candidate transfer trip."""

    days_to_stockout: float
    days_to_expiry: int
    distance_km: float
    qty: int
    needed_qty: int


@dataclass(frozen=True, slots=True)
class ProposalDraft:
    """Intermediate matched transfer values ready for TransferProposal construction."""

    medicine: Medicine
    batch: StockBatch
    receiver_id: str
    qty: int
    dist_km: float
    hours: float
    arrival_date: date
    score: float
    trip_idx: int
    receiver_fc: ItemForecast
    is_emergency: bool


def usable_transfer_quantity(
    batch: StockBatch, arrival_date: date, receiver_demand: float, max_candidates: int
) -> int:
    """Cap transfer quantity so remaining shelf life exceeds time to consume at destination."""
    if max_candidates <= 0 or batch.expiry_date <= arrival_date:
        return 0
    shelf_days_at_arrival = (batch.expiry_date - arrival_date).days
    max_consumable = math.floor((shelf_days_at_arrival - 1e-9) * receiver_demand)
    if max_consumable <= 0:
        return 0
    qty = min(max_candidates, max_consumable)
    while qty > 0 and math.ceil(qty / receiver_demand) >= shelf_days_at_arrival:
        qty -= 1
    return qty


def score_candidate(data: ScoreInput, limits: TransferLimits) -> float:
    """Compute weighted 0-100 transfer priority score."""
    urgency = max(0.0, 1.0 - data.days_to_stockout / limits.medium_days)
    expiry = max(
        0.0,
        1.0 - min(data.days_to_expiry, limits.expiry_horizon_days) / limits.expiry_horizon_days,
    )
    proximity = max(0.0, 1.0 - data.distance_km / limits.max_distance_km)
    fill = min(1.0, data.qty / max(1, data.needed_qty))
    raw = (
        limits.w_urgency * urgency
        + limits.w_expiry * expiry
        + limits.w_proximity * proximity
        + limits.w_fill * fill
    )
    return round(100.0 * raw, 2)


def lane_key(medicine_id: str, donor_id: str, receiver_id: str) -> str:
    """Build deterministic lane key used to suppress re-proposal after rejection."""
    return f"{medicine_id}:{donor_id}->{receiver_id}"


def make_proposal(draft: ProposalDraft, clock: Clock) -> TransferProposal:
    """Assemble a validated TransferProposal domain object from `draft`."""
    batch = draft.batch
    return TransferProposal(
        id=_proposal_id(draft),
        medicine_id=draft.medicine.id,
        donor_facility_id=batch.facility_id,
        receiver_facility_id=draft.receiver_id,
        batch_id=batch.id,
        batch_number=batch.batch_number,
        quantity=draft.qty,
        distance_km=round(draft.dist_km, 2),
        transit_hours=round(draft.hours, 2),
        arrival_date=draft.arrival_date,
        expiry_date=batch.expiry_date,
        score=draft.score,
        status=TransferStatus.PENDING_APPROVAL,
        rationale=_format_rationale(draft),
        pair_key=lane_key(draft.medicine.id, batch.facility_id, draft.receiver_id),
        created_at=clock.now(),
        audits=[],
        is_emergency=draft.is_emergency,
    )


def _proposal_id(draft: ProposalDraft) -> str:
    """Construct a deterministic uppercase proposal identifier."""
    med_slug = draft.medicine.id.removeprefix("MED-")
    donor_slug = draft.batch.facility_id.removeprefix("FAC-")
    recv_slug = draft.receiver_id.removeprefix("FAC-")
    lot_slug = draft.batch.id.split("-")[-1]
    return f"PROP-{med_slug}-{donor_slug}-{recv_slug}-{lot_slug}-{draft.trip_idx}".upper()


def _format_rationale(draft: ProposalDraft) -> str:
    """Compose a concise plain-language transfer rationale."""
    b, med = draft.batch, draft.medicine
    if draft.is_emergency:
        return (
            f"[EMERGENCY] Same-day transfer: move {draft.qty} units of {med.name} from "
            f"{b.facility_id} (lot {b.batch_number}, exp {b.expiry_date.isoformat()}) "
            f"to {draft.receiver_id} ({draft.dist_km:.1f} km, {draft.hours:.1f}h transit) "
            "while usable stock is 0."
        )
    days_left = draft.receiver_fc.days_to_stockout
    if days_left is not None:
        return (
            f"Move {draft.qty} units of {med.name} from {b.facility_id} "
            f"(lot {b.batch_number}, exp {b.expiry_date.isoformat()}) to {draft.receiver_id} "
            f"({draft.dist_km:.1f} km, {draft.hours:.1f}h) before stockout in {days_left:.1f}d."
        )
    return f"Move {draft.qty} units from {b.facility_id} to {draft.receiver_id}."
