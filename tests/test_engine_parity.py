"""Exact numerical parity: vectorised float64 batch engine vs Decimal reference engine.

Tolerance 1e-9 per 100 face: the float64 error bound for <=1,201 positive terms is
~1.3e-11 (see vectorized.py), so 1e-9 leaves two orders of headroom while still
being 5 orders tighter than a 0.0001 price tick.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bondpricer import pricing, vectorized
from bondpricer.errors import YieldOutOfRangeError
from bondpricer.schedule import build_plan
from bondpricer.synthetic import random_universe
from strategies import bonds_with_settlement

AS_OF = datetime(2026, 12, 4, 17, tzinfo=timezone.utc)
SETTLE = date(2026, 12, 7)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_batch_prices_and_risk_match_reference(seed):
    items = random_universe(400, seed, SETTLE, AS_OF)
    plans = [build_plan(b, SETTLE) for b, _ in items]
    ys = [Decimal(str(round(0.001 + 0.0003 * i, 6))) for i in range(len(plans))]
    packed = vectorized.pack(plans)
    m = vectorized.risk_measures(packed, np.array([float(y) for y in ys]))
    for i, (plan, y) in enumerate(zip(plans, ys)):
        ref = pricing.risk_measures(plan, y)
        assert abs(float(pricing.dirty_price(plan, y)) - m["dirty_price"][i]) < 1e-9
        assert abs(float(ref.modified_duration) - m["modified_duration"][i]) < 1e-9
        assert abs(float(ref.convexity) - m["convexity"][i]) < 1e-7 * max(1.0, float(ref.convexity))
        assert abs(float(ref.dv01) - m["dv01"][i]) < 1e-12


@pytest.mark.parametrize("seed", [11, 12])
def test_batch_yield_solver_matches_reference(seed):
    items = random_universe(300, seed, SETTLE, AS_OF)
    plans = [build_plan(b, SETTLE) for b, _ in items]
    targets = [Decimal(str(round(60 + (i * 7.31) % 80, 4))) + p.accrued for i, p in enumerate(plans)]
    packed = vectorized.pack(plans)
    y_vec, ok = vectorized.solve_yields(packed, np.array([float(t) for t in targets]))
    assert ok.sum() > 0.9 * len(plans)
    for i, (plan, t) in enumerate(zip(plans, targets)):
        if not ok[i]:  # e.g. a one-month bond quoted at 131: both engines must refuse it
            with pytest.raises(YieldOutOfRangeError):
                pricing.solve_yield(plan, t)
            continue
        y_ref = pricing.solve_yield(plan, t)
        assert abs(float(y_ref) - y_vec[i]) < 1e-10


@settings(max_examples=200, deadline=None)
@given(st.lists(bonds_with_settlement(), min_size=1, max_size=8), st.floats(min_value=-0.1, max_value=1.0))
def test_parity_on_random_batches(batch, y):
    plans = [build_plan(b, s) for b, s in batch]
    packed = vectorized.pack(plans)
    p = vectorized.dirty_prices(packed, np.full(len(plans), y))
    for i, plan in enumerate(plans):
        assert abs(float(pricing.dirty_price(plan, Decimal(repr(y)))) - p[i]) < 1e-9


def test_out_of_range_prices_flagged_not_guessed():
    items = random_universe(5, 5, SETTLE, AS_OF)
    packed = vectorized.pack([build_plan(b, SETTLE) for b, _ in items])
    y, ok = vectorized.solve_yields(packed, np.array([1e-6, np.nan, -1.0, 1e9, 100.0]))
    assert list(ok[:4]) == [False] * 4 and np.isnan(y[:4]).all()
    assert ok[4] and np.isfinite(y[4])
