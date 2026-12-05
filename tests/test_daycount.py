"""Day-count conventions against independently published reference values.

ACT/ACT reference values: ISDA, "EMU and Market Conventions: Recent Developments"
(1998), section 4 worked examples, reproduced to 12 decimals.
"""

from datetime import date
from decimal import Decimal

import pytest

from bondpricer.daycount import get_day_count, supported_day_counts
from bondpricer.errors import UnsupportedConventionError, ValidationError
from bondpricer.schedule import CouponGrid, accrual_year_fraction

D = Decimal


def q12(x: Decimal) -> Decimal:
    return x.quantize(D("1e-12"))


@pytest.mark.parametrize(
    "start,end,grid_maturity,freq,isda,icma",
    [
        # regular semi-annual period spanning a year end
        (date(2003, 11, 1), date(2004, 5, 1), date(2004, 5, 1), 2, "0.497724380567", "0.500000000000"),
        # short first period, annual coupons
        (date(1999, 2, 1), date(1999, 7, 1), date(1999, 7, 1), 1, "0.410958904110", "0.410958904110"),
        # long first period, semi-annual coupons
        (date(2002, 8, 15), date(2003, 7, 15), date(2003, 7, 15), 2, "0.915068493151", "0.915760869565"),
    ],
)
def test_act_act_isda_and_icma_reference_examples(start, end, grid_maturity, freq, isda, icma):
    assert q12(get_day_count("ACT/ACT ISDA").year_fraction(start, end)) == D(isda)
    grid = CouponGrid(grid_maturity, 12 // freq, False)
    assert q12(accrual_year_fraction(get_day_count("ACT/ACT ICMA"), start, end, grid, freq)) == D(icma)


def test_act_act_icma_short_final_period():
    # ISDA memo example 4: 2000-01-30 .. 2000-06-30, reference period 2000-01-30 .. 2000-07-30
    dc = get_day_count("ACT/ACT ICMA")
    yf = dc.year_fraction(date(2000, 1, 30), date(2000, 6, 30), date(2000, 1, 30), date(2000, 7, 30), 2)
    assert q12(yf) == D("0.417582417582")
    assert q12(get_day_count("ACT/ACT ISDA").year_fraction(date(2000, 1, 30), date(2000, 6, 30))) == D("0.415300546448")


@pytest.mark.parametrize(
    "start,end,us,bond,euro",
    [
        # hand-computed: 360*(Y2-Y1) + 30*(M2-M1) + (D2-D1) after each variant's day adjustments
        (date(2024, 1, 31), date(2024, 3, 31), 60, 60, 60),  # D1=31->30, D2=31->30 (D1>=30)
        (date(2024, 1, 30), date(2024, 3, 31), 60, 60, 60),
        (date(2024, 1, 15), date(2024, 3, 31), 76, 76, 75),  # only 30E caps D2 when D1<30
        (date(2024, 2, 29), date(2024, 3, 31), 30, 32, 31),  # US: Feb EOM D1->30, then D2->30
        (date(2023, 2, 28), date(2024, 2, 29), 360, 361, 361),  # US: both Feb EOM -> D2=30
        (date(2024, 1, 1), date(2024, 1, 1), 0, 0, 0),
    ],
)
def test_thirty_360_variants_differ_where_they_should(start, end, us, bond, euro):
    assert get_day_count("30/360 US").day_count(start, end) == us
    assert get_day_count("30/360 BOND").day_count(start, end) == bond
    assert get_day_count("30E/360").day_count(start, end) == euro


def test_actual_conventions():
    s, e = date(2024, 1, 1), date(2025, 1, 1)  # 366 days, leap year
    assert get_day_count("ACT/360").year_fraction(s, e) == D(366) / D(360)
    assert get_day_count("ACT/365F").year_fraction(s, e) == D(366) / D(365)
    assert get_day_count("ACT/ACT ISDA").year_fraction(s, e) == D(1)


def test_act_act_isda_is_additive_across_year_boundaries():
    dc = get_day_count("ACT/ACT ISDA")
    a, b, c = date(2019, 6, 1), date(2021, 3, 1), date(2024, 9, 30)
    assert abs(dc.year_fraction(a, b) + dc.year_fraction(b, c) - dc.year_fraction(a, c)) < D("1e-30")


@pytest.mark.parametrize("name", ["ACT/ACT", "30/360", "actual/actual", "ACT/365"])
def test_ambiguous_names_are_rejected(name):
    with pytest.raises(UnsupportedConventionError, match="ambiguous"):
        get_day_count(name)


@pytest.mark.parametrize("name", ["BUS/252", "", "NL/365", None, 360])
def test_unknown_names_are_rejected(name):
    with pytest.raises(UnsupportedConventionError):
        get_day_count(name)


def test_aliases_and_case_insensitivity():
    assert get_day_count(" act/act   isma ").name == "ACT/ACT ICMA"
    assert get_day_count("act/365 fixed").name == "ACT/365F"


@pytest.mark.parametrize("name", supported_day_counts())
def test_reversed_interval_rejected(name):
    dc = get_day_count(name)
    with pytest.raises(ValidationError):
        dc.year_fraction(date(2024, 2, 1), date(2024, 1, 1), date(2023, 7, 1), date(2024, 1, 1), 2)


def test_icma_requires_reference_period():
    dc = get_day_count("ACT/ACT ICMA")
    with pytest.raises(ValidationError):
        dc.year_fraction(date(2024, 1, 1), date(2024, 2, 1))
    with pytest.raises(ValidationError, match="not inside"):
        dc.year_fraction(date(2024, 1, 1), date(2024, 9, 1), date(2024, 1, 1), date(2024, 7, 1), 2)
