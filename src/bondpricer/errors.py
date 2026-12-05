"""Exception hierarchy for the pricing engine.

Every failure the engine can raise on bad input derives from ``BondPricerError`` and
carries a machine-readable ``code`` so that batch runs can report rejections
without parsing message strings.
"""

from __future__ import annotations


class BondPricerError(Exception):
    """Base class for all engine errors."""

    code = "ENGINE_ERROR"

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "field": self.field, "message": self.message}


class ValidationError(BondPricerError):
    """An input value violates the engine's domain rules."""

    code = "INVALID_INPUT"


class UnsupportedConventionError(ValidationError):
    """A day-count, business-day or stub convention is not supported."""

    code = "UNSUPPORTED_CONVENTION"


class SettlementError(ValidationError):
    """Settlement date is outside the bond's life (before issue, on/after maturity)."""

    code = "INVALID_SETTLEMENT"


class MarketDataError(BondPricerError):
    """Market data is malformed, inconsistent or unusable."""

    code = "BAD_MARKET_DATA"


class StaleQuoteError(MarketDataError):
    code = "STALE_QUOTE"


class FutureQuoteError(MarketDataError):
    code = "FUTURE_QUOTE"


class DuplicateQuoteError(MarketDataError):
    code = "CONFLICTING_QUOTES"


class ConvergenceError(BondPricerError):
    """The yield solver could not find a root to the required tolerance."""

    code = "NO_CONVERGENCE"


class YieldOutOfRangeError(ConvergenceError):
    """No yield inside the supported range reproduces the quoted price."""

    code = "YIELD_OUT_OF_RANGE"
