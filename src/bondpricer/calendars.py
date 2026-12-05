"""Business-day calendars and adjustment conventions.

A calendar is a weekend rule plus an explicit holiday set supplied as data
(``sample_data/holidays.csv`` or the API). The engine ships no hard-coded holiday
tables: holidays are market data, and inventing them would be fabrication.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum

from .errors import UnsupportedConventionError


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"
    MODIFIED_PRECEDING = "MODIFIED_PRECEDING"

    @classmethod
    def parse(cls, value: str | "BusinessDayConvention") -> "BusinessDayConvention":
        if isinstance(value, cls):
            return value
        key = str(value).strip().upper().replace(" ", "_")
        try:
            return cls(key)
        except ValueError:
            raise UnsupportedConventionError(
                f"unsupported business-day convention {value!r}; "
                f"supported: {', '.join(m.value for m in cls)}",
                field="business_day_convention",
            ) from None


@dataclass(frozen=True)
class BusinessCalendar:
    """Weekend days (Mon=0 ... Sun=6) plus explicit holidays."""

    holidays: frozenset[date] = field(default_factory=frozenset)
    weekend: frozenset[int] = frozenset({5, 6})

    @classmethod
    def from_holidays(cls, holidays: Iterable[date], weekend: Iterable[int] = (5, 6)) -> "BusinessCalendar":
        return cls(frozenset(holidays), frozenset(weekend))

    def is_business_day(self, d: date) -> bool:
        return d.weekday() not in self.weekend and d not in self.holidays

    def _roll(self, d: date, step: int) -> date:
        # A calendar with 7 weekend days would loop forever; guard against it.
        for _ in range(366):
            if self.is_business_day(d):
                return d
            d += timedelta(days=step)
        raise UnsupportedConventionError("calendar has no business day within a year")

    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention is BusinessDayConvention.UNADJUSTED:
            return d
        if convention is BusinessDayConvention.FOLLOWING:
            return self._roll(d, 1)
        if convention is BusinessDayConvention.PRECEDING:
            return self._roll(d, -1)
        if convention is BusinessDayConvention.MODIFIED_FOLLOWING:
            rolled = self._roll(d, 1)
            return rolled if rolled.month == d.month else self._roll(d, -1)
        if convention is BusinessDayConvention.MODIFIED_PRECEDING:
            rolled = self._roll(d, -1)
            return rolled if rolled.month == d.month else self._roll(d, 1)
        raise UnsupportedConventionError(f"unhandled convention {convention}")  # pragma: no cover

    def add_business_days(self, d: date, n: int) -> date:
        """Move ``n`` >= 0 business days forward (T+n settlement)."""
        if n < 0:
            raise ValueError("n must be non-negative")
        cursor = d
        remaining = n
        while remaining > 0:
            cursor += timedelta(days=1)
            if self.is_business_day(cursor):
                remaining -= 1
        return cursor


WEEKENDS_ONLY = BusinessCalendar()
