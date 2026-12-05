"""Reproducible benchmark harness.

Every case runs in a fresh subprocess so that caches, memory high-water marks and
allocator state never leak between cases. Results (all raw runs, not just the
best) are written to benchmarks/results/. Nothing in the docs is typed by hand:
docs/PERFORMANCE.md quotes the generated results.md.

    python benchmarks/run_benchmarks.py                 # full suite (~5-10 min on 4 cores)
    python benchmarks/run_benchmarks.py --quick         # 100 / 1k / 10k only
    python benchmarks/run_benchmarks.py --baseline-src /path/to/old/src   # compare planning vs another revision
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks" / "results"
SETTLE = date(2026, 12, 7)
AS_OF = datetime(2026, 12, 4, 11, 30, tzinfo=timezone.utc)
SEED = 2026
MAX_YEARS = 30


# --------------------------------------------------------------------------- cases (run in a child)
def _universe(n: int):
    from bondpricer.synthetic import random_universe

    return random_universe(n, SEED, SETTLE, AS_OF, max_years=MAX_YEARS)


def case_batch(n: int, engine: str, workers: int, parity: int) -> dict:
    from bondpricer.calendars import WEEKENDS_ONLY
    from bondpricer.config import EngineConfig
    from bondpricer.pipeline import price_batch

    items = _universe(n)
    cfg = EngineConfig(engine=engine, workers=workers, parallel_min_bonds=1, parity_check_sample=parity,
                       write_cashflows_max_bonds=0)
    t0 = time.perf_counter()
    res = price_batch(items, SETTLE, WEEKENDS_ONLY, cfg)
    wall = time.perf_counter() - t0
    flows = sum(r["cash_flow_count"] for r in res.rows)
    return {"wall_s": wall, "priced": len(res.rows), "rejected": len(res.rejections), "cash_flows": flows,
            "bonds_per_s": n / wall, "timings": res.timings}


def case_latency(iterations: int) -> dict:
    """Single-bond latency, cold plan cache each call (worst case for a request path)."""
    import numpy as np

    from bondpricer import pricing, vectorized
    from bondpricer.marketdata import QuoteType
    from bondpricer.pricing import PriceType
    from bondpricer.schedule import build_plan

    items = _universe(iterations)
    out = {}
    for name in ("decimal_price_from_yield", "decimal_price_from_clean_price", "vectorized_single_bond"):
        samples = []
        for bond, quote in items:
            build_plan.cache_clear()
            t0 = time.perf_counter_ns()
            if name == "decimal_price_from_yield":
                y = quote.value if quote.quote_type is QuoteType.YIELD else bond.coupon_rate
                pricing.price_from_yield(bond, SETTLE, y)
            elif name == "decimal_price_from_clean_price":
                try:
                    pricing.price_from_quote(bond, SETTLE, quote.value if quote.quote_type is QuoteType.CLEAN_PRICE else _par(),
                                             PriceType.CLEAN)
                except Exception:  # noqa: BLE001 - out-of-range quotes are timed too, they are part of the workload
                    pass
            else:
                packed = vectorized.pack([build_plan(bond, SETTLE)])
                vectorized.risk_measures(packed, np.array([0.05]))
            samples.append((time.perf_counter_ns() - t0) / 1e3)
        out[name] = _percentiles(samples)
    return out


def _par():
    from decimal import Decimal

    return Decimal(100)


def case_plan_only(bonds_csv: str) -> dict:
    """Schedule generation only, from a CSV, so that another revision of src/ can be timed on identical input."""
    from bondpricer.marketdata import load_bonds
    from bondpricer.schedule import build_plan

    bonds, _ = load_bonds(bonds_csv)
    t0 = time.perf_counter()
    n_flows = 0
    for b in bonds.values():
        try:
            n_flows += len(build_plan(b, SETTLE).flows)
        except Exception:  # noqa: BLE001
            pass
    return {"wall_s": time.perf_counter() - t0, "bonds": len(bonds), "cash_flows": n_flows}


def _percentiles(samples_us: list[float]) -> dict:
    s = sorted(samples_us)

    def pct(p: float) -> float:
        return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]

    return {"n": len(s), "p50_us": pct(50), "p95_us": pct(95), "p99_us": pct(99), "mean_us": statistics.fmean(s),
            "max_us": s[-1]}


def _child_main(spec: dict) -> None:
    kind = spec.pop("kind")
    result = {"case_batch": case_batch, "case_latency": case_latency, "case_plan_only": case_plan_only}[kind](**spec)
    result["max_rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(json.dumps(result))


# --------------------------------------------------------------------------- driver
def _run_child(spec: dict, src: Path = ROOT / "src") -> dict:
    env = {**os.environ, "PYTHONPATH": str(src)}
    proc = subprocess.run([sys.executable, __file__, "--child", json.dumps(spec)], capture_output=True, text=True, env=env,
                          timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def environment() -> dict:
    import numpy

    cpu = platform.processor()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    mem_gb = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                mem_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    in_docker = Path("/.dockerenv").exists()
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "numpy": numpy.__version__, "os": platform.platform(), "cpu": cpu, "logical_cpus": os.cpu_count(),
            "memory_gb": mem_gb, "in_docker": in_docker, "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--child")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--baseline-src", help="src/ directory of another revision to time schedule generation against")
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args()
    if args.child:
        _child_main(json.loads(args.child))
        return

    sizes = [100, 1000, 10_000] if args.quick else [100, 1000, 10_000, 100_000]
    cpus = os.cpu_count() or 1
    report: dict = {"environment": environment(), "dataset": {
        "generator": "bondpricer.synthetic.random_universe", "seed": SEED, "max_years_to_maturity": MAX_YEARS,
        "settlement": SETTLE.isoformat(), "mix": "all 7 day counts, f in {1,2,4,12}, 10% zero-coupon, 30% long stubs, "
        "25% of bonds with a 7-day ex-coupon period, 50% yield quotes / 50% clean-price quotes (60-140)"}, "cases": []}

    def record(label: str, spec: dict, repeats: int, src: Path = ROOT / "src") -> None:
        runs = []
        for _ in range(repeats):
            runs.append(_run_child(dict(spec), src))
            print(f"  {label}: {runs[-1].get('wall_s', 0):.3f}s", flush=True)
        report["cases"].append({"label": label, "spec": spec, "runs": runs})

    print("latency ...", flush=True)
    record("single_bond_latency", {"kind": "case_latency", "iterations": 2000}, 1)
    for n in sizes:
        print(f"batch n={n} ...", flush=True)
        reps = 1 if n >= 100_000 else args.repeats
        record(f"vectorized_serial_n{n}", {"kind": "case_batch", "n": n, "engine": "vectorized", "workers": 1, "parity": 0}, reps)
        record(f"vectorized_serial_parity200_n{n}", {"kind": "case_batch", "n": n, "engine": "vectorized", "workers": 1, "parity": 200}, 1)
        if n >= 10_000 and cpus > 1:
            record(f"vectorized_{cpus}proc_n{n}", {"kind": "case_batch", "n": n, "engine": "vectorized", "workers": cpus, "parity": 0}, reps)
        if n <= 10_000:
            record(f"decimal_reference_n{n}", {"kind": "case_batch", "n": n, "engine": "decimal", "workers": 1, "parity": 0}, 1 if n >= 10_000 else args.repeats)
        else:
            report["cases"].append({"label": f"decimal_reference_n{n}", "runs": [], "note": "NOT MEASURED (would take ~10x the 10k run)"})

    if args.baseline_src:
        from bondpricer.synthetic import write_universe_csv

        csv_dir = Path(args.out) / "_plan_input"
        csv_dir.mkdir(parents=True, exist_ok=True)
        write_universe_csv(_universe(10_000), csv_dir / "bonds.csv", csv_dir / "quotes.csv")
        print("schedule generation: baseline vs current ...", flush=True)
        record("plan_only_n10000_baseline", {"kind": "case_plan_only", "bonds_csv": str(csv_dir / "bonds.csv")}, args.repeats, Path(args.baseline_src))
        record("plan_only_n10000_current", {"kind": "case_plan_only", "bonds_csv": str(csv_dir / "bonds.csv")}, args.repeats)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = "docker" if report["environment"]["in_docker"] else "host"
    (out / f"benchmark_{tag}.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / f"benchmark_{tag}.md").write_text(render_markdown(report))
    print((out / f"benchmark_{tag}.md").read_text())


def render_markdown(report: dict) -> str:
    env = report["environment"]
    lines = ["# Benchmark results (generated by benchmarks/run_benchmarks.py; do not edit by hand)", "",
             f"* CPU: {env['cpu']} ({env['logical_cpus']} logical CPUs), RAM {env['memory_gb']} GB",
             f"* OS: {env['os']}; Python {env['python']} ({env['implementation']}); NumPy {env['numpy']}; in Docker: {env['in_docker']}",
             f"* Run at {env['timestamp_utc']}; dataset: {json.dumps(report['dataset'])}", ""]
    lat = next(c for c in report["cases"] if c["label"] == "single_bond_latency")["runs"][0]
    lines += ["## Single-bond latency (cold schedule cache, microseconds)", "", "| Path | n | p50 | p95 | p99 | mean | max |", "|---|---|---|---|---|---|---|"]
    for k, v in lat.items():
        if isinstance(v, dict):
            lines.append(f"| {k} | {v['n']} | {v['p50_us']:.0f} | {v['p95_us']:.0f} | {v['p99_us']:.0f} | {v['mean_us']:.0f} | {v['max_us']:.0f} |")
    lines += ["", "## Batch pricing (median of runs; seconds, bonds/s, peak RSS)", "",
              "| Case | runs | wall s (median) | min | max | bonds/s | plan s | price s | cash flows | priced | rejected | peak RSS MB |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in report["cases"]:
        if c["label"] == "single_bond_latency":
            continue
        if not c["runs"]:
            lines.append(f"| {c['label']} | 0 | {c.get('note', 'NOT MEASURED')} | | | | | | | | | |")
            continue
        walls = [r["wall_s"] for r in c["runs"]]
        med = statistics.median(walls)
        r0 = c["runs"][walls.index(sorted(walls)[len(walls) // 2])]
        t = r0.get("timings", {})
        lines.append(
            f"| {c['label']} | {len(walls)} | {med:.3f} | {min(walls):.3f} | {max(walls):.3f} | "
            f"{(r0.get('bonds') or c['spec'].get('n', 0)) / med:,.0f} | {t.get('plan_s', float('nan')):.3f} | {t.get('price_s', float('nan')):.3f} | "
            f"{r0.get('cash_flows', '')} | {r0.get('priced', '')} | {r0.get('rejected', '')} | {r0['max_rss_mb']:.0f} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
