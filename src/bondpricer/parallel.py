"""Cash-flow planning for large batches, optionally across processes.

Profiling (docs/PERFORMANCE.md) shows schedule generation, not discounting, is
the dominant cost of a batch: it is per-cash-flow Python date arithmetic. It is
embarrassingly parallel per bond, so large batches are split into chunks that
worker processes plan *and pack* into NumPy arrays; only compact arrays travel
back to the parent (pickling millions of CashFlow objects would eat the gain).
Chunks are concatenated in input order, so the output is identical to the
serial path (asserted in tests/test_concurrency_and_stress.py).
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date

import numpy as np

from .bond import FixedRateBond
from .calendars import BusinessCalendar
from .errors import BondPricerError
from .schedule import build_plan
from .vectorized import PackedPlans, concat, pack

PlanError = tuple[int, str, str | None, str]  # (index in input, code, field, message)


def _plan_chunk(args: tuple[int, Sequence[FixedRateBond], date, BusinessCalendar]) -> tuple[PackedPlans, list[int], list[PlanError]]:
    offset, bonds, settlement, calendar = args
    plans, kept, errors = [], [], []
    for i, bond in enumerate(bonds):
        try:
            plans.append(build_plan(bond, settlement, calendar))
            kept.append(offset + i)
        except BondPricerError as exc:
            errors.append((offset + i, exc.code, exc.field, exc.message))
    return pack(plans), kept, errors


def plan_and_pack(
    bonds: Sequence[FixedRateBond],
    settlement: date,
    calendar: BusinessCalendar,
    workers: int = 1,
    chunk_size: int = 2500,
) -> tuple[PackedPlans, list[int], list[PlanError]]:
    """Plan every bond and pack the plans. Returns ``(packed, kept, errors)`` where
    ``kept`` lists the input indices that were planned, in order."""
    if workers <= 1 or len(bonds) <= chunk_size:
        return _plan_chunk((0, bonds, settlement, calendar))
    chunks = [(i, bonds[i : i + chunk_size], settlement, calendar) for i in range(0, len(bonds), chunk_size)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(_plan_chunk, chunks))  # map preserves chunk order -> deterministic
    kept = [k for _, ks, _ in parts for k in ks]
    errors = [e for _, _, es in parts for e in es]
    return concat([p for p, _, _ in parts]), kept, errors
