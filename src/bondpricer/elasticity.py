"""Price elasticity of demand.

The assignment asks for price elasticity of demand. No order-book or demand
data is supplied, so the engine does **not** claim to know real investor
demand. It provides a transparent, configurable *model* plus a calibration
routine that fits the model to whatever (price, quantity) observations the user
supplies.

Model: constant-elasticity (iso-elastic) demand

    Q(P) = Q_ref * (P / P_ref) ** epsilon,      epsilon < 0

* ``P_ref``/``Q_ref``: a reference clean price and the demand observed there
  (e.g. last auction cut-off and allotted notional);
* ``epsilon``: point elasticity d ln Q / d ln P, constant along the curve.

Linking demand to rates through the pricing engine: for a yield move dy,
dP/P ~= -D_mod*dy + 0.5*C*dy^2, hence

    dQ/Q ~= epsilon * dP/P        (first order in dP/P)

which gives the demand response to a 1bp yield shock, ``demand_dv01``.

Calibration: ln Q = alpha + epsilon * ln P is linear, so epsilon is the OLS slope
of log-quantity on log-price. Its standard error is reported so a user can see
when the data cannot pin the elasticity down.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .errors import ValidationError


@dataclass(frozen=True)
class DemandModel:
    reference_price: float
    reference_quantity: float
    elasticity: float

    def __post_init__(self) -> None:
        for name in ("reference_price", "reference_quantity", "elasticity"):
            if not math.isfinite(getattr(self, name)):
                raise ValidationError(f"{name} must be finite", field=name)
        if self.reference_price <= 0:
            raise ValidationError("reference_price must be > 0", field="reference_price")
        if self.reference_quantity <= 0:
            raise ValidationError("reference_quantity must be > 0", field="reference_quantity")
        if self.elasticity >= 0:
            raise ValidationError(
                "elasticity must be negative (demand falls as price rises)", field="elasticity"
            )

    def quantity(self, price: float) -> float:
        if not math.isfinite(price) or price <= 0:
            raise ValidationError(f"price must be positive and finite, got {price}", field="price")
        return self.reference_quantity * (price / self.reference_price) ** self.elasticity

    def point_elasticity(self, price: float) -> float:  # noqa: ARG002 - constant by construction
        return self.elasticity

    def demand_response_to_yield(self, price: float, modified_duration: float, convexity: float, dy: float) -> float:
        """Modelled quantity after a parallel yield move ``dy`` (decimal), using the
        second-order price approximation from the pricing engine's risk measures."""
        new_price = price * (1.0 - modified_duration * dy + 0.5 * convexity * dy * dy)
        return self.quantity(new_price)


def arc_elasticity(p1: float, q1: float, p2: float, q2: float) -> float:
    """Midpoint (arc) elasticity: symmetric in the two observations."""
    for v in (p1, q1, p2, q2):
        if not math.isfinite(v) or v <= 0:
            raise ValidationError("prices and quantities must be positive and finite")
    if p1 == p2:
        raise ValidationError("arc elasticity undefined for equal prices")
    return ((q2 - q1) / ((q1 + q2) / 2)) / ((p2 - p1) / ((p1 + p2) / 2))


@dataclass(frozen=True)
class ElasticityFit:
    elasticity: float
    intercept: float
    standard_error: float  # NaN when only two points (no residual degrees of freedom)
    r_squared: float
    observations: int

    def model(self, reference_price: float) -> DemandModel:
        return DemandModel(reference_price, math.exp(self.intercept) * reference_price**self.elasticity, self.elasticity)


def fit_elasticity(prices: Sequence[float], quantities: Sequence[float]) -> ElasticityFit:
    """OLS fit of ln Q = a + e ln P."""
    if len(prices) != len(quantities):
        raise ValidationError("prices and quantities must have the same length")
    n = len(prices)
    if n < 2:
        raise ValidationError("need at least two observations to fit an elasticity")
    for v in (*prices, *quantities):
        if not math.isfinite(v) or v <= 0:
            raise ValidationError("prices and quantities must be positive and finite")
    x = [math.log(p) for p in prices]
    yv = [math.log(q) for q in quantities]
    mx, my = sum(x) / n, sum(yv) / n
    sxx = sum((xi - mx) ** 2 for xi in x)
    if sxx == 0:
        raise ValidationError("all observed prices are equal; elasticity is not identifiable")
    sxy = sum((xi - mx) * (yi - my) for xi, yi in zip(x, yv, strict=True))
    slope = sxy / sxx
    intercept = my - slope * mx
    resid = [yi - (intercept + slope * xi) for xi, yi in zip(x, yv, strict=True)]
    sse = sum(r * r for r in resid)
    syy = sum((yi - my) ** 2 for yi in yv)
    r2 = 1.0 - sse / syy if syy > 0 else 1.0
    se = math.sqrt(sse / (n - 2) / sxx) if n > 2 else float("nan")
    return ElasticityFit(slope, intercept, se, r2, n)
