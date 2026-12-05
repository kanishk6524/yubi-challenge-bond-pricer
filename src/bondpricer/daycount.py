"""Day-count conventions.

All year fractions are returned as ``Decimal`` so that the reference engine never
mixes binary floating point into accrual arithmetic.

Supported conventions (canonical names, case-insensitive):

==================  =====================================================================
``ACT/360``         actual days / 360                                 (ISDA 2006 4.16(e))
``ACT/365F``        actual days / 365                                 (ISDA 2006 4.16(d))
``ACT/ACT ISDA``    days in leap years / 366 + days in non-leap / 365 (ISDA 2006 4.16(b))
``ACT/ACT ICMA``    days / (frequency * days in reference period)     (ICMA Rule 251)
``30/360 US``       SIA 30/360 with February end-of-month rules
``30/360 BOND``     ISDA 2006 4.16(f) "Bond Basis" (no February rule)
``30E/360``         ISDA 2006 4.16(g) "Eurobond Basis"
==================  =====================================================================

Bare ``ACT/ACT`` and ``30/360`` are deliberately rejected: each names several
conventions that give different answers, and guessing would silently misprice.
"""

from __future__ import annotations

import calendar
from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal
from typing import Final

from .errors import UnsupportedConventionError, ValidationError

_D360: Final = Decimal(360)
_D365: Final = Decimal(365)
_D366: Final = Decimal(366)


def _check_order(start: date, end: date) -> None:
    if end < start:
        raise ValidationError(f"day-count period ends before it starts: {start} > {end}")


def _is_last_day_of_feb(d: date) -> bool:
    return d.month == 2 and d.day == calendar.monthrange(d.year, 2)[1]


class DayCount(ABC):
    """A day-count convention: maps a date interval to a year fraction."""

    name: str = ""
    #: True when the fraction depends on the coupon reference period (ICMA).
    needs_reference_period: bool = False

    @abstractmethod
    def day_count(self, start: date, end: date) -> int:
        """Number of days in the interval as counted by this convention."""

    @abstractmethod
    def year_fraction(
        self,
        start: date,
        end: date,
        ref_start: date | None = None,
        ref_end: date | None = None,
        frequency: int | None = None,
    ) -> Decimal:
        """Year fraction of ``[start, end]``. ``ref_*``/``frequency`` only matter for ICMA."""

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return f"DayCount({self.name!r})"


class Actual360(DayCount):
    name = "ACT/360"

    def day_count(self, start: date, end: date) -> int:
        _check_order(start, end)
        return (end - start).days

    def year_fraction(self, start, end, ref_start=None, ref_end=None, frequency=None) -> Decimal:
        return Decimal(self.day_count(start, end)) / _D360


class Actual365Fixed(DayCount):
    name = "ACT/365F"

    def day_count(self, start: date, end: date) -> int:
        _check_order(start, end)
        return (end - start).days

    def year_fraction(self, start, end, ref_start=None, ref_end=None, frequency=None) -> Decimal:
        return Decimal(self.day_count(start, end)) / _D365


class ActualActualISDA(DayCount):
    name = "ACT/ACT ISDA"

    def day_count(self, start: date, end: date) -> int:
        _check_order(start, end)
        return (end - start).days

    def year_fraction(self, start, end, ref_start=None, ref_end=None, frequency=None) -> Decimal:
        _check_order(start, end)
        if start == end:
            return Decimal(0)
        total = Decimal(0)
        cursor = start
        while cursor < end:
            year_end = date(cursor.year + 1, 1, 1)
            segment_end = min(year_end, end)
            basis = _D366 if calendar.isleap(cursor.year) else _D365
            total += Decimal((segment_end - cursor).days) / basis
            cursor = segment_end
        return total


class ActualActualICMA(DayCount):
    """ICMA Rule 251. The caller must split intervals that span several reference
    periods (see :func:`bondpricer.schedule.accrual_year_fraction`)."""

    name = "ACT/ACT ICMA"
    needs_reference_period = True

    def day_count(self, start: date, end: date) -> int:
        _check_order(start, end)
        return (end - start).days

    def year_fraction(self, start, end, ref_start=None, ref_end=None, frequency=None) -> Decimal:
        _check_order(start, end)
        if ref_start is None or ref_end is None or frequency is None:
            raise ValidationError("ACT/ACT ICMA needs a reference period and a coupon frequency")
        if not (ref_start <= start <= end <= ref_end):
            raise ValidationError(
                f"ACT/ACT ICMA interval {start}..{end} is not inside reference period "
                f"{ref_start}..{ref_end}; split it at coupon dates first"
            )
        ref_days = (ref_end - ref_start).days
        if ref_days <= 0:
            raise ValidationError("ACT/ACT ICMA reference period has no length")
        return Decimal((end - start).days) / (Decimal(frequency) * Decimal(ref_days))


