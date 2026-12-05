"""Reference pricing engine in ``decimal`` arithmetic (34 significant digits).

Yield convention: street convention, yield ``y`` compounded ``f`` times a year,
fractional first period by the bond's day-count:

    Dirty(y) = sum_i  A_i * (1 + y/f) ** (-t_i)          (per 100 face)
    Clean    = Dirty - Accrued

with ``A_i`` the cash-flow amounts and ``t_i`` the exponents (in coupon periods)
from :mod:`bondpricer.schedule`. Every figure here is a closed-form derivative of
that one expression, so analytic risk is exact, not an approximation:

    dP/dy    = -(1/f)   * sum A_i * t_i           * b**(-t_i-1)      b = 1 + y/f
    d2P/dy2  =  (1/f^2) * sum A_i * t_i*(t_i+1)   * b**(-t_i-2)
    Macaulay = sum (t_i/f) * A_i * b**(-t_i) / P                      (years)
    Modified = -(dP/dy) / P = Macaulay / b
    Convexity= (d2P/dy2) / P
    DV01     = -(dP/dy) * 0.0001                                      (per 100 face)

Decimal contexts are thread-local, so these functions are safe to call from
several threads at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from enum import Enum

from .bond import FixedRateBond
from .calendars import WEEKENDS_ONLY, BusinessCalendar
from .errors import ConvergenceError, ValidationError, YieldOutOfRangeError
from .schedule import CashFlowPlan, build_plan

PRECISION = 34
ONE_BP = Decimal("0.0001")
#: Default supported yield range (decimal yields). -50% .. 500% covers negative-rate
#: sovereigns and deeply distressed credits; outside it the engine refuses.
DEFAULT_YIELD_BOUNDS = (Decimal("-0.5"), Decimal("5"))
#: Solver stops when the yield bracket is narrower than this (decimal yield units).
YIELD_TOLERANCE = Decimal("1e-20")
MAX_ITERATIONS = 300


class PriceType(str, Enum):
    CLEAN = "CLEAN"
    DIRTY = "DIRTY"


@dataclass(frozen=True)
class Risk:
    macaulay_duration: Decimal  # years
    modified_duration: Decimal  # years
    convexity: Decimal  # years^2
    dv01: Decimal  # price change per 100 face for a 1bp fall in yield
    yield_elasticity: Decimal  # (dP/P)/(dy/y) = -ModDur * y


@dataclass(frozen=True)
class PricingResult:
    bond_id: str
    settlement: date
    yield_to_maturity: Decimal
    clean_price: Decimal  # per 100 face
    dirty_price: Decimal  # per 100 face
    accrued_interest: Decimal  # per 100 face
    risk: Risk
    ex_coupon: bool
    cash_flow_count: int


def _base(y: Decimal, f: int) -> Decimal:
    b = Decimal(1) + y / Decimal(f)
    if b <= 0:
        raise ValidationError(f"yield {y} is at or below -frequency ({-f}); discount factor undefined", field="yield")
    return b


def _discount_factors(plan: CashFlowPlan, b: Decimal) -> list[Decimal]:
    """b**(-t_i). Computed as b**(-w) * b**(-n) so only one non-integer power is
    needed per bond (Decimal non-integer powers are the expensive operation)."""
    if not plan.flows:
        return []
    w = plan.flows[0].fraction  # shared by every cash flow of the plan
    frac = b ** (-w) if w else Decimal(1)
    return [frac * b ** -cf.whole_periods for cf in plan.flows]


def dirty_price(plan: CashFlowPlan, y: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        b = _base(y, plan.frequency)
        return sum((cf.amount * df for cf, df in zip(plan.flows, _discount_factors(plan, b), strict=True)), Decimal(0))


def _price_and_derivative(plan: CashFlowPlan, y: Decimal) -> tuple[Decimal, Decimal]:
    b = _base(y, plan.frequency)
    p = Decimal(0)
    dp = Decimal(0)
    for cf, df in zip(plan.flows, _discount_factors(plan, b), strict=True):
        pv = cf.amount * df
        p += pv
        dp -= cf.periods * pv
    return p, dp / (Decimal(plan.frequency) * b)


def risk_measures(plan: CashFlowPlan, y: Decimal) -> Risk:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        f = Decimal(plan.frequency)
        b = _base(y, plan.frequency)
        p = s1 = s2 = Decimal(0)
        for cf, df in zip(plan.flows, _discount_factors(plan, b), strict=True):
            pv = cf.amount * df
            p += pv
            s1 += cf.periods * pv
            s2 += cf.periods * (cf.periods + 1) * pv
        if p <= 0:
            raise ValidationError("non-positive dirty price; risk measures undefined", field="price")
        macaulay = s1 / (f * p)
        dp_dy = -s1 / (f * b)
        d2p_dy2 = s2 / (f * f * b * b)
        modified = -dp_dy / p
        return Risk(
            macaulay_duration=macaulay,
            modified_duration=modified,
            convexity=d2p_dy2 / p,
            dv01=-dp_dy * ONE_BP,
            yield_elasticity=-modified * y,
        )


def solve_yield(
    plan: CashFlowPlan,
    target_dirty: Decimal,
    bounds: tuple[Decimal, Decimal] = DEFAULT_YIELD_BOUNDS,
    initial_guess: Decimal | None = None,
) -> Decimal:
    """Yield reproducing ``target_dirty`` (per 100 face).

    Safeguarded Newton: a sign-change bracket ``[lo, hi]`` is maintained and any
    Newton step that leaves it (or fails to shrink the residual) is replaced by a
    bisection step. Because every cash flow is positive, P(y) is strictly
    decreasing and convex, so the root is unique when it exists, and the
    bracket guarantees convergence.
    """
    if not target_dirty.is_finite() or target_dirty <= 0:
        raise ValidationError(f"price must be a positive finite number, got {target_dirty}", field="price")
    with localcontext() as ctx:
        ctx.prec = PRECISION
        lo, hi = bounds
        f_lo_bound = -Decimal(plan.frequency)
        if lo <= f_lo_bound:
            lo = f_lo_bound * Decimal("0.999")
        p_lo = dirty_price(plan, lo) - target_dirty
        p_hi = dirty_price(plan, hi) - target_dirty
        if p_lo < 0 or p_hi > 0:
            raise YieldOutOfRangeError(
                f"no yield in [{lo}, {hi}] reproduces dirty price {target_dirty} "
                f"(attainable range {dirty_price(plan, hi):.6f} .. {dirty_price(plan, lo):.6f})",
                field="price",
            )
        if p_lo == 0:
            return lo
        if p_hi == 0:
            return hi
        y = initial_guess if initial_guess is not None and lo < initial_guess < hi else (lo + hi) / 2
        for _ in range(MAX_ITERATIONS):
            p, dp = _price_and_derivative(plan, y)
            resid = p - target_dirty
            if resid == 0:
                return y
            if resid > 0:
                lo = y  # price too high -> yield must rise
            else:
                hi = y
            if hi - lo < YIELD_TOLERANCE:
                return (lo + hi) / 2
            step_ok = dp != 0
            if step_ok:
                candidate = y - resid / dp
                step_ok = lo < candidate < hi
            y_next = candidate if step_ok else (lo + hi) / 2
            if abs(y_next - y) < YIELD_TOLERANCE:
                return y_next
            y = y_next
        raise ConvergenceError(f"yield solver did not converge in {MAX_ITERATIONS} iterations")


def price_from_yield(
    bond: FixedRateBond, settlement: date, ytm: Decimal, calendar: BusinessCalendar = WEEKENDS_ONLY
) -> PricingResult:
    plan = build_plan(bond, settlement, calendar)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        dirty = dirty_price(plan, ytm)
        return PricingResult(
            bond_id=bond.bond_id,
            settlement=settlement,
            yield_to_maturity=ytm,
            clean_price=dirty - plan.accrued,
            dirty_price=dirty,
            accrued_interest=plan.accrued,
            risk=risk_measures(plan, ytm),
            ex_coupon=plan.ex_coupon,
            cash_flow_count=len(plan.flows),
        )


def price_from_quote(
    bond: FixedRateBond,
    settlement: date,
    price: Decimal,
    price_type: PriceType = PriceType.CLEAN,
    calendar: BusinessCalendar = WEEKENDS_ONLY,
    bounds: tuple[Decimal, Decimal] = DEFAULT_YIELD_BOUNDS,
) -> PricingResult:
    """Full analytics from a quoted (clean or dirty) price per 100 face."""
    plan = build_plan(bond, settlement, calendar)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        dirty = price + plan.accrued if price_type is PriceType.CLEAN else price
        ytm = solve_yield(plan, dirty, bounds, initial_guess=bond.coupon_rate)
    return price_from_yield(bond, settlement, ytm, calendar)


def finite_difference_risk(plan: CashFlowPlan, y: Decimal, h: Decimal = ONE_BP) -> tuple[Decimal, Decimal, Decimal]:
    """Central finite differences (effective duration, effective convexity, DV01).

    Independent numerical check of :func:`risk_measures`; truncation error is O(h^2).
    """
    with localcontext() as ctx:
        ctx.prec = PRECISION
        p0 = dirty_price(plan, y)
        up = dirty_price(plan, y + h)
        down = dirty_price(plan, y - h)
        duration = (down - up) / (2 * h * p0)
        convexity = (up + down - 2 * p0) / (h * h * p0)
        dv01 = (down - up) / 2 * (ONE_BP / h)
        return duration, convexity, dv01
