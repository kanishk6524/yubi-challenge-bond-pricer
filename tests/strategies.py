"""Hypothesis strategies: random but valid bonds, settlements and yields (out-of-sample inputs)."""

from datetime import date, timedelta
from decimal import Decimal

from hypothesis import strategies as st

from bondpricer.bond import FixedRateBond, StubType
from bondpricer.calendars import BusinessDayConvention
from bondpricer.daycount import get_day_count, supported_day_counts


@st.composite
def bonds_with_settlement(draw, max_years: int = 60):
    freq = draw(st.sampled_from([1, 2, 4, 12]))
    issue = draw(st.dates(min_value=date(1995, 1, 1), max_value=date(2035, 12, 31)))
    tenor_days = draw(st.integers(min_value=20, max_value=max_years * 365))
    maturity = issue + timedelta(days=tenor_days)
    settle = issue + timedelta(days=draw(st.integers(min_value=0, max_value=tenor_days - 1)))
    coupon = draw(st.one_of(st.just(Decimal(0)), st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("0.25"), places=4)))
    bond = FixedRateBond(
        bond_id="H",
        face_value=Decimal(draw(st.sampled_from([1, 100, 1000, 10**6, 10**9]))),
        coupon_rate=coupon,
        frequency=freq,
        issue_date=issue,
        maturity_date=maturity,
        day_count=get_day_count(draw(st.sampled_from(supported_day_counts()))),
        business_day_convention=draw(st.sampled_from(list(BusinessDayConvention))),
        end_of_month=draw(st.booleans()),
        stub=draw(st.sampled_from(list(StubType))),
        ex_coupon_days=draw(st.sampled_from([0, 0, 1, 7, 14])) if freq <= 4 else 0,
    )
    return bond, settle


yields = st.decimals(min_value=Decimal("-0.2"), max_value=Decimal("1.5"), places=6)