class _Thirty360Base(DayCount):
    @abstractmethod
    def _adjusted_days(self, d1: int, d2: int, start: date, end: date) -> tuple[int, int]:
        """Apply the variant's day-of-month adjustments to (D1, D2)."""

    def day_count(self, start: date, end: date) -> int:
        _check_order(start, end)
        d1, d2 = self._adjusted_days(start.day, end.day, start, end)
        return 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)

    def year_fraction(self, start, end, ref_start=None, ref_end=None, frequency=None) -> Decimal:
        return Decimal(self.day_count(start, end)) / _D360


class Thirty360US(_Thirty360Base):
    """SIA 30/360 (a.k.a. 30/360 US) including the February end-of-month rules."""

    name = "30/360 US"

    def _adjusted_days(self, d1, d2, start, end):
        if _is_last_day_of_feb(start) and _is_last_day_of_feb(end):
            d2 = 30
        if _is_last_day_of_feb(start):
            d1 = 30
        if d2 == 31 and d1 >= 30:
            d2 = 30
        if d1 == 31:
            d1 = 30
        return d1, d2


class Thirty360Bond(_Thirty360Base):
    """ISDA 2006 Section 4.16(f) "30/360, 360/360, Bond Basis"."""

    name = "30/360 BOND"

    def _adjusted_days(self, d1, d2, start, end):
        d1 = min(d1, 30)
        if d2 == 31 and d1 > 29:
            d2 = 30
        return d1, d2


class Thirty360E(_Thirty360Base):
    """ISDA 2006 Section 4.16(g) "30E/360, Eurobond Basis"."""

    name = "30E/360"

    def _adjusted_days(self, d1, d2, start, end):
        return min(d1, 30), min(d2, 30)


_REGISTRY: dict[str, DayCount] = {
    dc.name: dc
    for dc in (
        Actual360(),
        Actual365Fixed(),
        ActualActualISDA(),
        ActualActualICMA(),
        Thirty360US(),
        Thirty360Bond(),
        Thirty360E(),
    )
}

_ALIASES: dict[str, str] = {
    "ACT/365 FIXED": "ACT/365F",
    "ACTUAL/360": "ACT/360",
    "ACT/ACT ISMA": "ACT/ACT ICMA",
    "30/360 BOND BASIS": "30/360 BOND",
    "30/360 SIA": "30/360 US",
    "30E/360 EUROBOND": "30E/360",
}

_AMBIGUOUS: dict[str, str] = {
    "ACT/ACT": "use 'ACT/ACT ICMA' or 'ACT/ACT ISDA'",
    "ACTUAL/ACTUAL": "use 'ACT/ACT ICMA' or 'ACT/ACT ISDA'",
    "30/360": "use '30/360 US', '30/360 BOND' or '30E/360'",
    "ACT/365": "use 'ACT/365F' (ACT/365 is ambiguous with ACT/ACT in some markets)",
}


def supported_day_counts() -> list[str]:
    return sorted(_REGISTRY)


def get_day_count(name: str) -> DayCount:
    """Resolve a convention name. Raises ``UnsupportedConventionError`` on unknown or
    ambiguous names."""
    if not isinstance(name, str):
        raise UnsupportedConventionError(f"day-count must be a string, got {type(name).__name__}")
    key = " ".join(name.strip().upper().split())
    key = _ALIASES.get(key, key)
    if key in _AMBIGUOUS:
        raise UnsupportedConventionError(
            f"day-count {name!r} is ambiguous: {_AMBIGUOUS[key]}", field="day_count"
        )
    try:
        return _REGISTRY[key]
    except KeyError:
        raise UnsupportedConventionError(
            f"unsupported day-count {name!r}; supported: {', '.join(supported_day_counts())}",
            field="day_count",
        ) from None
