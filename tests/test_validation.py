"""Adversarial and malformed inputs: every one must be rejected with a specific code."""

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from bondpricer.bond import FixedRateBond, to_decimal
from bondpricer.config import EngineConfig, load_config
from bondpricer.errors import MarketDataError, UnsupportedConventionError, ValidationError
from bondpricer.marketdata import load_bonds, load_quotes, parse_timestamp
from conftest import make_bond

GOOD = {
    "bond_id": "B1", "face_value": "100", "coupon_rate": "0.05", "frequency": "2", "issue_date": "2020-01-15",
    "maturity_date": "2030-01-15", "day_count": "ACT/ACT ICMA",
}


@pytest.mark.parametrize(
    "field,value,exc",
    [
        ("face_value", "0", ValidationError),
        ("face_value", "-100", ValidationError),
        ("face_value", "1e400", ValidationError),  # finite as Decimal, overflows float64 output
        ("face_value", "Infinity", ValidationError),
        ("coupon_rate", "nan", ValidationError),
        ("coupon_rate", "-0.0001", ValidationError),
        ("coupon_rate", "5", ValidationError),
        ("coupon_rate", "", ValidationError),
        ("coupon_rate", "5%", ValidationError),
        ("frequency", "3", ValidationError),
        ("frequency", "0", ValidationError),
        ("frequency", "2.0", ValidationError),
        ("frequency", "-2", ValidationError),
        ("issue_date", "15/01/2020", ValidationError),
        ("issue_date", "2020-13-01", ValidationError),
        ("maturity_date", "2020-01-15", ValidationError),  # equal to issue
        ("maturity_date", "2019-01-15", ValidationError),
        ("maturity_date", "2125-01-16", ValidationError),  # > 100y tenor
        ("day_count", "ACT/ACT", UnsupportedConventionError),
        ("day_count", "BUS/252", UnsupportedConventionError),
        ("bond_id", "", ValidationError),
    ],
)
def test_bad_term_sheet_fields(field, value, exc):
    row = {**GOOD, field: value}
    with pytest.raises(exc):
        FixedRateBond.from_mapping(row)


@pytest.mark.parametrize("extra", [{"stub": "MIDDLE"}, {"business_day_convention": "NEAREST"}, {"end_of_month": "maybe"}, {"ex_coupon_days": "-1"}, {"ex_coupon_days": "400"}])
def test_bad_optional_fields(extra):
    with pytest.raises(ValidationError):
        FixedRateBond.from_mapping({**GOOD, **extra})


def test_float_noise_not_introduced():
    assert to_decimal(0.1, "x") == Decimal("0.1")  # via str(), not Decimal(0.1)
    for bad in (True, None, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            to_decimal(bad, "x")


def test_bond_is_immutable():
    b = make_bond()
    with pytest.raises(AttributeError):
        b.coupon_rate = Decimal("0.07")  # type: ignore[misc]


def _write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text)
    return p


def test_missing_file_and_missing_columns_abort(tmp_path):
    with pytest.raises(MarketDataError, match="not found"):
        load_bonds(tmp_path / "nope.csv")
    p = _write(tmp_path, "b.csv", "bond_id,face_value\nX,100\n")
    with pytest.raises(MarketDataError, match="missing required column"):
        load_bonds(p)


def test_ragged_and_duplicate_rows_rejected(tmp_path):
    header = ",".join(GOOD) + "\n"
    good = ",".join(GOOD.values())
    p = _write(tmp_path, "b.csv", header + good + "\n" + good.replace("B1", "B2") + ",EXTRA\n" + good + "\n")
    bonds, rej = load_bonds(p)
    assert bonds == {}
    assert sorted(r.bond_id for r in rej) == ["B1", "B1", "B2"]


AS_OF = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)


def _quotes(tmp_path, lines, config=EngineConfig()):
    bonds = {"B1": FixedRateBond.from_mapping(GOOD)}
    p = _write(tmp_path, "q.csv", "bond_id,quote_type,value,timestamp\n" + "\n".join(lines) + "\n")
    return load_quotes(p, bonds, AS_OF, config)


