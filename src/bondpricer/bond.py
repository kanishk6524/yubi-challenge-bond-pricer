"""Term sheet of a fixed-rate bond, with validation at construction time.

A ``FixedRateBond`` that exists is valid: every downstream module may rely on the
invariants checked in ``__post_init__`` without re-checking them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from .calendars import BusinessDayConvention
from .daycount import DayCount, get_day_count
from .errors import UnsupportedConventionError, ValidationError

SUPPORTED_FREQUENCIES = frozenset({1, 2, 4, 12})
#: Identifiers: letters/digits first, then a conservative set. Also prevents CSV/formula
#: injection (=, +, -, @ as first character) when outputs are opened in a spreadsheet.
BOND_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\- ]{0,63}")
#: Longest supported tenor. Century bonds exist (e.g. 100y issues); beyond that the
#: engine has not been validated, so it refuses rather than extrapolates.
MAX_TENOR_YEARS = 100
#: Coupons above 100% p.a. are almost certainly a units error (5 vs 0.05).
MAX_COUPON_RATE = Decimal(1)
#: Face values are converted to float64 for currency amounts in batch output; 1e15
#: (one quadrillion) is far above any real position yet keeps ~0.1 currency-unit precision.
MAX_FACE_VALUE = Decimal("1e15")


class StubType(str, Enum):
    """How an irregular first period is handled when issue is off the coupon grid."""

    SHORT_FRONT = "SHORT_FRONT"  # first coupon on the first grid date after issue
    LONG_FRONT = "LONG_FRONT"  # first coupon on the second grid date after issue

    @classmethod
    def parse(cls, value: Any) -> "StubType":
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().upper())
        except ValueError:
            raise UnsupportedConventionError(
                f"unsupported stub type {value!r}; supported: SHORT_FRONT, LONG_FRONT", field="stub"
            ) from None


def to_decimal(value: Any, field: str) -> Decimal:
    """Strict numeric parsing: rejects NaN, infinities, booleans, blanks and floats'
    binary noise is avoided by going through ``str``."""
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field} is missing or not numeric: {value!r}", field=field)
    if isinstance(value, Decimal):
        result = value
    else:
        text = str(value).strip()
        if not text:
            raise ValidationError(f"{field} is empty", field=field)
        try:
            result = Decimal(text)
        except InvalidOperation:
            raise ValidationError(f"{field} is not a number: {value!r}", field=field) from None
    if not result.is_finite():
        raise ValidationError(f"{field} must be finite, got {value!r}", field=field)
    return result


def to_date(value: Any, field: str) -> date:
    if isinstance(value, date):
        return value
    text = str(value).strip() if value is not None else ""
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"{field} is not an ISO date (YYYY-MM-DD): {value!r}", field=field) from None


def to_bool(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n", ""}:
        return False
    raise ValidationError(f"{field} is not a boolean: {value!r}", field=field)


@dataclass(frozen=True)
class FixedRateBond:
    bond_id: str
    face_value: Decimal
    coupon_rate: Decimal  # annual rate as a decimal: 0.0575 means 5.75%
    frequency: int  # coupons per year
    issue_date: date
    maturity_date: date
    day_count: DayCount
    business_day_convention: BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    end_of_month: bool = False
    stub: StubType = StubType.SHORT_FRONT
    ex_coupon_days: int = 0  # calendar days before a coupon date in which the buyer loses it
    redemption: Decimal = Decimal(100)  # redemption amount as % of face

    def __post_init__(self) -> None:
        if not isinstance(self.bond_id, str) or not BOND_ID_PATTERN.fullmatch(self.bond_id):
            raise ValidationError(
                f"bond_id must be 1-64 chars, start with a letter or digit, and use only letters, digits, "
                f"'.', '_', ':', '/', '-', ' ' (got {self.bond_id!r})",
                field="bond_id",
            )
        for name in ("face_value", "coupon_rate", "redemption"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValidationError(f"{name} must be a finite Decimal", field=name)
        if self.face_value <= 0:
            raise ValidationError(f"face_value must be > 0, got {self.face_value}", field="face_value")
        if self.face_value > MAX_FACE_VALUE:
            raise ValidationError(f"face_value exceeds {MAX_FACE_VALUE}", field="face_value")
        if self.coupon_rate < 0:
            raise ValidationError(f"coupon_rate must be >= 0, got {self.coupon_rate}", field="coupon_rate")
        if self.coupon_rate > MAX_COUPON_RATE:
            raise ValidationError(
                f"coupon_rate {self.coupon_rate} exceeds {MAX_COUPON_RATE} (100%); "
                "rates are decimals, e.g. 0.05 for 5%",
                field="coupon_rate",
            )
        if self.redemption <= 0:
            raise ValidationError("redemption must be > 0", field="redemption")
        if isinstance(self.frequency, bool) or self.frequency not in SUPPORTED_FREQUENCIES:
            raise ValidationError(
                f"frequency must be one of {sorted(SUPPORTED_FREQUENCIES)}, got {self.frequency!r}",
                field="frequency",
            )
        if self.maturity_date <= self.issue_date:
            raise ValidationError("maturity_date must be after issue_date", field="maturity_date")
        tenor_days = (self.maturity_date - self.issue_date).days
        if tenor_days > MAX_TENOR_YEARS * 366:
            raise ValidationError(f"tenor exceeds {MAX_TENOR_YEARS} years", field="maturity_date")
        if not isinstance(self.day_count, DayCount):
            raise ValidationError("day_count must be a DayCount", field="day_count")
        if isinstance(self.ex_coupon_days, bool) or not isinstance(self.ex_coupon_days, int):
            raise ValidationError("ex_coupon_days must be an integer", field="ex_coupon_days")
        # An ex-period as long as a coupon period would make every settlement ex-coupon.
        if not 0 <= self.ex_coupon_days < 28 * (12 // self.frequency):
            raise ValidationError(
                "ex_coupon_days must be >= 0 and shorter than the coupon period", field="ex_coupon_days"
            )

    @property
    def months_per_period(self) -> int:
        return 12 // self.frequency

    @classmethod
    def from_mapping(cls, row: dict[str, Any]) -> "FixedRateBond":
        """Build from a CSV/JSON row of strings. Raises ``ValidationError`` subclasses."""
        required = ("bond_id", "face_value", "coupon_rate", "frequency", "issue_date", "maturity_date", "day_count")
        missing = [k for k in required if row.get(k) in (None, "")]
        if missing:
            raise ValidationError(f"missing required field(s): {', '.join(missing)}", field=missing[0])
        freq_raw = str(row["frequency"]).strip()
        if not freq_raw.isdigit():
            raise ValidationError(f"frequency must be an integer, got {row['frequency']!r}", field="frequency")
        ex_raw = str(row.get("ex_coupon_days") or "0").strip()
        if not ex_raw.isdigit():
            raise ValidationError(f"ex_coupon_days must be a non-negative integer, got {ex_raw!r}", field="ex_coupon_days")
        return cls(
            bond_id=str(row["bond_id"]).strip(),
            face_value=to_decimal(row["face_value"], "face_value"),
            coupon_rate=to_decimal(row["coupon_rate"], "coupon_rate"),
            frequency=int(freq_raw),
            issue_date=to_date(row["issue_date"], "issue_date"),
            maturity_date=to_date(row["maturity_date"], "maturity_date"),
            day_count=get_day_count(row["day_count"]),
            business_day_convention=BusinessDayConvention.parse(row.get("business_day_convention") or "UNADJUSTED"),
            end_of_month=to_bool(row.get("end_of_month", False), "end_of_month"),
            stub=StubType.parse(row.get("stub") or "SHORT_FRONT"),
            ex_coupon_days=int(ex_raw),
            redemption=to_decimal(row.get("redemption") or "100", "redemption"),
        )
