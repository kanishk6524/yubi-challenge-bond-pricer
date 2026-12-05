"""Seeded synthetic bond universes for stress tests and benchmarks.

These are *synthetic* term sheets and quotes, generated to exercise every
convention and edge path. They are not market data and must not be read as such.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np

from .bond import MAX_TENOR_YEARS, FixedRateBond, StubType
from .calendars import BusinessDayConvention
from .daycount import get_day_count, supported_day_counts
from .marketdata import Quote, QuoteType

DAY_COUNTS = supported_day_counts()
FREQS = (1, 2, 4, 12)
BDCS = tuple(BusinessDayConvention)


def random_bond(rng: np.random.Generator, i: int, settlement: date, max_years: int = 50) -> FixedRateBond:
    freq = int(rng.choice(FREQS))
    days_left = int(float(rng.uniform(0.05, max_years)) * 365.25) + 1
    maturity = settlement + timedelta(days=days_left)
    max_back = max(0, min(3650, MAX_TENOR_YEARS * 365 - days_left))  # stay inside the supported tenor
    issue = settlement - timedelta(days=int(rng.integers(0, max_back + 1)))
    coupon = Decimal(0) if rng.random() < 0.1 else Decimal(str(round(float(rng.uniform(0.0, 0.15)), 4)))
    return FixedRateBond(
        bond_id=f"SYN{i:07d}",
        face_value=Decimal(int(rng.choice([100, 1000, 1_000_000]))),
        coupon_rate=coupon,
        frequency=freq,
        issue_date=issue,
        maturity_date=maturity,
        day_count=get_day_count(str(rng.choice(DAY_COUNTS))),
        business_day_convention=BDCS[int(rng.integers(len(BDCS)))],
        end_of_month=bool(rng.random() < 0.3),
        stub=StubType.LONG_FRONT if rng.random() < 0.3 else StubType.SHORT_FRONT,
        ex_coupon_days=int(rng.choice([0, 0, 0, 7])),
    )


def random_universe(n: int, seed: int, settlement: date, as_of: datetime, max_years: int = 50) -> list[tuple[FixedRateBond, Quote]]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        bond = random_bond(rng, i, settlement, max_years)
        if rng.random() < 0.5:
            q = Quote(bond.bond_id, QuoteType.YIELD, Decimal(str(round(float(rng.uniform(-0.01, 0.20)), 6))), as_of)
        else:
            q = Quote(bond.bond_id, QuoteType.CLEAN_PRICE, Decimal(str(round(float(rng.uniform(50, 150)), 4))), as_of)
        out.append((bond, q))
    return out


def write_universe_csv(items: list[tuple[FixedRateBond, Quote]], bonds_path: Path, quotes_path: Path) -> None:
    with bonds_path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["bond_id", "face_value", "coupon_rate", "frequency", "issue_date", "maturity_date", "day_count",
                    "business_day_convention", "end_of_month", "stub", "ex_coupon_days"])
        for b, _ in items:
            w.writerow([b.bond_id, b.face_value, b.coupon_rate, b.frequency, b.issue_date, b.maturity_date, b.day_count.name,
                        b.business_day_convention.value, b.end_of_month, b.stub.value, b.ex_coupon_days])
    with quotes_path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["bond_id", "quote_type", "value", "timestamp"])
        for _, q in items:
            w.writerow([q.bond_id, q.quote_type.value, q.value, q.timestamp.isoformat()])
