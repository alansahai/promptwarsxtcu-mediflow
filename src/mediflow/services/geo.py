"""Shared geographic distance and transit-time helpers."""

import math

from mediflow.config import TransferLimits
from mediflow.domain.models import Facility


def haversine_km(origin: Facility, destination: Facility, earth_radius_km: float) -> float:
    """Calculate great-circle distance in kilometres between two facilities.

    Args:
        origin: Sending facility.
        destination: Receiving facility.
        earth_radius_km: Mean Earth radius in kilometres.

    Returns:
        Distance in kilometres.
    """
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
    """Estimate door-to-door transit duration in hours with a configured floor.

    Args:
        distance_km: Great-circle distance in kilometres.
        limits: Transfer speed and minimum transit settings.

    Returns:
        Estimated transit hours.
    """
    return max(limits.min_transit_hours, distance_km / limits.speed_kmh)
