"""End-to-end batch pipeline: load -> validate -> plan -> price -> verify -> write.

The pipeline is deterministic: rows are processed and written in ``bond_id``
order, outputs never contain wall-clock data (timings go to ``run_summary.json``
only), and the parity sample is chosen by position, not at random.
"""

from __future__ import annotations

import csv
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from . import pricing, vectorized
from .bond import FixedRateBond
from .calendars import BusinessCalendar
from .config import EngineConfig
from .elasticity import DemandModel
from .errors import BondPricerError, YieldOutOfRangeError
from .marketdata import Quote, QuoteType, Rejection, load_bonds, load_demand, load_holidays, load_quotes
from .parallel import plan_and_pack
from .schedule import CashFlowPlan, build_plan

log = logging.getLogger("bondpricer.pipeline")

RESULT_COLUMNS = (
    "bond_id", "settlement_date", "quote_type", "quote_value", "yield_to_maturity", "clean_price",
    "dirty_price", "accrued_interest", "macaulay_duration", "modified_duration", "convexity", "dv01",
    "yield_elasticity_of_price", "face_value", "dirty_value", "dv01_value", "ex_coupon", "cash_flow_count",
    "demand_elasticity", "demand_reference_price", "demand_quantity", "demand_change_pct_per_bp",
)  # fmt: skip


class ParityError(BondPricerError):
    """Vectorised and Decimal engines disagree beyond tolerance: results are not trusted."""

    code = "ENGINE_PARITY_FAILURE"


@dataclass
class BatchResult:
    rows: list[dict[str, Any]]
    rejections: list[Rejection]
    plans: dict[str, CashFlowPlan]
    parity: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, float] = field(default_factory=dict)


def _fmt(x: Any, places: int = 10) -> str:
    if isinstance(x, Decimal):
        return format(x.quantize(Decimal(1).scaleb(-places)), "f")
    if isinstance(x, float):
        return f"{x:.{places}f}"
    return str(x)


def _demand_fields(model: DemandModel, clean: float, mod_dur: float, convexity: float) -> dict[str, Any]:
    q0 = model.quantity(clean)
    q1 = model.demand_response_to_yield(clean, mod_dur, convexity, 1e-4)
    return {
        "demand_elasticity": model.elasticity,
        "demand_reference_price": model.reference_price,
        "demand_quantity": q0,
        "demand_change_pct_per_bp": (q1 / q0 - 1.0) * 100.0,
    }


def _target_dirty(quote: Quote, accrued: Decimal) -> Decimal:
    if quote.quote_type is QuoteType.CLEAN_PRICE:
        return quote.value + accrued
    return quote.value


def _row(bond: FixedRateBond, quote: Quote, settlement: date, ytm: float, m: dict[str, float], accrued: float,
         ex_coupon: bool, n_flows: int, model: DemandModel) -> dict[str, Any]:
    dirty = m["dirty_price"]
    clean = dirty - accrued
    face = float(bond.face_value)
    row = {
        "bond_id": bond.bond_id,
        "settlement_date": settlement.isoformat(),
        "quote_type": quote.quote_type.value,
        "quote_value": quote.value,
        "yield_to_maturity": ytm,
        "clean_price": clean,
        "dirty_price": dirty,
        "accrued_interest": accrued,
        "macaulay_duration": m["macaulay_duration"],
        "modified_duration": m["modified_duration"],
        "convexity": m["convexity"],
        "dv01": m["dv01"],
        "yield_elasticity_of_price": m["yield_elasticity"],
        "face_value": bond.face_value,
        "dirty_value": dirty * face / 100.0,
        "dv01_value": m["dv01"] * face / 100.0,
        "ex_coupon": ex_coupon,
        "cash_flow_count": n_flows,
    }
    row.update(_demand_fields(model, clean, m["modified_duration"], m["convexity"]))
    return row


_METRICS = ("dirty_price", "macaulay_duration", "modified_duration", "convexity", "dv01", "yield_elasticity")


