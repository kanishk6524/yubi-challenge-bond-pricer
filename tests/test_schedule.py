"""Coupon schedule generation, stubs, calendars and the cash-flow plan."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from bondpricer.bond import StubType
from bondpricer.calendars import BusinessCalendar, BusinessDayConvention
from bondpricer.errors import SettlementError, UnsupportedConventionError
from bondpricer.schedule import CouponGrid, build_plan, coupon_periods, shift_months
from conftest import make_bond

D = Decimal


def test_grid_is_anchored_on_maturity_no_day_drift():
    # A month-end-31 maturity must come back to the 31st after passing through 30-day months.
    grid = CouponGrid(date(2030, 8, 31), 3, end_of_month=False)
    assert [grid(k) for k in range(5)] == [
        date(2030, 8, 31), date(2030, 5, 31), date(2030, 2, 28), date(2029, 11, 30), date(2029, 8, 31)
    ]


def test_end_of_month_rule():
    grid = CouponGrid(date(2030, 2, 28), 6, end_of_month=True)
    assert grid(1) == date(2029, 8, 31) and grid(2) == date(2029, 2, 28)
    no_eom = CouponGrid(date(2030, 2, 28), 6, end_of_month=False)
    assert no_eom(1) == date(2029, 8, 28)


def test_shift_months_handles_leap_february():
    assert shift_months(date(2025, 2, 28), 12, True) == date(2024, 2, 29)
    assert shift_months(date(2024, 8, 31), 6, False) == date(2024, 2, 29)


def test_regular_schedule_periods():
    bond = make_bond(issue=date(2020, 1, 15), maturity=date(2025, 1, 15), freq=2)
    periods = coupon_periods(bond)
    assert len(periods) == 10
    assert all(regular for _, _, regular in periods)
    assert periods[0] == (date(2020, 1, 15), date(2020, 7, 15), True)
    assert periods[-1][1] == date(2025, 1, 15)


def test_short_and_long_front_stub():
    short = make_bond(issue=date(2020, 3, 1), maturity=date(2025, 1, 15), stub=StubType.SHORT_FRONT)
    long_ = make_bond(issue=date(2020, 3, 1), maturity=date(2025, 1, 15), stub=StubType.LONG_FRONT)
    ps, pl = coupon_periods(short), coupon_periods(long_)
    assert ps[0] == (date(2020, 3, 1), date(2020, 7, 15), False)
    assert pl[0] == (date(2020, 3, 1), date(2021, 1, 15), False)
    assert len(ps) == len(pl) + 1
    assert ps[1:] [1:] == pl[1:]


def test_stub_coupon_amounts_icma():
    # Short stub 2020-03-01 .. 2020-07-15 in quasi period 2020-01-15 .. 2020-07-15 (182 days)
    bond = make_bond(coupon="0.06", issue=date(2020, 3, 1), maturity=date(2025, 1, 15))
    plan = build_plan(bond, date(2020, 3, 1))
    assert abs(plan.flows[0].coupon - D(100) * D("0.06") * D(136) / (D(2) * D(182))) < D("1e-26")
    # Long stub 2020-03-01 .. 2021-01-15: 136/182 of one quasi period + one full period
    lbond = make_bond(coupon="0.06", issue=date(2020, 3, 1), maturity=date(2025, 1, 15), stub=StubType.LONG_FRONT)
    lplan = build_plan(lbond, date(2020, 3, 1))
    expected = D(3) * (D(136) / D(182)) + D(3)
    assert abs(lplan.flows[0].coupon - expected) < D("1e-26")


def test_plan_invariants_ordering_uniqueness_principal_once():
    bond = make_bond(issue=date(2019, 5, 10), maturity=date(2049, 11, 10), freq=12, dc="30/360 US")
    plan = build_plan(bond, date(2024, 6, 3))
    dates = [cf.accrual_end for cf in plan.flows]
    assert dates == sorted(dates) and len(set(dates)) == len(dates)
    whole = [cf.whole_periods for cf in plan.flows]
    assert whole == list(range(len(whole)))  # one grid step between consecutive payments
    assert len({cf.fraction for cf in plan.flows}) == 1  # all share the same fractional part
    assert sum(1 for cf in plan.flows if cf.principal) == 1 and plan.flows[-1].principal == D(100)
    assert all(cf.accrual_end > plan.settlement for cf in plan.flows)


def test_settlement_on_coupon_date_has_zero_accrued_and_excludes_that_coupon():
    bond = make_bond(issue=date(2020, 1, 15), maturity=date(2025, 1, 15))
    plan = build_plan(bond, date(2022, 7, 15))
    assert plan.accrued == 0
    assert plan.flows[0].accrual_end == date(2023, 1, 15)
    assert plan.flows[0].periods == 1


def test_settlement_on_issue_date():
    plan = build_plan(make_bond(issue=date(2020, 3, 1), maturity=date(2025, 1, 15)), date(2020, 3, 1))
    assert plan.accrued == 0


@pytest.mark.parametrize("settle", [date(2025, 1, 15), date(2026, 1, 1), date(2019, 12, 31)])
def test_settlement_outside_life_rejected(settle):
    with pytest.raises(SettlementError):
        build_plan(make_bond(issue=date(2020, 1, 15), maturity=date(2025, 1, 15)), settle)


def test_settlement_day_before_maturity_single_cash_flow():
    bond = make_bond(issue=date(2020, 1, 15), maturity=date(2025, 1, 15))
    plan = build_plan(bond, date(2025, 1, 14))
    assert len(plan.flows) == 1 and plan.flows[0].amount == D("102.5")
    assert plan.flows[0].periods == D(1) / D(184)


def test_ex_coupon_period():
    bond = make_bond(issue=date(2020, 1, 15), maturity=date(2025, 1, 15), ex_coupon_days=7)
    cum = build_plan(bond, date(2022, 7, 7))  # 8 days before coupon: cum-coupon
    ex = build_plan(bond, date(2022, 7, 8))  # 7 days before: ex-coupon
    assert not cum.ex_coupon and cum.accrued > 0 and cum.flows[0].accrual_end == date(2022, 7, 15)
    assert ex.ex_coupon and ex.accrued < 0
    assert ex.flows[0].accrual_end == date(2023, 1, 15)  # July coupon goes to the seller
    assert abs(ex.accrued + D(100) * D("0.05") * D(7) / (D(2) * D(181))) < D("1e-26")


def test_zero_coupon_has_only_principal():
    plan = build_plan(make_bond(coupon="0", issue=date(2020, 1, 15), maturity=date(2030, 1, 15)), date(2024, 4, 1))
    assert len(plan.flows) == 1 and plan.flows[0].principal == 100 and plan.accrued == 0


def test_business_day_adjustment_of_payment_dates():
    cal = BusinessCalendar.from_holidays([date(2024, 7, 1)])
    # 2024-06-30 is a Sunday; next business day 2024-07-01 is a holiday -> 2024-07-02 (next month)
    d = date(2024, 6, 30)
    assert cal.adjust(d, BusinessDayConvention.FOLLOWING) == date(2024, 7, 2)
    assert cal.adjust(d, BusinessDayConvention.MODIFIED_FOLLOWING) == date(2024, 6, 28)
    assert cal.adjust(d, BusinessDayConvention.PRECEDING) == date(2024, 6, 28)
    assert cal.adjust(date(2024, 6, 1), BusinessDayConvention.MODIFIED_PRECEDING) == date(2024, 6, 3)
    assert cal.adjust(d, BusinessDayConvention.UNADJUSTED) == d
    assert cal.add_business_days(date(2024, 6, 28), 1) == date(2024, 7, 2)


def test_adjusted_payment_dates_do_not_change_accrual_or_discounting():
    base = make_bond(issue=date(2020, 1, 15), maturity=date(2030, 6, 30))
    adj = make_bond(issue=date(2020, 1, 15), maturity=date(2030, 6, 30),
                    business_day_convention=BusinessDayConvention.MODIFIED_FOLLOWING)
    p1, p2 = build_plan(base, date(2024, 2, 1)), build_plan(adj, date(2024, 2, 1))
    assert p1.amounts == p2.amounts and p1.periods == p2.periods and p1.accrued == p2.accrued
    assert any(a.payment_date != b.payment_date for a, b in zip(p1.flows, p2.flows))


def test_bad_business_day_convention():
    with pytest.raises(UnsupportedConventionError):
        BusinessDayConvention.parse("NEAREST")


def test_calendar_without_business_days_is_refused():
    cal = BusinessCalendar(weekend=frozenset(range(7)))
    with pytest.raises(UnsupportedConventionError):
        cal.adjust(date(2024, 1, 1), BusinessDayConvention.FOLLOWING)


def test_plan_is_memoised_and_immutable():
    bond = make_bond()
    assert build_plan(bond, date(2024, 1, 2)) is build_plan(bond, date(2024, 1, 2))
    with pytest.raises(AttributeError):
        build_plan(bond, date(2024, 1, 2)).accrued = D(0)  # type: ignore[misc]


def test_every_quasi_period_settlement_gives_fraction_in_unit_interval():
    bond = make_bond(issue=date(2020, 1, 31), maturity=date(2030, 7, 31), dc="30/360 US", end_of_month=True)
    d = date(2020, 1, 31)
    while d < date(2022, 1, 31):
        plan = build_plan(bond, d)
        assert 0 <= plan.flows[0].fraction <= 1
        d += timedelta(days=1)
