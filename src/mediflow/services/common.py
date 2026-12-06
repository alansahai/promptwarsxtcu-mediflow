"""Shared service utilities reused across redistribution and procurement."""

from collections import defaultdict
from datetime import date

from mediflow.domain.models import InboundOrder


def active_inbound_by_pair(inbound: list[InboundOrder], as_of: date) -> dict[tuple[str, str], int]:
    """Sum inbound quantities expected on or after `as_of` per (facility, medicine)."""
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for order in inbound:
        if order.eta >= as_of:
            totals[(order.facility_id, order.medicine_id)] += order.quantity
    return totals
