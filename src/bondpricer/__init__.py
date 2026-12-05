"""High-precision, deterministic fixed-rate bond pricing engine."""

from .bond import FixedRateBond, StubType
from .calendars import BusinessCalendar, BusinessDayConvention
from .daycount import get_day_count, supported_day_counts
from .errors import BondPricerError
from .pricing import PriceType, price_from_quote, price_from_yield
from .schedule import build_plan

__all__ = [
    "BondPricerError", "BusinessCalendar", "BusinessDayConvention", "FixedRateBond", "PriceType", "StubType",
    "build_plan", "get_day_count", "price_from_quote", "price_from_yield", "supported_day_counts",
]
__version__ = "1.0.0"
