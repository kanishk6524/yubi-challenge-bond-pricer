"""Command-line interface.

    bondpricer run      batch-price CSV inputs and write results to a directory
    bondpricer price    analytics and cash-flow table for one bond
    bondpricer generate write a seeded synthetic universe (stress / benchmark input)

Exit codes: 0 success, 1 invalid input or configuration, 2 engine parity failure.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .bond import FixedRateBond
from .calendars import BusinessCalendar
from .config import load_config
from .errors import BondPricerError
from .logging_setup import configure_logging
from .marketdata import load_holidays, parse_timestamp
from .pipeline import ParityError, run
from .pricing import PriceType, price_from_quote, price_from_yield
from .schedule import build_plan
from .synthetic import random_universe, write_universe_csv


def _cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config).with_overrides(engine=args.engine)
    summary = run(args.bonds, args.quotes, parse_timestamp(args.as_of, "as_of"), args.out, config, args.holidays, args.demand)
    print(json.dumps({k: summary[k] for k in ("settlement_date", "engine", "bonds_loaded", "bonds_priced", "rejections", "rejections_by_code", "parity_check")}, indent=2))
    print(f"results written to {args.out}/ (results.csv, results.json, rejections.csv, cashflows.csv, run_summary.json)")
    return 0


def _cmd_price(args: argparse.Namespace) -> int:
    row = {k: getattr(args, k) for k in ("bond_id", "face_value", "coupon_rate", "frequency", "issue_date", "maturity_date", "day_count", "business_day_convention", "end_of_month", "stub", "ex_coupon_days")}
    bond = FixedRateBond.from_mapping({k: ("" if v is None else str(v)) for k, v in row.items()})
    settlement = date.fromisoformat(args.settlement)
    holidays, _ = load_holidays(args.holidays)
    cal = BusinessCalendar.from_holidays(holidays)
    if (args.yield_ is None) == (args.clean_price is None):
        raise BondPricerError("give exactly one of --yield or --clean-price")
    if args.yield_ is not None:
        res = price_from_yield(bond, settlement, Decimal(args.yield_), cal)
    else:
        res = price_from_quote(bond, settlement, Decimal(args.clean_price), PriceType.CLEAN, cal)
    plan = build_plan(bond, settlement, cal)
    q = lambda x: format(x.quantize(Decimal("1e-10")), "f")  # noqa: E731
    out = {
        "bond_id": bond.bond_id, "settlement": settlement.isoformat(), "yield_to_maturity": q(res.yield_to_maturity),
        "clean_price": q(res.clean_price), "dirty_price": q(res.dirty_price), "accrued_interest": q(res.accrued_interest),
        "macaulay_duration": q(res.risk.macaulay_duration), "modified_duration": q(res.risk.modified_duration),
        "convexity": q(res.risk.convexity), "dv01": q(res.risk.dv01), "ex_coupon": res.ex_coupon,
        "cash_flows": [{"accrual_start": cf.accrual_start.isoformat(), "accrual_end": cf.accrual_end.isoformat(),
                        "payment_date": cf.payment_date.isoformat(), "coupon": q(cf.coupon), "principal": q(cf.principal),
                        "periods": q(cf.periods)} for cf in plan.flows],
    }
    print(json.dumps(out, indent=2))
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    as_of = parse_timestamp(args.as_of, "as_of")
    items = random_universe(args.n, args.seed, as_of.date(), as_of)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_universe_csv(items, out / "bonds.csv", out / "quotes.csv")
    print(f"wrote {args.n} synthetic bonds to {out}/bonds.csv and quotes to {out}/quotes.csv (seed {args.seed})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bondpricer", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="batch-price CSV inputs")
    r.add_argument("--bonds", required=True)
    r.add_argument("--quotes", required=True)
    r.add_argument("--as-of", required=True, help="valuation timestamp, ISO-8601 with UTC offset")
    r.add_argument("--out", default="output")
    r.add_argument("--config", default=None)
    r.add_argument("--holidays", default=None)
    r.add_argument("--demand", default=None)
    r.add_argument("--engine", choices=["vectorized", "decimal"], default=None)
    r.set_defaults(func=_cmd_run)

    s = sub.add_parser("price", help="analytics for a single bond")
    s.add_argument("--bond-id", dest="bond_id", default="BOND")
    s.add_argument("--face-value", dest="face_value", default="100")
    s.add_argument("--coupon-rate", dest="coupon_rate", required=True, help="decimal, e.g. 0.0575")
    s.add_argument("--frequency", default="2")
    s.add_argument("--issue-date", dest="issue_date", required=True)
    s.add_argument("--maturity-date", dest="maturity_date", required=True)
    s.add_argument("--day-count", dest="day_count", required=True)
    s.add_argument("--business-day-convention", dest="business_day_convention", default="UNADJUSTED")
    s.add_argument("--end-of-month", dest="end_of_month", default="false")
    s.add_argument("--stub", default="SHORT_FRONT")
    s.add_argument("--ex-coupon-days", dest="ex_coupon_days", default="0")
    s.add_argument("--settlement", required=True)
    s.add_argument("--holidays", default=None)
    s.add_argument("--yield", dest="yield_", default=None, help="decimal yield, e.g. 0.065")
    s.add_argument("--clean-price", dest="clean_price", default=None, help="per 100 face")
    s.set_defaults(func=_cmd_price)

    g = sub.add_parser("generate", help="write a seeded synthetic universe")
    g.add_argument("--n", type=int, default=1000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--as-of", default="2026-12-04T17:00:00+05:30")
    g.add_argument("--out", default="output/synthetic")
    g.set_defaults(func=_cmd_generate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.log_level)
    try:
        return args.func(args)
    except ParityError as exc:
        print(f"PARITY FAILURE: {exc.message}", file=sys.stderr)
        return 2
    except BondPricerError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
