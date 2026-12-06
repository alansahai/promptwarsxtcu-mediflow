"""Injectable clocks so forecasts and audits stay reproducible in tests."""

from datetime import UTC, date, datetime, time
from typing import Protocol


class Clock(Protocol):
    """Source of 'today' for forecasting, expiry, and audit timestamps."""

    def today(self) -> date:
        """Return the current simulation date."""

    def now(self) -> datetime:
        """Return the current simulation timestamp in UTC."""


class FixedClock:
    """Clock frozen on one calendar day.

    The demo uses a fixed date so 'about four days of cover' does not drift
    as the wall clock moves. Tests pass their own instance.

    Args:
        as_of: The date treated as today.
        hour: Departure hour used when turning transit hours into a date.
    """

    def __init__(self, as_of: date, hour: int) -> None:
        """Initialise a clock frozen on `as_of` at `hour` UTC."""
        if not 0 <= hour <= 23:
            raise ValueError("Departure hour must be between 0 and 23.")
        self._as_of = as_of
        self._hour = hour

    def today(self) -> date:
        """Return the frozen simulation date."""
        return self._as_of

    def now(self) -> datetime:
        """Return the frozen date at the configured departure hour, UTC."""
        return datetime.combine(self._as_of, time(self._hour, 0), tzinfo=UTC)

    @property
    def hour(self) -> int:
        """Hour of day used as the transfer departure time."""
        return self._hour
