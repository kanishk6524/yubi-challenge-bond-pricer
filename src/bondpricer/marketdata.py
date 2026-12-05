"""Market-data ingestion and validation (CSV).

Policy: a bad *row* is rejected with a reason and the run continues; a bad *file*
(missing, unreadable, missing required columns) aborts the run. Nothing is
silently repaired or defaulted.

Quote rules (all relative to the valuation timestamp ``as_of``):

* timestamps must be ISO-8601 **with** a UTC offset (naive times are ambiguous);
* a quote stamped after ``as_of`` is rejected (``FUTURE_QUOTE``: look-ahead);
* a quote older than ``max_quote_age_hours`` is rejected (``STALE_QUOTE``);
* several quotes for one bond: the latest wins; equal latest timestamps with
  different values are rejected (``CONFLICTING_QUOTES``) rather than picked;
* prices must be positive and <= ``max_price_pct``; yields must lie inside the
  solver bounds.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path

from .bond import FixedRateBond, to_date, to_decimal
from .config import EngineConfig
from .elasticity import DemandModel
from .errors import (
    BondPricerError,
    DuplicateQuoteError,
    FutureQuoteError,
    MarketDataError,
    StaleQuoteError,
    ValidationError,
)

BOND_COLUMNS = ("bond_id", "face_value", "coupon_rate", "frequency", "issue_date", "maturity_date", "day_count")
QUOTE_COLUMNS = ("bond_id", "quote_type", "value", "timestamp")
DEMAND_COLUMNS = ("bond_id", "reference_price", "reference_quantity", "elasticity")


class QuoteType(str, Enum):
    YIELD = "YIELD"
    CLEAN_PRICE = "CLEAN_PRICE"
    DIRTY_PRICE = "DIRTY_PRICE"


@dataclass(frozen=True)
class Quote:
    bond_id: str
    quote_type: QuoteType
    value: Decimal
    timestamp: datetime


@dataclass(frozen=True)
class Rejection:
    source: str
    row: int  # 1-based data row number (header excluded); 0 for file-level
    bond_id: str
    code: str
    field: str | None
    message: str


def _read_csv(path: str | Path, required: tuple[str, ...]) -> list[dict[str, str]]:
    path = Path(path)
    if not path.is_file():
        raise MarketDataError(f"file not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = [h.strip() for h in (reader.fieldnames or [])]
        missing = [c for c in required if c not in header]
        if missing:
            raise MarketDataError(f"{path.name}: missing required column(s): {', '.join(missing)}")
        reader.fieldnames = header
        rows = []
        for row in reader:
            if None in row:  # more cells than header columns
                row = dict(row)
                row["__extra__"] = "1"
            rows.append({k: (v.strip() if isinstance(v, str) else v) for k, v in row.items()})
        return rows


def parse_timestamp(value: str, field: str = "timestamp") -> datetime:
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} is not ISO-8601: {value!r}", field=field) from None
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValidationError(f"{field} has no UTC offset (ambiguous): {value!r}", field=field)
    return ts


def load_bonds(path: str | Path) -> tuple[dict[str, FixedRateBond], list[Rejection]]:
    bonds: dict[str, FixedRateBond] = {}
    rejections: list[Rejection] = []
    rows = _read_csv(path, BOND_COLUMNS)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.get("bond_id") or ""] = counts.get(row.get("bond_id") or "", 0) + 1
    for i, row in enumerate(rows, start=1):
        bond_id = row.get("bond_id") or ""
        try:
            if row.get("__extra__"):
                raise ValidationError("row has more cells than the header")
            if bond_id and counts[bond_id] > 1:
                # Two term sheets under one identifier: we cannot know which is right.
                raise ValidationError(
                    f"bond_id {bond_id!r} appears {counts[bond_id]} times; all copies rejected", field="bond_id"
                )
            bonds[bond_id] = FixedRateBond.from_mapping(row)
        except BondPricerError as exc:
            rejections.append(Rejection("bonds", i, bond_id, exc.code, exc.field, exc.message))
    return bonds, rejections


def load_quotes(
    path: str | Path, bonds: dict[str, FixedRateBond], as_of: datetime, config: EngineConfig
) -> tuple[dict[str, Quote], list[Rejection]]:
    rejections: list[Rejection] = []
    candidates: dict[str, list[tuple[int, Quote]]] = {}
    max_age = timedelta(hours=config.max_quote_age_hours)
    for i, row in enumerate(_read_csv(path, QUOTE_COLUMNS), start=1):
        bond_id = row.get("bond_id") or ""
        try:
            if row.get("__extra__"):
                raise ValidationError("row has more cells than the header")
            if bond_id not in bonds:
                raise MarketDataError(f"quote for unknown or rejected bond {bond_id!r}", field="bond_id")
            try:
                qtype = QuoteType(str(row.get("quote_type", "")).strip().upper())
            except ValueError:
                raise ValidationError(
                    f"quote_type must be one of {[q.value for q in QuoteType]}, got {row.get('quote_type')!r}",
                    field="quote_type",
                ) from None
            value = to_decimal(row.get("value"), "value")
            ts = parse_timestamp(row.get("timestamp") or "")
            if ts > as_of:
                raise FutureQuoteError(f"quote timestamp {ts.isoformat()} is after valuation time {as_of.isoformat()}", field="timestamp")
            if as_of - ts > max_age:
                raise StaleQuoteError(
                    f"quote is {(as_of - ts).total_seconds() / 3600:.1f}h old (limit {config.max_quote_age_hours}h)",
                    field="timestamp",
                )
            if qtype is QuoteType.YIELD:
                if not config.yield_min <= value <= config.yield_max:
                    raise ValidationError(
                        f"yield {value} outside supported range [{config.yield_min}, {config.yield_max}] "
                        "(yields are decimals: 0.05 means 5%)",
                        field="value",
                    )
            elif not 0 < value <= config.max_price_pct:
                raise ValidationError(f"price {value} must be in (0, {config.max_price_pct}] per 100 face", field="value")
            candidates.setdefault(bond_id, []).append((i, Quote(bond_id, qtype, value, ts)))
        except BondPricerError as exc:
            rejections.append(Rejection("quotes", i, bond_id, exc.code, exc.field, exc.message))

    selected: dict[str, Quote] = {}
    for bond_id, items in candidates.items():
        latest = max(q.timestamp for _, q in items)
        top = [(i, q) for i, q in items if q.timestamp == latest]
        if len({(q.quote_type, q.value) for _, q in top}) > 1:
            err = DuplicateQuoteError(
                f"{len(top)} different quotes share the latest timestamp {latest.isoformat()}", field="value"
            )
            rejections.append(Rejection("quotes", top[0][0], bond_id, err.code, err.field, err.message))
            continue
        selected[bond_id] = top[0][1]
    return selected, rejections


def load_holidays(path: str | Path | None) -> tuple[list[date], list[Rejection]]:
    if path is None:
        return [], []
    out: list[date] = []
    rejections: list[Rejection] = []
    for i, row in enumerate(_read_csv(path, ("date",)), start=1):
        try:
            out.append(to_date(row.get("date"), "date"))
        except BondPricerError as exc:
            rejections.append(Rejection("holidays", i, "", exc.code, exc.field, exc.message))
    return out, rejections


def load_demand(path: str | Path | None) -> tuple[dict[str, DemandModel], list[Rejection]]:
    if path is None:
        return {}, []
    models: dict[str, DemandModel] = {}
    rejections: list[Rejection] = []
    for i, row in enumerate(_read_csv(path, DEMAND_COLUMNS), start=1):
        bond_id = row.get("bond_id") or ""
        try:
            models[bond_id] = DemandModel(
                float(to_decimal(row.get("reference_price"), "reference_price")),
                float(to_decimal(row.get("reference_quantity"), "reference_quantity")),
                float(to_decimal(row.get("elasticity"), "elasticity")),
            )
        except BondPricerError as exc:
            rejections.append(Rejection("demand", i, bond_id, exc.code, exc.field, exc.message))
    return models, rejections
