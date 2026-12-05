from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from bondpricer.bond import FixedRateBond, StubType
from bondpricer.daycount import get_day_count


def make_bond(
    coupon: str = "0.05",
    freq: int = 2,
    issue: date = date(2020, 1, 15),
    maturity: date = date(2030, 1, 15),
    dc: str = "ACT/ACT ICMA",
    face: str = "100",
    **kw,
) -> FixedRateBond:
    return FixedRateBond(
        bond_id=kw.pop("bond_id", "T"),
        face_value=Decimal(face),
        coupon_rate=Decimal(coupon),
        frequency=freq,
        issue_date=issue,
        maturity_date=maturity,
        day_count=get_day_count(dc),
        stub=kw.pop("stub", StubType.SHORT_FRONT),
        **kw,
    )


@pytest.fixture
def bond_factory():
    return make_bond
