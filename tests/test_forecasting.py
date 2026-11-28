import numpy as np
import pytest

from evaluation.metrics import mae, mape, wape
from forecasting.models import Forecaster, physics_makeup, shift_forward


def test_shift_forward():
    x = np.arange(5.0)
    s = shift_forward(x, 2)
    assert s[:3].tolist() == [2, 3, 4] and np.isnan(s[3:]).all()


def test_forecast_metrics():
    y = np.array([1.0, 2.0, 0.1, np.nan])
    yh = np.array([1.5, 1.0, 0.2, 3.0])
    assert mae(y, yh) == pytest.approx((0.5 + 1.0 + 0.1) / 3)
    m, cov = mape(y, yh, 0.5)
    assert m == pytest.approx((0.5 + 0.5) / 2 * 100) and cov == pytest.approx(2 / 3)
    assert wape(y, yh) == pytest.approx(1.6 / 3.1 * 100)


def test_persistence_exact_on_constant_and_physics_calibrates(fac):
    n = 24 * 30
    t = np.arange(n)
    t_db = 25 + 6 * np.sin(2 * np.pi * t / 24)
    t_wb = t_db - 8
    p_it = np.full(n, 7000.0)
    y = 1.1 * physics_makeup(p_it, t_db, t_wb, "chiller_tower", fac)
    meas = {"m_makeup_kg_h": y, "m_p_it_kw": p_it, "m_t_db_c": t_db, "m_t_wb_c": t_wb}
    f = Forecaster("chiller_tower", fac, {1: 0.0, 3: 0.0}, {1: 0.0, 3: 0.0}).fit(meas)
    assert f.b == pytest.approx(1.1, rel=1e-6)
    pr = f.predict(meas, {"t_db_c": t_db, "t_wb_c": t_wb}, 3, np.random.default_rng(0))
    actual = shift_forward(y, 3)
    assert mae(actual, pr["physics"]) < 1e-6 * y.mean()     # perfect inputs -> exact
    assert mae(actual, pr["persistence"]) > 0
    const = {**meas, "m_makeup_kg_h": np.full(n, 5000.0)}
    assert mae(shift_forward(const["m_makeup_kg_h"], 1), f.predict(const, {"t_db_c": t_db, "t_wb_c": t_wb}, 1, np.random.default_rng(0))["persistence"]) == 0