def price_batch(
    items: Sequence[tuple[FixedRateBond, Quote]],
    settlement: date,
    calendar: BusinessCalendar,
    config: EngineConfig,
    demand: dict[str, DemandModel] | None = None,
) -> BatchResult:
    """Price ``(bond, quote)`` pairs. Never raises for a single bad bond: failures
    become rejections. Raises ``ParityError`` if the two engines disagree."""
    demand = demand or {}
    default_model = DemandModel(config.default_reference_price, config.default_reference_quantity, config.default_elasticity)
    items = sorted(items, key=lambda bq: bq[0].bond_id)
    if config.engine == "decimal":
        return _price_batch_decimal(items, settlement, calendar, config, demand, default_model)

    t0 = time.perf_counter()
    workers = config.effective_workers if len(items) >= config.parallel_min_bonds else 1
    packed, kept, errors = plan_and_pack([b for b, _ in items], settlement, calendar, workers)
    rejections = [Rejection("pricing", 0, items[i][0].bond_id, code, fld, msg) for i, code, fld, msg in errors]
    t_plan = time.perf_counter()

    quotes = [items[i][1] for i in kept]
    y = np.empty(packed.size)
    targets = np.full(packed.size, np.nan)
    for j, q in enumerate(quotes):
        if q.quote_type is QuoteType.YIELD:
            y[j] = float(q.value)
        else:
            # clean -> dirty in Decimal-exact accrued is not needed here: float accrued is
            # exact to ~1e-15 per 100, far inside the 1e-9 parity tolerance
            targets[j] = float(q.value) + (packed.accrued[j] if q.quote_type is QuoteType.CLEAN_PRICE else 0.0)
    solve_idx = np.flatnonzero(np.isfinite(targets))
    if solve_idx.size:
        solved, ok = vectorized.solve_yields(vectorized.subset(packed, solve_idx), targets[solve_idx],
                                             float(config.yield_min), float(config.yield_max))
        y[solve_idx] = solved
        for j in solve_idx[~ok]:
            bond, q = items[kept[j]]
            exc = YieldOutOfRangeError(f"no yield in [{config.yield_min}, {config.yield_max}] reproduces {q.quote_type.value} {q.value}", field="value")
            rejections.append(Rejection("pricing", 0, bond.bond_id, exc.code, exc.field, exc.message))
    finite = np.isfinite(y)
    metrics = vectorized.risk_measures(packed, np.where(finite, y, 0.0))
    t_price = time.perf_counter()

    counts = packed.counts
    cols = {k: metrics[k].tolist() for k in _METRICS}
    rows = []
    for j in np.flatnonzero(finite).tolist():
        bond, q = items[kept[j]]
        m = {k: cols[k][j] for k in _METRICS}
        rows.append(_row(bond, q, settlement, float(y[j]), m, float(packed.accrued[j]), bool(packed.ex_coupon[j]),
                         int(counts[j]), demand.get(bond.bond_id, default_model)))
    by_id = {b.bond_id: (b, q) for b, q in items}
    plans = ({r["bond_id"]: build_plan(by_id[r["bond_id"]][0], settlement, calendar) for r in rows}
             if len(rows) <= config.write_cashflows_max_bonds else {})
    parity = _parity_check(rows, by_id, settlement, calendar, config)
    t_end = time.perf_counter()
    timings = {"plan_s": t_plan - t0, "price_s": t_price - t_plan, "assemble_and_parity_s": t_end - t_price,
               "total_s": t_end - t0, "plan_workers": workers}
    return BatchResult(rows, rejections, plans, parity, timings)


def _price_batch_decimal(items, settlement, calendar, config, demand, default_model) -> BatchResult:
    """Reference path: every bond through the 34-digit Decimal engine."""
    t0 = time.perf_counter()
    rows, rejections, plans = [], [], {}
    for bond, quote in items:
        try:
            plan = build_plan(bond, settlement, calendar)
            y = quote.value if quote.quote_type is QuoteType.YIELD else pricing.solve_yield(
                plan, _target_dirty(quote, plan.accrued), config.yield_bounds, bond.coupon_rate)
            res = pricing.price_from_yield(bond, settlement, y, calendar)
        except BondPricerError as exc:
            rejections.append(Rejection("pricing", 0, bond.bond_id, exc.code, exc.field, exc.message))
            continue
        m = {"dirty_price": float(res.dirty_price), **{k: float(getattr(res.risk, k)) for k in _METRICS[1:]}}
        # clean computed in Decimal then rounded once, rather than float(dirty) - float(accrued)
        row = _row(bond, quote, settlement, float(y), m, float(plan.accrued), plan.ex_coupon, len(plan.flows),
                   demand.get(bond.bond_id, default_model))
        row["clean_price"] = float(res.clean_price)
        rows.append(row)
        if len(plans) < config.write_cashflows_max_bonds:
            plans[bond.bond_id] = plan
    if len(rows) > config.write_cashflows_max_bonds:
        plans = {}
    t1 = time.perf_counter()
    return BatchResult(rows, rejections, plans, {}, {"plan_s": 0.0, "price_s": t1 - t0, "assemble_and_parity_s": 0.0, "total_s": t1 - t0})


