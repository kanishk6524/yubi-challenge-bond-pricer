"""Vectorised float64 batch engine.

Cash-flow plans of many bonds are packed into flat, CSR-style arrays
(``amounts``, ``periods`` and per-bond ``starts`` offsets), so pricing N bonds is a
handful of NumPy passes over all cash flows plus ``np.add.reduceat`` per bond,
instead of a Python loop per cash flow.

Precision: float64 has a 53-bit mantissa (~1.1e-16 relative). A price per 100 face
is a sum of at most 1,201 positive terms (100y monthly), so the worst-case
summation error is ~1,201 * 1.1e-16 * 100 ~= 1.3e-11, far inside the 1e-9 parity
tolerance against the Decimal reference engine (and ~7 orders of magnitude
below a 0.0001 price tick). The parity is enforced by tests and, at run time, by
re-pricing a sample with the Decimal engine (see ``pipeline``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .schedule import CashFlowPlan

#: Stop when the yield bracket is narrower than this. float64 spacing near a 5%
#: yield is ~7e-18, so 1e-15 is reachable yet far tighter than any quote (1e-8).
YIELD_TOL = 1e-15
MAX_ITER = 200


@dataclass(frozen=True)
class PackedPlans:
    amounts: np.ndarray  # (M,) cash-flow amounts per 100 face
    periods: np.ndarray  # (M,) discount exponents in coupon periods
    owner: np.ndarray  # (M,) index of the bond owning each cash flow
    starts: np.ndarray  # (N,) first cash-flow index of each bond
    frequency: np.ndarray  # (N,) coupons per year
    accrued: np.ndarray  # (N,) accrued interest per 100 face
    ex_coupon: np.ndarray  # (N,) bool

    @property
    def size(self) -> int:
        return int(self.starts.shape[0])

    @property
    def counts(self) -> np.ndarray:
        return np.diff(np.append(self.starts, self.amounts.shape[0]))


def pack(plans: Sequence[CashFlowPlan]) -> PackedPlans:
    counts = np.fromiter((len(p.flows) for p in plans), dtype=np.int64, count=len(plans))
    if counts.size and counts.min() == 0:
        raise ValueError("every plan must contain at least one cash flow")
    total = int(counts.sum())
    amounts = np.fromiter((float(cf.amount) for p in plans for cf in p.flows), dtype=np.float64, count=total)
    periods = np.fromiter(
        (float(p.flows[0].fraction) + cf.whole_periods for p in plans for cf in p.flows), dtype=np.float64, count=total
    )
    starts = np.zeros(len(plans), dtype=np.int64)
    if len(plans) > 1:
        np.cumsum(counts[:-1], out=starts[1:])
    return PackedPlans(
        amounts=amounts,
        periods=periods,
        owner=np.repeat(np.arange(len(plans), dtype=np.int64), counts),
        starts=starts,
        frequency=np.fromiter((p.frequency for p in plans), dtype=np.float64, count=len(plans)),
        accrued=np.fromiter((float(p.accrued) for p in plans), dtype=np.float64, count=len(plans)),
        ex_coupon=np.fromiter((p.ex_coupon for p in plans), dtype=bool, count=len(plans)),
    )


def concat(parts: Sequence[PackedPlans]) -> PackedPlans:
    """Concatenate packed batches, re-basing owner indices and offsets."""
    parts = [p for p in parts if p.size]
    if not parts:
        return pack([])
    bond_base = np.cumsum([0] + [p.size for p in parts[:-1]])
    flow_base = np.cumsum([0] + [p.amounts.shape[0] for p in parts[:-1]])
    return PackedPlans(
        amounts=np.concatenate([p.amounts for p in parts]),
        periods=np.concatenate([p.periods for p in parts]),
        owner=np.concatenate([p.owner + b for p, b in zip(parts, bond_base, strict=True)]),
        starts=np.concatenate([p.starts + f for p, f in zip(parts, flow_base, strict=True)]),
        frequency=np.concatenate([p.frequency for p in parts]),
        accrued=np.concatenate([p.accrued for p in parts]),
        ex_coupon=np.concatenate([p.ex_coupon for p in parts]),
    )


def subset(packed: PackedPlans, idx: np.ndarray) -> PackedPlans:
    """Packed arrays for the bonds at positions ``idx`` (used by the yield solver)."""
    counts = packed.counts[idx]
    flow_idx = np.concatenate([np.arange(s, s + c) for s, c in zip(packed.starts[idx], counts, strict=True)]) if len(idx) else np.array([], dtype=np.int64)
    starts = np.zeros(len(idx), dtype=np.int64)
    if len(idx) > 1:
        np.cumsum(counts[:-1], out=starts[1:])
    return PackedPlans(
        amounts=packed.amounts[flow_idx],
        periods=packed.periods[flow_idx],
        owner=np.repeat(np.arange(len(idx), dtype=np.int64), counts),
        starts=starts,
        frequency=packed.frequency[idx],
        accrued=packed.accrued[idx],
        ex_coupon=packed.ex_coupon[idx],
    )


def _base(packed: PackedPlans, y: np.ndarray) -> np.ndarray:
    return 1.0 + y / packed.frequency


def dirty_prices(packed: PackedPlans, y: np.ndarray) -> np.ndarray:
    b = _base(packed, y)
    pv = packed.amounts * np.power(b[packed.owner], -packed.periods)
    return np.add.reduceat(pv, packed.starts)


def _price_and_derivative(packed: PackedPlans, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    b = _base(packed, y)
    pv = packed.amounts * np.power(b[packed.owner], -packed.periods)
    p = np.add.reduceat(pv, packed.starts)
    s1 = np.add.reduceat(packed.periods * pv, packed.starts)
    return p, -s1 / (packed.frequency * b)


def risk_measures(packed: PackedPlans, y: np.ndarray) -> dict[str, np.ndarray]:
    f = packed.frequency
    b = _base(packed, y)
    pv = packed.amounts * np.power(b[packed.owner], -packed.periods)
    p = np.add.reduceat(pv, packed.starts)
    s1 = np.add.reduceat(packed.periods * pv, packed.starts)
    s2 = np.add.reduceat(packed.periods * (packed.periods + 1.0) * pv, packed.starts)
    modified = s1 / (f * b * p)
    return {
        "dirty_price": p,
        "macaulay_duration": s1 / (f * p),
        "modified_duration": modified,
        "convexity": s2 / (f * f * b * b * p),
        "dv01": s1 / (f * b) * 1e-4,
        "yield_elasticity": -modified * y,
    }


def solve_yields(
    packed: PackedPlans, target_dirty: np.ndarray, lo_bound: float = -0.5, hi_bound: float = 5.0
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorised safeguarded Newton (same algorithm as the Decimal engine).

    Returns ``(yields, ok)``; ``ok`` is False where no yield inside the bounds
    reproduces the price (yield set to NaN) - those are reported, never guessed.
    """
    n = packed.size
    lo = np.maximum(np.full(n, lo_bound), -packed.frequency * 0.999)
    hi = np.full(n, hi_bound)
    target = np.asarray(target_dirty, dtype=np.float64)
    ok = np.isfinite(target) & (target > 0)
    p_lo = dirty_prices(packed, lo)
    p_hi = dirty_prices(packed, hi)
    ok &= (p_lo >= target) & (p_hi <= target)
    y = np.clip(np.where(ok, 0.05, np.nan), lo, hi)
    active = ok.copy()
    for _ in range(MAX_ITER):
        if not active.any():
            break
        p, dp = _price_and_derivative(packed, np.where(active, y, 0.0))
        resid = p - target
        exact = active & (resid == 0)
        lo = np.where(active & (resid > 0), y, lo)
        hi = np.where(active & (resid < 0), y, hi)
        with np.errstate(divide="ignore", invalid="ignore"):
            newton = y - resid / dp
        use_newton = (dp != 0) & (newton > lo) & (newton < hi)
        y_next = np.where(use_newton, newton, 0.5 * (lo + hi))
        done = exact | ((hi - lo) < YIELD_TOL) | (np.abs(y_next - y) < YIELD_TOL)
        y = np.where(active & ~exact, y_next, y)
        active &= ~done
    if active.any():  # pragma: no cover - bracket guarantees convergence well within MAX_ITER
        ok &= ~active
    return np.where(ok, y, np.nan), ok