@pytest.mark.parametrize(
    "line,code",
    [
        ("B1,YIELD,0.05,2026-12-04T17:00:01+00:00", "FUTURE_QUOTE"),
        ("B1,YIELD,0.05,2026-12-03T16:59:59+00:00", "STALE_QUOTE"),
        ("B1,YIELD,0.05,2026-12-04 10:00:00", "INVALID_INPUT"),
        ("B1,YIELD,0.05,yesterday", "INVALID_INPUT"),
        ("B1,YIELD,5.5,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("B1,YIELD,-0.6,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("B1,CLEAN_PRICE,0,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("B1,CLEAN_PRICE,1000.01,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("B1,CLEAN_PRICE,NaN,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("B1,MID,99,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
        ("ZZ,YIELD,0.05,2026-12-04T10:00:00+00:00", "BAD_MARKET_DATA"),
        ("B1,YIELD,,2026-12-04T10:00:00+00:00", "INVALID_INPUT"),
    ],
)
def test_bad_quotes(tmp_path, line, code):
    selected, rej = _quotes(tmp_path, [line])
    assert selected == {} and [r.code for r in rej] == [code]


def test_quote_exactly_at_age_limit_and_as_of_is_accepted(tmp_path):
    sel, rej = _quotes(tmp_path, ["B1,YIELD,0.05,2026-12-03T17:00:00+00:00"])
    assert "B1" in sel and not rej
    sel, rej = _quotes(tmp_path, ["B1,YIELD,0.05,2026-12-04T22:30:00+05:30"])  # same instant, other offset
    assert "B1" in sel and not rej


def test_latest_quote_wins_and_conflicts_rejected(tmp_path):
    sel, rej = _quotes(tmp_path, ["B1,YIELD,0.05,2026-12-04T09:00:00+00:00", "B1,YIELD,0.06,2026-12-04T10:00:00+00:00"])
    assert sel["B1"].value == Decimal("0.06") and not rej
    sel, rej = _quotes(tmp_path, ["B1,YIELD,0.05,2026-12-04T10:00:00+00:00", "B1,YIELD,0.06,2026-12-04T10:00:00+00:00"])
    assert sel == {} and [r.code for r in rej] == ["CONFLICTING_QUOTES"]
    sel, rej = _quotes(tmp_path, ["B1,YIELD,0.05,2026-12-04T10:00:00+00:00", "B1,YIELD,0.05,2026-12-04T10:00:00+00:00"])
    assert sel["B1"].value == Decimal("0.05") and not rej  # identical duplicates are harmless


def test_timestamp_requires_offset():
    with pytest.raises(ValidationError):
        parse_timestamp("2026-12-04T10:00:00")
    assert parse_timestamp("2026-12-04T10:00:00Z").utcoffset().total_seconds() == 0


def test_config_validation(tmp_path):
    with pytest.raises(ValidationError):
        EngineConfig(yield_min=Decimal("0.1"), yield_max=Decimal("0.05"))
    with pytest.raises(ValidationError):
        EngineConfig(default_elasticity=0.5)
    with pytest.raises(ValidationError):
        EngineConfig(weekend=(0, 1, 2, 3, 4, 5, 6))
    p = _write(tmp_path, "c.toml", "[x]\ntypo_key = 1\n")
    with pytest.raises(ValidationError, match="unknown config"):
        load_config(p)
    p = _write(tmp_path, "c2.toml", "[solver]\nyield_min = -0.25\n")
    assert load_config(p).yield_min == Decimal("-0.25")


def test_settlement_date_type_mismatch_rejected():
    with pytest.raises(ValidationError):
        make_bond(issue=date(2020, 1, 15), maturity=date(2020, 1, 15))


@pytest.mark.parametrize("bad_id", ["=HYPERLINK(1)", "+1", "-1", "@SUM(A1)", "x" * 65, "a\nb", "café"])
def test_bond_id_pattern_blocks_injection_and_junk(bad_id):
    with pytest.raises(ValidationError):
        FixedRateBond.from_mapping({**GOOD, "bond_id": bad_id})


def test_rejection_cells_are_neutralised(tmp_path):
    from bondpricer.marketdata import Rejection
    from bondpricer.pipeline import _write_rejections

    _write_rejections(tmp_path / "r.csv", [Rejection("quotes", 1, "=cmd()", "X", None, "-msg")])
    assert "'=cmd()" in (tmp_path / "r.csv").read_text() and "'-msg" in (tmp_path / "r.csv").read_text()
