"""System invariants, checked on randomly generated (out-of-sample) bonds with Hypothesis.

Each test is one invariant from docs/INVARIANTS.md. Tolerances are justified there.
"""

from decimal import Decimal, localcontext

from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from bondpricer.bond import FixedRateBond
from bondpricer.pricing import PriceType, dirty_price, price_from_quote, price_from_yield, risk_measures
from bondpricer.schedule import CouponGrid, accrual_year_fraction, build_plan
from strategies import bonds_with_settlement, yields

D = Decimal
SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def _with_coupon(bond: FixedRateBond, coupon: Decimal) -> FixedRateBond:
    return FixedRateBond(**{**bond.__dict__, "coupon_rate": coupon})


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV1_prices_are_finite_and_positive(bs, y):
    bond, settle = bs
    r = price_from_yield(bond, settle, y)
    for v in (r.dirty_price, r.clean_price, r.risk.modified_duration, r.risk.convexity, r.risk.dv01):
        assert v.is_finite()
    assert r.dirty_price > 0 and r.risk.dv01 > 0 and r.risk.convexity > 0


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV2_clean_plus_accrued_equals_dirty(bs, y):
    bond, settle = bs
    r = price_from_yield(bond, settle, y)
    with localcontext() as ctx:
        ctx.prec = 34
        assert abs(r.clean_price + r.accrued_interest - r.dirty_price) <= D("1e-28") * max(D(1), r.dirty_price)


@SETTINGS
@given(bonds_with_settlement(), yields, st.decimals(min_value=D("0.000001"), max_value=D("0.5"), places=6))
def test_INV3_price_strictly_decreasing_in_yield(bs, y, dy):
    bond, settle = bs
    plan = build_plan(bond, settle)
    assert dirty_price(plan, y + dy) < dirty_price(plan, y)


@SETTINGS
@given(bonds_with_settlement(), yields, st.decimals(min_value=D("0.0001"), max_value=D("0.05"), places=4))
def test_INV4_higher_coupon_higher_price(bs, y, extra):
    bond, settle = bs
    assume(bond.coupon_rate + extra <= 1)
    richer = _with_coupon(bond, bond.coupon_rate + extra)
    lo, hi = price_from_yield(bond, settle, y), price_from_yield(richer, settle, y)
    plan = build_plan(bond, settle)
    if any(cf.coupon > 0 for cf in build_plan(richer, settle).flows):
        assert hi.dirty_price > lo.dirty_price
    else:  # only principal left (e.g. ex-coupon in the final period): coupon is irrelevant
        assert hi.dirty_price == lo.dirty_price
    assert len(plan.flows) >= 1


@SETTINGS
@given(bonds_with_settlement())
def test_INV5_cash_flows_ordered_unique_after_settlement_principal_once(bs):
    bond, settle = bs
    plan = build_plan(bond, settle)
    ends = [cf.accrual_end for cf in plan.flows]
    assert ends == sorted(ends) and len(set(ends)) == len(ends)
    assert all(e > settle for e in ends)
    assert ends[-1] == bond.maturity_date
    assert [cf.principal for cf in plan.flows].count(bond.redemption) == 1
    assert all(cf.principal == 0 for cf in plan.flows[:-1])
    assert all(cf.coupon >= 0 for cf in plan.flows)
    assert [cf.whole_periods for cf in plan.flows] == sorted({cf.whole_periods for cf in plan.flows})
    assert 0 <= plan.flows[0].fraction <= 1


@SETTINGS
@given(bonds_with_settlement())
def test_INV6_accrued_sign_and_bounds(bs):
    bond, settle = bs
    plan = build_plan(bond, settle)
    grid = CouponGrid(bond.maturity_date, bond.months_per_period, bond.end_of_month)
    full = D(100) * bond.coupon_rate * accrual_year_fraction(
        bond.day_count, plan.accrual_period_start, plan.accrual_period_end, grid, bond.frequency
    )
    if plan.ex_coupon:
        assert plan.accrued <= 0
    else:
        assert plan.accrued >= 0
    assert abs(plan.accrued) <= full + D("1e-28")  # never more than the whole period's accrual
    if settle == plan.accrual_period_start and not plan.ex_coupon:
        assert plan.accrued == 0


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV7_yield_solver_round_trip(bs, y):
    bond, settle = bs
    r = price_from_yield(bond, settle, y)
    back = price_from_quote(bond, settle, r.dirty_price, PriceType.DIRTY)
    # Residual in price is what the solver controls; map to yield via duration.
    assert abs(dirty_price(build_plan(bond, settle), back.yield_to_maturity) - r.dirty_price) < D("1e-20")


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV8_duration_identities(bs, y):
    bond, settle = bs
    plan = build_plan(bond, settle)
    risk = risk_measures(plan, y)
    b = 1 + y / bond.frequency
    assert abs(risk.modified_duration * b - risk.macaulay_duration) < D("1e-25") * max(D(1), risk.macaulay_duration)
    last_t = plan.flows[-1].periods / bond.frequency
    assert 0 < risk.macaulay_duration <= last_t + D("1e-25")  # weighted average of payment times


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV9_price_independent_of_face_value_scale(bs, y):
    bond, settle = bs
    other = FixedRateBond(**{**bond.__dict__, "face_value": bond.face_value * 1000})
    assert price_from_yield(bond, settle, y).dirty_price == price_from_yield(other, settle, y).dirty_price


@SETTINGS
@given(bonds_with_settlement(), yields)
def test_INV10_deterministic_repeat(bs, y):
    bond, settle = bs
    build_plan.cache_clear()
    a = price_from_yield(bond, settle, y)
    build_plan.cache_clear()
    b = price_from_yield(bond, settle, y)
    assert a == b
