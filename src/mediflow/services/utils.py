"""Shared geographic distance, transit-time, and active-inbound service helpers."""

import math
from collections import defaultdict
from datetime import date

from mediflow.config import TransferLimits
from mediflow.domain.models import Facility, InboundOrder, Medicine

__all__ = [
    "active_inbound_by_pair",
    "cold_chain_transfer_allowed",
    "estimate_transit_hours",
    "haversine_km",
    "transit_days_between",
]


def haversine_km(origin: Facility, destination: Facility, earth_radius_km: float) -> float:
    """Calculate great-circle distance in kilometres between two facilities."""
    lat1 = math.radians(origin.latitude)
    lon1 = math.radians(origin.longitude)
    lat2 = math.radians(destination.latitude)
    lon2 = math.radians(destination.longitude)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2.0) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return earth_radius_km * c


def estimate_transit_hours(distance_km: float, limits: TransferLimits) -> float:
    """Estimate door-to-door transit duration in hours with a configured floor."""
    return max(limits.min_transit_hours, distance_km / limits.speed_kmh)


def active_inbound_by_pair(inbound: list[InboundOrder], as_of: date) -> dict[tuple[str, str], int]:
    """Sum inbound quantities expected on or after `as_of` per (facility, medicine)."""
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for order in inbound:
        if order.eta >= as_of:
            totals[(order.facility_id, order.medicine_id)] += order.quantity
    return totals


def transit_days_between(
    origin: Facility,
    destination: Facility,
    limits: TransferLimits,
    hours_per_day: float = 24.0,
) -> tuple[float, float]:
    """Return `(distance_km, transit_days)` between two facilities."""
    distance_km = haversine_km(origin, destination, limits.earth_radius_km)
    transit_hours = estimate_transit_hours(distance_km, limits)
    return distance_km, transit_hours / hours_per_day


def cold_chain_transfer_allowed(
    donor: Facility, receiver: Facility, medicine: Medicine | None
) -> bool:
    """Return True unless a cold-chain medicine involves a non-capable facility."""
    if medicine is None or not medicine.cold_chain_required:
        return True
    return donor.cold_chain_capable and receiver.cold_chain_capable
