"""Cross-check against QuantLib, an independent open-source library.

Scope of the comparison (where both libraries define the same convention):
ACT/ACT ICMA and 30/360 Bond Basis, frequencies 1/2/4/12, regular schedules and
short/long front stubs, unadjusted dates, no ex-coupon, at least two coupon
periods. Known difference (documented in docs/VALIDATION.md): for a bond whose
*only* period is an irregular stub, QuantLib's ACT/ACT ISMA cannot infer the
notional reference period from a two-date schedule and returns a different
accrual; this engine applies ICMA Rule 251 (notional period ending on the coupon
date), which is what the ISDA/ICMA worked examples in test_daycount.py confirm. Coupon days are kept
<= 28 because QuantLib's 30/360 discounting divides by 360/f while this engine
uses the quasi-period's own 30/360 length (they differ only for month-end grids).
Skipped automatically when QuantLib is not installed (it is a test-only dependency).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from bondpricer.bond import FixedRateBond, StubType
from bondpricer.daycount import get_day_count
from bondpricer.pricing import PriceType, price_from_quote, price_from_yield
from bondpricer.schedule import coupon_periods

ql = pytest.importorskip("QuantLib")
pytestmark = pytest.mark.quantlib


def _qd(d: date):
    return ql.Date(d.day, d.month, d.year)


def _ql_bond(bond: FixedRateBond):
    period = {1: ql.Annual, 2: ql.Semiannual, 4: ql.Quarterly, 12: ql.Monthly}[bond.frequency]
    rule = ql.DateGeneration.Backward
    first = ql.Date()
    if bond.stub is StubType.LONG_FRONT:
        # QuantLib takes an explicit first coupon date for long stubs
        first = _qd(coupon_periods(bond)[0][1])
    schedule = ql.Schedule(_qd(bond.issue_date), _qd(bond.maturity_date), ql.Period(period), ql.NullCalendar(),
                           ql.Unadjusted, ql.Unadjusted, rule, False, first)
    if bond.day_count.name == "ACT/ACT ICMA":
        dc = ql.ActualActual(ql.ActualActual.ISMA, schedule)
    else:
        dc = ql.Thirty360(ql.Thirty360.BondBasis)
    qb = ql.FixedRateBond(0, 100.0, schedule, [float(bond.coupon_rate)], dc)
    return qb, dc, period


@st.composite
def ql_cases(draw):
    freq = draw(st.sampled_from([1, 2, 4, 12]))
    mat = draw(st.dates(min_value=date(2026, 1, 1), max_value=date(2060, 12, 28))).replace(day=draw(st.integers(1, 28)))
    issue = mat - timedelta(days=draw(st.integers(200, 365 * 30)))
    issue = issue.replace(day=min(issue.day, 28))
    settle = issue + timedelta(days=draw(st.integers(0, (mat - issue).days - 1)))
    bond = FixedRateBond("Q", Decimal(100), draw(st.decimals(Decimal("0.001"), Decimal("0.15"), places=4)), freq, issue, mat,
                         get_day_count(draw(st.sampled_from(["ACT/ACT ICMA", "30/360 BOND"]))),
                         stub=draw(st.sampled_from([StubType.SHORT_FRONT, StubType.LONG_FRONT])))
    assume(len(coupon_periods(bond)) >= 2)
    if bond.day_count.name == "30/360 BOND":
        # 30/360 is not additive around the 31st; QuantLib measures the first discount
        # time as yf(start, end) - yf(start, settle), this engine as yf(settle, end).
        assume(settle.day <= 28)
    return bond, settle, draw(st.decimals(Decimal("-0.01"), Decimal("0.3"), places=5))


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(ql_cases())
def test_accrued_dirty_and_yield_match_quantlib(case):
    bond, settle, y = case
    qb, dc, period = _ql_bond(bond)
    ql.Settings.instance().evaluationDate = _qd(settle)
    ours = price_from_yield(bond, settle, y)
    ql_accrued = qb.accruedAmount(_qd(settle))
    ql_clean = ql.BondFunctions.cleanPrice(qb, float(y), dc, ql.Compounded, period, _qd(settle))
    assert abs(float(ours.accrued_interest) - ql_accrued) < 1e-9
    assert abs(float(ours.clean_price) - ql_clean) < 1e-8
    ql_y = ql.BondFunctions.bondYield(qb, ql.BondPrice(float(ours.clean_price), ql.BondPrice.Clean), dc, ql.Compounded,
                                      period, _qd(settle), 1e-14, 500, 0.05)
    assert abs(ql_y - float(y)) < 1e-8


@pytest.mark.parametrize("variant,qlv", [("30/360 US", "USA"), ("30/360 BOND", "BondBasis"), ("30E/360", "European")])
def test_thirty_360_day_counts_match_quantlib(variant, qlv):
    ours = get_day_count(variant)
    theirs = ql.Thirty360(getattr(ql.Thirty360, qlv))
    d0 = date(2023, 1, 1)
    mismatches = []
    for i in range(0, 800, 3):
        for j in (1, 27, 28, 29, 30, 31, 59, 180, 400):
            a, b = d0 + timedelta(days=i), d0 + timedelta(days=i + j)
            if ours.day_count(a, b) != theirs.dayCount(_qd(a), _qd(b)):
                mismatches.append((a, b, ours.day_count(a, b), theirs.dayCount(_qd(a), _qd(b))))
    assert not mismatches, mismatches[:5]


def test_quote_round_trip_against_quantlib_price():
    bond = FixedRateBond("Q", Decimal(100), Decimal("0.0425"), 2, date(2024, 3, 7), date(2034, 9, 7), get_day_count("ACT/ACT ICMA"))
    qb, dc, period = _ql_bond(bond)
    settle = date(2026, 12, 7)
    ql.Settings.instance().evaluationDate = _qd(settle)
    clean = ql.BondFunctions.cleanPrice(qb, 0.0471, dc, ql.Compounded, period, _qd(settle))
    ours = price_from_quote(bond, settle, Decimal(repr(clean)), PriceType.CLEAN)
    assert abs(float(ours.yield_to_maturity) - 0.0471) < 1e-12
