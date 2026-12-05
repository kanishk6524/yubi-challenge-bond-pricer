"""Coupon schedule and cash-flow plan generation.

Method
------
The coupon grid is generated *backward from maturity* in steps of ``12/frequency``
months. Every grid date is computed directly from maturity (``maturity - k*step``
months), never by repeatedly stepping from the previous date, so a 31st-of-month
maturity cannot drift to the 30th or 28th after passing through a short month.

If the issue date is not on the grid, the first period is irregular:

* ``SHORT_FRONT``: first coupon on the first grid date after issue (short stub);
* ``LONG_FRONT``: first coupon on the second grid date after issue (long stub).

The plan for a given settlement date contains, per 100 of face value:

* the accrued interest (negative inside an ex-coupon period);
* every future cash flow (coupon + principal), ordered by date, with its
  discount exponent measured in coupon periods: ``t = w + n`` where ``w`` is the
  fraction of the current quasi-coupon period still to run and ``n`` the number of
  whole grid periods between the next grid date and the payment date.

Accrual and entitlement use unadjusted dates; payment dates are adjusted with
the bond's business-day convention for reporting (standard street convention).
"""

from __future__ import annotations

import calendar as _cal
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from functools import lru_cache
from typing import NamedTuple

from .bond import FixedRateBond, StubType
from .calendars import WEEKENDS_ONLY, BusinessCalendar
from .daycount import DayCount
from .errors import SettlementError

_HUNDRED = Decimal(100)


_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(year: int, month: int) -> int:
    # Profiling showed calendar.monthrange (which also computes a weekday) was the
    # single largest cost of schedule generation; this is the same rule, cheaper.
    if month == 2 and _cal.isleap(year):
        return 29
    return _MONTH_DAYS[month - 1]


def shift_months(anchor: date, months_back: int, end_of_month: bool) -> date:
    """``anchor`` moved back ``months_back`` months.

    With ``end_of_month`` and a month-end anchor, the result is a month-end;
    otherwise the anchor's day is kept and clamped to the target month's length.
    """
    total = anchor.year * 12 + (anchor.month - 1) - months_back
    year, month0 = divmod(total, 12)
    month = month0 + 1
    last = days_in_month(year, month)
    if end_of_month and anchor.day == days_in_month(anchor.year, anchor.month):
        return date(year, month, last)
    return date(year, month, min(anchor.day, last))