def _parity_check(rows, by_id, settlement, calendar, config: EngineConfig) -> dict[str, Any]:
    """Re-price an evenly spaced sample with the Decimal engine and compare."""
    n = len(rows)
    k = min(config.parity_check_sample, n)
    if k == 0:
        return {"checked": 0}
    positions = sorted({round(i * (n - 1) / max(k - 1, 1)) for i in range(k)})
    max_dp = max_dy = 0.0
    for pos in positions:
        row = rows[pos]
        bond, quote = by_id[row["bond_id"]]
        plan = build_plan(bond, settlement, calendar)
        ref_y = quote.value if quote.quote_type is QuoteType.YIELD else pricing.solve_yield(
            plan, _target_dirty(quote, plan.accrued), config.yield_bounds, bond.coupon_rate
        )
        ref_dirty = pricing.dirty_price(plan, ref_y)
        max_dp = max(max_dp, abs(float(ref_dirty - Decimal(repr(row["dirty_price"])))))
        max_dy = max(max_dy, abs(float(ref_y - Decimal(repr(row["yield_to_maturity"])))))
    result = {"checked": len(positions), "max_abs_dirty_price_diff": max_dp, "max_abs_yield_diff": max_dy,
              "tolerance_price": config.parity_tolerance_price, "tolerance_yield": config.parity_tolerance_yield}
    if max_dp > config.parity_tolerance_price or max_dy > config.parity_tolerance_yield:
        raise ParityError(f"vectorised engine disagrees with Decimal reference: {result}")
    return result


def run(
    bonds_path: str | Path,
    quotes_path: str | Path,
    as_of: datetime,
    out_dir: str | Path,
    config: EngineConfig,
    holidays_path: str | Path | None = None,
    demand_path: str | Path | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    bonds, rej_b = load_bonds(bonds_path)
    holidays, rej_h = load_holidays(holidays_path)
    demand, rej_d = load_demand(demand_path)
    quotes, rej_q = load_quotes(quotes_path, bonds, as_of, config)
    calendar = BusinessCalendar.from_holidays(holidays, config.weekend)
    settlement = calendar.add_business_days(as_of.date(), config.settlement_days)
    unquoted = sorted(set(bonds) - set(quotes))
    t_load = time.perf_counter()
    log.info("loaded", extra={"bonds": len(bonds), "quotes": len(quotes), "settlement": settlement.isoformat()})

    batch = price_batch([(bonds[b], quotes[b]) for b in quotes], settlement, calendar, config, demand)
    rejections = rej_b + rej_h + rej_d + rej_q + batch.rejections + [
        Rejection("quotes", 0, b, "NO_VALID_QUOTE", None, "bond has no usable quote; not priced") for b in unquoted
    ]
    rejections.sort(key=lambda r: (r.source, r.bond_id, r.row, r.code))

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _write_results(out, batch.rows)
    _write_rejections(out / "rejections.csv", rejections)
    if len(batch.plans) <= config.write_cashflows_max_bonds:
        _write_cashflows(out / "cashflows.csv", batch.plans, bonds)
    summary = {
        "as_of": as_of.isoformat(),
        "settlement_date": settlement.isoformat(),
        "engine": config.engine,
        "bonds_loaded": len(bonds),
        "bonds_priced": len(batch.rows),
        "rejections": len(rejections),
        "rejections_by_code": _count(r.code for r in rejections),
        "parity_check": batch.parity,
        "timings_s": {"load": t_load - t0, **batch.timings, "end_to_end": time.perf_counter() - t0},
        "config": {k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(config).items()},
    }
    (out / "run_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, default=str) + "\n")
    log.info("done", extra={"priced": len(batch.rows), "rejected": len(rejections)})
    return summary


def _count(codes) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in codes:
        out[c] = out.get(c, 0) + 1
    return dict(sorted(out.items()))


def _write_results(out: Path, rows: list[dict[str, Any]]) -> None:
    with (out / "results.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS, lineterminator="\n")
        w.writeheader()
        for row in rows:
            w.writerow({k: _fmt(row[k]) for k in RESULT_COLUMNS})
    payload = [{k: _fmt(row[k]) for k in RESULT_COLUMNS} for row in rows]
    (out / "results.json").write_text(json.dumps(payload, indent=2) + "\n")


def _safe_cell(text: str) -> str:
    """Neutralise spreadsheet formula injection in echoed, untrusted strings."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _write_rejections(path: Path, rejections: list[Rejection]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["source", "row", "bond_id", "code", "field", "message"])
        for r in rejections:
            w.writerow([r.source, r.row, _safe_cell(r.bond_id), r.code, r.field or "", _safe_cell(r.message)])


def _write_cashflows(path: Path, plans: dict[str, CashFlowPlan], bonds: dict[str, FixedRateBond]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["bond_id", "accrual_start", "accrual_end", "payment_date", "coupon_per_100", "principal_per_100", "periods", "coupon_amount", "principal_amount"])
        for bond_id in sorted(plans):
            scale = bonds[bond_id].face_value / 100
            for cf in plans[bond_id].flows:
                w.writerow([bond_id, cf.accrual_start, cf.accrual_end, cf.payment_date, _fmt(cf.coupon), _fmt(cf.principal),
                            _fmt(cf.periods), _fmt(cf.coupon * scale), _fmt(cf.principal * scale)])
