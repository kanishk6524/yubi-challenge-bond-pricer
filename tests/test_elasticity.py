import math

import pytest

from bondpricer.elasticity import DemandModel, arc_elasticity, fit_elasticity
from bondpricer.errors import ValidationError


def test_iso_elastic_model_has_constant_point_elasticity():
    m = DemandModel(100.0, 1000.0, -1.5)
    assert m.quantity(100.0) == 1000.0
    for p in (50.0, 99.0, 101.0, 150.0):
        h = 1e-6 * p
        num = (math.log(m.quantity(p + h)) - math.log(m.quantity(p - h))) / (math.log(p + h) - math.log(p - h))
        assert num == pytest.approx(-1.5, abs=1e-6)


def test_demand_falls_as_price_rises_and_rises_when_yields_rise():
    m = DemandModel(100.0, 1.0, -2.0)
    assert m.quantity(101) < m.quantity(100) < m.quantity(99)
    assert m.demand_response_to_yield(100.0, 7.0, 60.0, 0.0001) > m.quantity(100.0)


def test_arc_elasticity_textbook_example():
    # price 10 -> 12, quantity 100 -> 80: (-20/90)/(2/11) = -1.2222...
    assert arc_elasticity(10, 100, 12, 80) == pytest.approx(-11 / 9)
    assert arc_elasticity(12, 80, 10, 100) == pytest.approx(arc_elasticity(10, 100, 12, 80))  # symmetric


def test_fit_recovers_elasticity_from_noiseless_data():
    true = DemandModel(100.0, 500.0, -2.7)
    prices = [90.0, 95.0, 100.0, 105.0, 110.0]
    fit = fit_elasticity(prices, [true.quantity(p) for p in prices])
    assert fit.elasticity == pytest.approx(-2.7, abs=1e-12)
    assert fit.r_squared == pytest.approx(1.0)
    assert fit.model(100.0).quantity(100.0) == pytest.approx(500.0)


def test_fit_reports_uncertainty_with_noise():
    prices = [90.0, 95.0, 100.0, 105.0, 110.0, 97.0]
    noise = [1.03, 0.98, 1.01, 0.97, 1.02, 1.0]
    fit = fit_elasticity(prices, [500 * (p / 100) ** -2 * n for p, n in zip(prices, noise)])
    assert fit.standard_error > 0
    assert abs(fit.elasticity + 2) < 3 * fit.standard_error + 0.5


@pytest.mark.parametrize(
    "args",
    [(0.0, 1.0, -1.0), (100.0, 0.0, -1.0), (100.0, 1.0, 0.0), (100.0, 1.0, 0.5), (float("nan"), 1.0, -1.0)],
)
def test_invalid_models_rejected(args):
    with pytest.raises(ValidationError):
        DemandModel(*args)


def test_invalid_fits_rejected():
    with pytest.raises(ValidationError):
        fit_elasticity([100.0], [1.0])
    with pytest.raises(ValidationError):
        fit_elasticity([100.0, 100.0], [1.0, 2.0])
    with pytest.raises(ValidationError):
        fit_elasticity([100.0, -1.0], [1.0, 2.0])
    with pytest.raises(ValidationError):
        arc_elasticity(10, 1, 10, 2)
    with pytest.raises(ValidationError):
        DemandModel(100.0, 1.0, -1.0).quantity(-5)
