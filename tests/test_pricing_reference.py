"""Pricing, yield and risk against *independent* references.

None of these expected values is produced by the engine itself:

* closed-form annuity formula (a different formula from the cash-flow sum);
* worked examples from Microsoft Excel's documentation for PRICE, YIELD,
  DURATION, MDURATION and ACCRINT (Excel basis 0 = 30/360 US, basis 1 = ACT/ACT);
* central finite differences for every analytic risk measure.
"""

from datetime import date
from decimal import Decimal, localcontext

import pytest

from bondpricer.errors import ValidationError, YieldOutOfRangeError
from bondpricer.pricing import (
    PriceType,
    dirty_price,
    finite_difference_risk,
    price_from_quote,
    price_from_yield,
    risk_measures,
    solve_yield,
)
from bondpricer.schedule import build_plan
from conftest import make_bond

D = Decimal


def annuity_price(coupon: Decimal, y: Decimal, f: int, n: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 34
        r = y / f
        v_n = (1 + r) ** -n
        return D(100) * coupon / f * (1 - v_n) / r + D(100) * v_n


@pytest.mark.parametrize("coupon,y,f,years", [("0.08", "0.10", 2, 10), ("0.03", "0.045", 1, 30), ("0.12", "0.02", 4, 7), ("0.05", "0.05", 12, 3)])
def test_matches_closed_form_annuity_on_coupon_date(coupon, y, f, years):
    bond = make_bond(coupon=coupon, freq=f, issue=date(2020, 1, 31), maturity=date(2020 + years, 1, 31), end_of_month=True)
    res = price_from_yield(bond, date(2020, 1, 31), D(y))
    assert abs(res.dirty_price - annuity_price(D(coupon), D(y), f, years * f)) < D("1e-25")
    assert res.accrued_interest == 0


def test_textbook_value_8pct_10y_at_10pct():
    # 20 periods, 4% coupon, 5% per period: 87.5378 (four decimals, standard textbook value)
    res = price_from_yield(make_bond(coupon="0.08", issue=date(2020, 1, 15), maturity=date(2030, 1, 15)), date(2020, 1, 15), D("0.10"))
    assert res.clean_price.quantize(D("0.0001")) == D("87.5378")


def test_par_bond_prices_at_par_on_coupon_dates():
    for dc in ("ACT/ACT ICMA", "30/360 US", "30E/360", "30/360 BOND"):
        bond = make_bond(coupon="0.0625", dc=dc, issue=date(2021, 3, 15), maturity=date(2041, 3, 15))
        res = price_from_yield(bond, date(2027, 9, 15), D("0.0625"))
        assert abs(res.clean_price - 100) < D("1e-25"), dc


def test_excel_price_example_basis0():
    # Excel PRICE(2008-02-15, 2017-11-15, 5.75%, 6.5%, 100, 2, 0) = 94.63436162
    bond = make_bond(coupon="0.0575", dc="30/360 US", issue=date(2007, 11, 15), maturity=date(2017, 11, 15))
    res = price_from_yield(bond, date(2008, 2, 15), D("0.065"))
    assert res.clean_price.quantize(D("1e-8")) == D("94.63436162")


def test_excel_yield_example_basis0():
    # Excel YIELD(2008-02-15, 2016-11-15, 5.75%, 95.04287, 100, 2, 0) = 6.5% (displayed 0.065)
    bond = make_bond(coupon="0.0575", dc="30/360 US", issue=date(2007, 11, 15), maturity=date(2016, 11, 15))
    res = price_from_quote(bond, date(2008, 2, 15), D("95.04287"), PriceType.CLEAN)
    assert abs(res.yield_to_maturity - D("0.065")) < D("5e-8")  # price given to 5dp -> ~1e-8 in yield


def test_excel_duration_and_mduration_examples_basis1():
    # Excel DURATION(2008-01-01, 2016-01-01, 8%, 9%, 2, 1) = 5.993775
    # Excel MDURATION(same)                                = 5.73567
    bond = make_bond(coupon="0.08", issue=date(2007, 7, 1), maturity=date(2016, 1, 1))
    risk = price_from_yield(bond, date(2008, 1, 1), D("0.09")).risk
    assert risk.macaulay_duration.quantize(D("1e-6")) == D("5.993775")
    assert risk.modified_duration.quantize(D("1e-5")) == D("5.73567")


def test_excel_accrint_example_basis0():
    # Excel ACCRINT(2008-03-01, 2008-08-31, 2008-05-01, 10%, 1000, 2, 0) = 16.666667
    bond = make_bond(coupon="0.10", dc="30/360 US", issue=date(2008, 3, 1), maturity=date(2013, 8, 31), end_of_month=True, face="1000")
    plan = build_plan(bond, date(2008, 5, 1))
    assert plan.flows[0].accrual_end == date(2008, 8, 31)
    assert (plan.accrued * bond.face_value / 100).quantize(D("1e-6")) == D("16.666667")


def test_zero_coupon_closed_form_with_fractional_period():
    bond = make_bond(coupon="0", issue=date(2020, 6, 1), maturity=date(2030, 6, 1))
    settle = date(2024, 8, 12)  # 72 days into a 183-day quasi period -> w = 111/183, then 11 whole periods
    res = price_from_yield(bond, settle, D("0.05"))
    with localcontext() as ctx:
        ctx.prec = 34
        expected = D(100) / D("1.025") ** (D(11) + D(111) / D(183))
    assert abs(res.dirty_price - expected) < D("1e-25")
    assert res.clean_price == res.dirty_price
    assert abs(res.risk.macaulay_duration - (D(11) + D(111) / D(183)) / 2) < D("1e-25")  # zero: Macaulay = maturity


@pytest.mark.parametrize("dc", ["ACT/ACT ICMA", "30/360 US", "ACT/365F", "ACT/360", "ACT/ACT ISDA", "30E/360"])
@pytest.mark.parametrize("y", ["-0.004", "0.0001", "0.05", "0.35"])
def test_analytic_risk_matches_finite_differences(dc, y):
    bond = make_bond(coupon="0.045", dc=dc, freq=2, issue=date(2021, 2, 10), maturity=date(2051, 2, 10))
    plan = build_plan(bond, date(2025, 11, 3))
    risk = risk_measures(plan, D(y))
    fd_dur, fd_conv, fd_dv01 = finite_difference_risk(plan, D(y), h=D("1e-7"))
    assert abs(risk.modified_duration - fd_dur) < D("1e-9")
    assert abs(risk.convexity - fd_conv) < D("1e-5")
    assert abs(risk.dv01 - fd_dv01) < D("1e-11")


def test_dv01_predicts_one_bp_move():
    bond = make_bond(coupon="0.05", issue=date(2020, 1, 15), maturity=date(2035, 1, 15))
    plan = build_plan(bond, date(2024, 3, 1))
    r = risk_measures(plan, D("0.05"))
    actual = dirty_price(plan, D("0.0499")) - dirty_price(plan, D("0.05"))
    assert abs(actual - r.dv01) / r.dv01 < D("0.001")  # first order: error ~ convexity * 1bp


@pytest.mark.parametrize("y", ["-0.2", "-0.01", "0", "0.0000001", "0.07", "0.9", "4.5"])
def test_yield_round_trip(y):
    bond = make_bond(coupon="0.07", freq=4, dc="30/360 US", issue=date(2019, 5, 20), maturity=date(2044, 8, 20))
    settle = date(2024, 1, 3)
    res = price_from_yield(bond, settle, D(y))
    back = price_from_quote(bond, settle, res.clean_price, PriceType.CLEAN)
    assert abs(back.yield_to_maturity - D(y)) < D("1e-18")
    back_dirty = price_from_quote(bond, settle, res.dirty_price, PriceType.DIRTY)
    assert abs(back_dirty.yield_to_maturity - D(y)) < D("1e-18")


def test_zero_yield_price_is_sum_of_cash_flows():
    bond = make_bond(coupon="0.05", issue=date(2020, 1, 15), maturity=date(2025, 1, 15))
    plan = build_plan(bond, date(2022, 3, 1))
    assert dirty_price(plan, D(0)) == sum(plan.amounts)


def test_unreachable_price_raises():
    bond = make_bond(coupon="0.05", issue=date(2020, 1, 15), maturity=date(2025, 1, 15))
    plan = build_plan(bond, date(2022, 3, 1))
    with pytest.raises(YieldOutOfRangeError):
        solve_yield(plan, D("0.0001"))  # would need a yield far above 500%
    with pytest.raises(YieldOutOfRangeError):
        solve_yield(plan, D("1e6"))
    for bad in (D(0), D(-5), D("NaN"), D("Infinity")):
        with pytest.raises(ValidationError):
            solve_yield(plan, bad)


def test_yield_at_or_below_minus_frequency_rejected():
    plan = build_plan(make_bond(freq=1, issue=date(2020, 1, 15), maturity=date(2025, 1, 15)), date(2022, 3, 1))
    with pytest.raises(ValidationError):
        dirty_price(plan, D(-1))
