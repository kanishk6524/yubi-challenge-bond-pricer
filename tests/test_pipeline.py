"""Integration: the end-to-end pipeline and CLI on the sample evaluation data."""

import csv
import json
import os
import random
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from bondpricer.calendars import WEEKENDS_ONLY
from bondpricer.cli import main
from bondpricer.config import EngineConfig, load_config
from bondpricer.pipeline import ParityError, price_batch, run
from bondpricer.synthetic import random_universe

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "sample_data"
AS_OF = "2026-12-04T17:00:00+05:30"


def _run(tmp_path: Path, engine: str = "vectorized") -> dict:
    cfg = load_config(ROOT / "config" / "engine.toml").with_overrides(engine=engine)
    return run(DATA / "bonds.csv", DATA / "quotes.csv", datetime.fromisoformat(AS_OF), tmp_path, cfg,
               DATA / "holidays.csv", DATA / "demand.csv")


def test_sample_run_prices_valid_bonds_and_rejects_every_bad_row(tmp_path):
    summary = _run(tmp_path)
    assert summary["settlement_date"] == "2026-12-07"
    assert summary["bonds_priced"] == 18
    codes = summary["rejections_by_code"]
    for code in ("INVALID_INPUT", "UNSUPPORTED_CONVENTION", "INVALID_SETTLEMENT", "STALE_QUOTE", "FUTURE_QUOTE",
                 "CONFLICTING_QUOTES", "BAD_MARKET_DATA", "NO_VALID_QUOTE"):
        assert codes.get(code, 0) >= 1, code
    rows = list(csv.DictReader((tmp_path / "results.csv").open()))
    ids = [r["bond_id"] for r in rows]
    assert ids == sorted(ids) and not any(i.startswith(("BAD-", "DUP-")) for i in ids)
    for r in rows:
        assert abs(float(r["clean_price"]) + float(r["accrued_interest"]) - float(r["dirty_price"])) < 1e-9
        if r["quote_type"] == "CLEAN_PRICE":
            assert abs(float(r["clean_price"]) - float(r["quote_value"])) < 1e-9
    gilt = next(r for r in rows if r["bond_id"] == "GILT-STYLE-2035")
    assert gilt["ex_coupon"] == "True" and float(gilt["accrued_interest"]) < 0
    assert summary["parity_check"]["checked"] == 18
    for name in ("results.csv", "results.json", "rejections.csv", "cashflows.csv", "run_summary.json"):
        assert (tmp_path / name).is_file()


def test_vectorized_and_decimal_engines_agree_end_to_end(tmp_path):
    _run(tmp_path / "v", "vectorized")
    _run(tmp_path / "d", "decimal")
    v = {r["bond_id"]: r for r in csv.DictReader((tmp_path / "v" / "results.csv").open())}
    d = {r["bond_id"]: r for r in csv.DictReader((tmp_path / "d" / "results.csv").open())}
    assert v.keys() == d.keys()
    for k in v:
        for col in ("dirty_price", "clean_price", "yield_to_maturity", "modified_duration", "dv01"):
            assert abs(float(v[k][col]) - float(d[k][col])) < 1e-9, (k, col)


def test_output_is_byte_identical_across_runs(tmp_path):
    _run(tmp_path / "a")
    _run(tmp_path / "b")
    for name in ("results.csv", "results.json", "rejections.csv", "cashflows.csv"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name


def test_batch_result_is_independent_of_input_order():
    as_of = datetime(2026, 12, 4, tzinfo=timezone.utc)
    items = random_universe(300, 3, date(2026, 12, 7), as_of)
    shuffled = items[:]
    random.Random(1).shuffle(shuffled)
    a = price_batch(items, date(2026, 12, 7), WEEKENDS_ONLY, EngineConfig())
    b = price_batch(shuffled, date(2026, 12, 7), WEEKENDS_ONLY, EngineConfig())
    assert a.rows == b.rows


def test_parity_failure_is_loud(monkeypatch):
    from bondpricer import vectorized

    real = vectorized.risk_measures

    def corrupted(packed, y):
        out = real(packed, y)
        out["dirty_price"] = out["dirty_price"] + 1e-6  # a silent float bug would look like this
        return out

    monkeypatch.setattr(vectorized, "risk_measures", corrupted)
    items = random_universe(20, 9, date(2026, 12, 7), datetime(2026, 12, 4, tzinfo=timezone.utc))
    with pytest.raises(ParityError):
        price_batch(items, date(2026, 12, 7), WEEKENDS_ONLY, EngineConfig())


def test_cli_run_and_price(tmp_path, capsys):
    rc = main(["--log-level", "ERROR", "run", "--bonds", str(DATA / "bonds.csv"), "--quotes", str(DATA / "quotes.csv"),
               "--as-of", AS_OF, "--out", str(tmp_path), "--holidays", str(DATA / "holidays.csv")])
    assert rc == 0
    rc = main(["price", "--coupon-rate", "0.0575", "--issue-date", "2007-11-15", "--maturity-date", "2017-11-15",
               "--day-count", "30/360 US", "--settlement", "2008-02-15", "--yield", "0.065"])
    out = capsys.readouterr().out
    assert rc == 0 and '"clean_price": "94.6343616213"' in out


def test_cli_reports_errors_with_exit_code_1(tmp_path, capsys):
    rc = main(["price", "--coupon-rate", "0.05", "--issue-date", "2020-01-01", "--maturity-date", "2030-01-01",
               "--day-count", "ACT/ACT", "--settlement", "2024-01-01", "--yield", "0.05"])
    assert rc == 1 and "UNSUPPORTED_CONVENTION" in capsys.readouterr().err
    rc = main(["run", "--bonds", str(tmp_path / "missing.csv"), "--quotes", str(DATA / "quotes.csv"), "--as-of", AS_OF])
    assert rc == 1


def test_module_entry_point_subprocess(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run([sys.executable, "-m", "bondpricer", "generate", "--n", "50", "--out", str(tmp_path)],
                          capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr
    proc = subprocess.run([sys.executable, "-m", "bondpricer", "run", "--bonds", str(tmp_path / "bonds.csv"),
                           "--quotes", str(tmp_path / "quotes.csv"), "--as-of", "2026-12-04T17:00:00+05:30",
                           "--out", str(tmp_path / "o")], capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads((tmp_path / "o" / "run_summary.json").read_text())
    assert summary["bonds_priced"] + summary["rejections"] >= 50
