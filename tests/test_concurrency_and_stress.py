"""Concurrency safety and stress workloads."""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal

import numpy as np
import pytest

from bondpricer import pricing, vectorized
from bondpricer.calendars import WEEKENDS_ONLY
from bondpricer.config import EngineConfig
from bondpricer.pipeline import price_batch
from bondpricer.schedule import build_plan
from bondpricer.synthetic import random_universe
from conftest import make_bond

SETTLE = date(2026, 12, 7)
AS_OF = datetime(2026, 12, 4, tzinfo=timezone.utc)


def _price_one(args):
    bond, y = args
    return pricing.price_from_yield(bond, SETTLE, y)


def test_thread_safety_of_decimal_engine_and_plan_cache():
    """Decimal contexts are thread-local and build_plan's lru_cache is thread-safe:
    32 threads hammering the same bonds must reproduce the serial answers exactly."""
    items = random_universe(60, 21, SETTLE, AS_OF)
    work = [(b, Decimal("0.04") + Decimal(i) / 1000) for i, (b, _) in enumerate(items)] * 8
    build_plan.cache_clear()
    serial = [_price_one(w) for w in work]
    build_plan.cache_clear()
    with ThreadPoolExecutor(max_workers=32) as pool:
        parallel = list(pool.map(_price_one, work))
    assert parallel == serial


def test_process_pool_gives_identical_results():
    items = random_universe(40, 22, SETTLE, AS_OF)
    work = [(b, Decimal("0.05")) for b, _ in items]
    with ProcessPoolExecutor(max_workers=2) as pool:
        parallel = list(pool.map(_price_one, work))
    assert parallel == [_price_one(w) for w in work]


def test_concurrent_batches_are_isolated():
    batches = [random_universe(150, s, SETTLE, AS_OF) for s in range(6)]
    serial = [price_batch(b, SETTLE, WEEKENDS_ONLY, EngineConfig()).rows for b in batches]
    with ThreadPoolExecutor(max_workers=6) as pool:
        parallel = list(pool.map(lambda b: price_batch(b, SETTLE, WEEKENDS_ONLY, EngineConfig()).rows, batches))
    assert parallel == serial


@pytest.mark.slow
def test_stress_20k_bonds_all_finite_and_parity_checked():
    items = random_universe(20_000, 99, SETTLE, AS_OF, max_years=100)
    res = price_batch(items, SETTLE, WEEKENDS_ONLY, EngineConfig(parity_check_sample=500))
    assert len(res.rows) + len(res.rejections) == 20_000
    assert len(res.rows) > 19_000
    for r in res.rows:
        assert np.isfinite([r["dirty_price"], r["modified_duration"], r["convexity"], r["dv01"]]).all()
        assert r["dirty_price"] > 0
    assert {x.code for x in res.rejections} <= {"YIELD_OUT_OF_RANGE"}
    assert res.parity["checked"] == 500


def test_extreme_but_supported_inputs():
    century_monthly = make_bond(coupon="0.25", freq=12, dc="30/360 US", issue=date(2025, 1, 15), maturity=date(2124, 12, 15))
    plan = build_plan(century_monthly, date(2025, 1, 16))
    assert len(plan.flows) == 1199
    for y in ("-0.49", "-0.0001", "0", "1e-12", "4.99"):
        r = pricing.price_from_yield(century_monthly, date(2025, 1, 16), Decimal(y))
        assert r.dirty_price.is_finite() and r.dirty_price > 0
    p = vectorized.dirty_prices(vectorized.pack([plan]), np.array([4.99]))
    assert np.isfinite(p).all() and p[0] > 0
    tiny = make_bond(coupon="0.0001", issue=date(2026, 12, 1), maturity=date(2026, 12, 8))
    r = pricing.price_from_quote(tiny, date(2026, 12, 7), Decimal("99.999"))
    assert r.yield_to_maturity > 0


def test_multiprocess_planning_is_identical_to_serial():
    items = random_universe(6000, 23, SETTLE, AS_OF)
    serial = price_batch(items, SETTLE, WEEKENDS_ONLY, EngineConfig(workers=1))
    parallel = price_batch(items, SETTLE, WEEKENDS_ONLY, EngineConfig(workers=3, parallel_min_bonds=1))
    assert serial.timings["plan_workers"] == 1 and parallel.timings["plan_workers"] == 3
    assert parallel.rows == serial.rows
    assert [(r.bond_id, r.code) for r in parallel.rejections] == [(r.bond_id, r.code) for r in serial.rejections]


def test_concat_and_subset_round_trip():
    plans = [build_plan(b, SETTLE) for b, _ in random_universe(50, 24, SETTLE, AS_OF)]
    whole = vectorized.pack(plans)
    joined = vectorized.concat([vectorized.pack(plans[:17]), vectorized.pack(plans[17:])])
    for f in ("amounts", "periods", "owner", "starts", "frequency", "accrued", "ex_coupon"):
        assert np.array_equal(getattr(whole, f), getattr(joined, f)), f
    idx = np.array([3, 7, 49])
    sub = vectorized.subset(whole, idx)
    assert np.array_equal(sub.amounts, vectorized.pack([plans[i] for i in idx]).amounts)
