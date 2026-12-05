"""Engine configuration, loaded from TOML (stdlib ``tomllib``) with validated defaults.

Every market assumption that the assignment leaves open (settlement lag, quote
staleness, yield bounds, demand parameters, weekend days) lives here rather than
in code, so it can be changed without touching the engine.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from .errors import ValidationError


@dataclass(frozen=True)
class EngineConfig:
    settlement_days: int = 1  # T+1 business days from the valuation date
    max_quote_age_hours: float = 24.0  # older quotes are stale and rejected
    yield_min: Decimal = Decimal("-0.5")
    yield_max: Decimal = Decimal("5")
    max_price_pct: Decimal = Decimal("1000")  # quoted prices above 1000% of par are units errors
    engine: str = "vectorized"  # "vectorized" (float64 batch) or "decimal" (reference)
    parity_check_sample: int = 200  # bonds re-priced with the Decimal engine on every run
    parity_tolerance_price: float = 1e-9  # per 100 face
    parity_tolerance_yield: float = 1e-10  # decimal yield
    default_elasticity: float = -1.5
    default_reference_price: float = 100.0
    default_reference_quantity: float = 1.0  # normalised demand index
    weekend: tuple[int, ...] = field(default=(5, 6))
    write_cashflows_max_bonds: int = 1000
    workers: int = 0  # processes for cash-flow planning; 0 = one per CPU, 1 = serial
    parallel_min_bonds: int = 5000  # below this (two 2,500-bond chunks) planning stays serial

    def __post_init__(self) -> None:
        if self.settlement_days < 0:
            raise ValidationError("settlement_days must be >= 0", field="settlement_days")
        if self.max_quote_age_hours <= 0:
            raise ValidationError("max_quote_age_hours must be > 0", field="max_quote_age_hours")
        if not self.yield_min < self.yield_max:
            raise ValidationError("yield_min must be < yield_max", field="yield_min")
        if self.yield_min <= -1:
            raise ValidationError("yield_min must be > -1 (-100%)", field="yield_min")
        if self.engine not in {"vectorized", "decimal"}:
            raise ValidationError("engine must be 'vectorized' or 'decimal'", field="engine")
        if self.workers < 0:
            raise ValidationError("workers must be >= 0 (0 = one per CPU)", field="workers")
        if self.parity_check_sample < 0:
            raise ValidationError("parity_check_sample must be >= 0", field="parity_check_sample")
        if self.default_elasticity >= 0:
            raise ValidationError("default_elasticity must be negative", field="default_elasticity")
        if not set(self.weekend) <= set(range(7)) or len(set(self.weekend)) >= 7:
            raise ValidationError("weekend must be 0..6 and leave at least one business day", field="weekend")

    @property
    def effective_workers(self) -> int:
        return self.workers or (os.cpu_count() or 1)

    @property
    def yield_bounds(self) -> tuple[Decimal, Decimal]:
        return self.yield_min, self.yield_max

    def with_overrides(self, **overrides: Any) -> "EngineConfig":
        return replace(self, **{k: v for k, v in overrides.items() if v is not None})


_DECIMAL_FIELDS = {"yield_min", "yield_max", "max_price_pct"}


def load_config(path: str | Path | None) -> EngineConfig:
    if path is None:
        return EngineConfig()
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    flat: dict[str, Any] = {}
    for section in raw.values():
        if isinstance(section, dict):
            flat.update(section)
    known = {f.name for f in fields(EngineConfig)}
    unknown = set(flat) - known
    if unknown:
        raise ValidationError(f"unknown config key(s): {', '.join(sorted(unknown))}")
    for key in _DECIMAL_FIELDS & set(flat):
        flat[key] = Decimal(str(flat[key]))
    if "weekend" in flat:
        flat["weekend"] = tuple(flat["weekend"])
    return EngineConfig(**flat)