class CouponGrid:
    """Regular (quasi-)coupon dates indexed backward from maturity: ``grid(0)`` is
    maturity, ``grid(1)`` one period earlier, and so on."""

    __slots__ = ("maturity", "step", "eom")

    def __init__(self, maturity: date, months_per_period: int, end_of_month: bool) -> None:
        self.maturity = maturity
        self.step = months_per_period
        self.eom = end_of_month

    def __call__(self, k: int) -> date:
        return shift_months(self.maturity, k * self.step, self.eom)

    def index_on_or_before(self, d: date) -> int:
        """Smallest ``k >= 0`` with ``grid(k) <= d``; requires ``d < maturity`` or equal."""
        months = (self.maturity.year - d.year) * 12 + (self.maturity.month - d.month)
        k = max(months // self.step, 0)
        while self(k) > d:
            k += 1
        while k > 0 and self(k - 1) <= d:
            k -= 1
        return k


def accrual_year_fraction(day_count: DayCount, start: date, end: date, grid: CouponGrid, frequency: int) -> Decimal:
    """Year fraction of ``[start, end]`` under ``day_count``.

    ACT/ACT ICMA is evaluated quasi-period by quasi-period (ICMA Rule 251), which is
    what makes stub and long-coupon accruals correct. Other conventions do not
    depend on the reference period and are evaluated on the whole interval.
    """
    if start == end:
        return Decimal(0)
    if not day_count.needs_reference_period:
        return day_count.year_fraction(start, end)
    total = Decimal(0)
    k = grid.index_on_or_before(start)
    cursor = start
    while cursor < end:
        ref_start, ref_end = grid(k), grid(k - 1)
        piece_end = min(ref_end, end)
        total += day_count.year_fraction(cursor, piece_end, ref_start, ref_end, frequency)
        cursor = piece_end
        k -= 1
    return total


class CashFlow(NamedTuple):
    """One future payment. A NamedTuple (immutable, ~3x cheaper to build than a
    frozen dataclass), since a 100k-bond batch creates millions of them."""

    accrual_start: date
    accrual_end: date  # unadjusted coupon date
    payment_date: date  # business-day adjusted
    coupon: Decimal  # per 100 face
    principal: Decimal  # per 100 face
    fraction: Decimal  # w: share of the current quasi-coupon period still to run, in [0, 1]
    whole_periods: int  # n: whole grid periods between the next grid date and this payment

    @property
    def amount(self) -> Decimal:
        return self.coupon + self.principal

    @property
    def periods(self) -> Decimal:
        """Discount exponent t = w + n in coupon periods. ``w`` and ``n`` are stored
        separately so that no caller ever has to recover an integer from a rounded
        Decimal (see docs/AI_AUDIT_LOG.md, entry 1)."""
        return self.fraction + self.whole_periods


@dataclass(frozen=True)
class CashFlowPlan:
    bond_id: str
    settlement: date
    frequency: int
    accrued: Decimal  # per 100 face, negative when ex-coupon
    accrual_period_start: date
    accrual_period_end: date
    ex_coupon: bool
    flows: tuple[CashFlow, ...]

    @property
    def amounts(self) -> tuple[Decimal, ...]:
        return tuple(cf.amount for cf in self.flows)

    @property
    def periods(self) -> tuple[Decimal, ...]:
        return tuple(cf.periods for cf in self.flows)


def _first_coupon_index(bond: FixedRateBond, grid: CouponGrid) -> int:
    """Grid index of the bond's first coupon date (see module docstring for stubs)."""
    k_issue = grid.index_on_or_before(bond.issue_date)
    first = k_issue - 1  # first grid date strictly after issue
    if bond.stub is StubType.LONG_FRONT and grid(k_issue) != bond.issue_date and first >= 1:
        first -= 1
    return first


def coupon_periods(bond: FixedRateBond, grid: CouponGrid | None = None) -> list[tuple[date, date, bool]]:
    """All coupon periods of the bond as ``(start, end, is_regular)``, in date order."""
    grid = grid or CouponGrid(bond.maturity_date, bond.months_per_period, bond.end_of_month)
    first = _first_coupon_index(bond, grid)
    periods = []
    for k in range(first, -1, -1):
        start = bond.issue_date if k == first else grid(k + 1)
        periods.append((start, grid(k), start == grid(k + 1)))
    return periods


@lru_cache(maxsize=65536)
def build_plan(bond: FixedRateBond, settlement: date, calendar: BusinessCalendar = WEEKENDS_ONLY) -> CashFlowPlan:
    """Cash-flow plan of ``bond`` for a trade settling on ``settlement``.

    Pure function of its (immutable, hashable) arguments, hence safely memoised.
    """
    with localcontext() as ctx:
        ctx.prec = 34
        return _build_plan(bond, settlement, calendar)


def _build_plan(bond: FixedRateBond, settlement: date, calendar: BusinessCalendar) -> CashFlowPlan:
    if settlement < bond.issue_date:
        raise SettlementError(f"settlement {settlement} is before issue date {bond.issue_date}", field="settlement")
    if settlement >= bond.maturity_date:
        raise SettlementError(
            f"settlement {settlement} is on or after maturity {bond.maturity_date}: no cash flows remain",
            field="settlement",
        )
    f = bond.frequency
    dc = bond.day_count
    grid = CouponGrid(bond.maturity_date, bond.months_per_period, bond.end_of_month)
    rate = bond.coupon_rate
    regular_coupon = _HUNDRED * rate / Decimal(f)

    # Quasi-coupon period containing settlement, and the remaining fraction w of it.
    k_prev = grid.index_on_or_before(settlement)
    q_prev, q_next = grid(k_prev), grid(k_prev - 1)
    denom = dc.day_count(q_prev, q_next)
    w = Decimal(dc.day_count(settlement, q_next)) / Decimal(denom)
    w = min(max(w, Decimal(0)), Decimal(1))  # 30/360 day clamping can stray outside [0,1]

    flows: list[CashFlow] = []
    accrued = Decimal(0)
    acc_start = acc_end = settlement
    ex_coupon = False
    first = _first_coupon_index(bond, grid)
    # Only periods ending after settlement matter: grid(k) > settlement <=> k <= k_prev - 1.
    top = min(first, k_prev - 1)
    dates = [grid(k) for k in range(top + 2)]  # each grid date computed exactly once
    adjust, bdc = calendar.adjust, bond.business_day_convention
    zero = Decimal(0)
    for k in range(top, -1, -1):
        end = dates[k]
        start = bond.issue_date if k == first else dates[k + 1]
        if start == dates[k + 1]:
            coupon = regular_coupon
        else:
            coupon = _HUNDRED * rate * accrual_year_fraction(dc, start, end, grid, f)
        principal = bond.redemption if k == 0 else zero
        if start <= settlement:  # the period in which settlement falls
            acc_start, acc_end = start, end
            ex_date = end - timedelta(days=bond.ex_coupon_days)
            if bond.ex_coupon_days > 0 and settlement >= ex_date:
                ex_coupon = True
                accrued = -_HUNDRED * rate * accrual_year_fraction(dc, settlement, end, grid, f)
                coupon = zero  # paid to the seller
            else:
                accrued = _HUNDRED * rate * accrual_year_fraction(dc, start, settlement, grid, f)
        if not coupon and not principal:
            continue
        flows.append(CashFlow(start, end, adjust(end, bdc), coupon, principal, w, (k_prev - 1) - k))
    return CashFlowPlan(
        bond_id=bond.bond_id,
        settlement=settlement,
        frequency=f,
        accrued=accrued,
        accrual_period_start=acc_start,
        accrual_period_end=acc_end,
        ex_coupon=ex_coupon,
        flows=tuple(flows),
    )
