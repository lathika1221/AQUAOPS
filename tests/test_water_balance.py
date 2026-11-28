import numpy as np
import pytest

from physics.water import (
    TowerParams, basin_dynamics, circulation_kg_h, drift_kg_h, evaporative_fraction, ideal_blowdown, ledger, steady_state,
)


@pytest.fixture()
def tp(cfg):
    return TowerParams.from_cfg(cfg["tower"])


def _run(tp, n=3000, leak_at=None, leak=0.0, seed=0):
    r = np.random.default_rng(seed)
    e = 13000 + 3000 * np.sin(np.arange(n) / 24 * 2 * np.pi) + r.normal(0, 300, n)
    d = np.full(n, 40.0)
    lk = np.zeros(n)
    if leak_at is not None:
        lk[leak_at:] = leak
    st = steady_state(13000, 40, tp)
    return e, d, lk, st, basin_dynamics(e, d, lk, tp, st)


def test_mass_balance_every_hour(tp):
    e, d, lk, _, hy = _run(tp, leak_at=1000, leak=800)
    np.testing.assert_allclose(hy.makeup_kg_h[0], e + hy.blowdown_kg_h[0] + d + lk, rtol=1e-12)


def test_solids_balance_closes(tp):
    _, _, _, st, hy = _run(tp, leak_at=1500, leak=2000)
    accumulated = (hy.final_state.conductivity[0] - st.conductivity[0]) * tp.basin_mass_kg
    net = hy.solids_in.sum() - hy.solids_out.sum()
    assert net == pytest.approx(accumulated, abs=1e-6 * hy.solids_in.sum())


def test_coc_consistency_steady_state(tp):
    """At steady state CoC = M/(B+D+L) and B+D+L = E/(CoC-1) (drift/leak not double counted)."""
    n = 4000
    e, d, lk = np.full(n, 12000.0), np.full(n, 50.0), np.full(n, 300.0)
    hy = basin_dynamics(e, d, lk, tp, steady_state(12000, 50, tp))
    m, b = hy.makeup_kg_h[0, -1], hy.blowdown_kg_h[0, -1]
    coc_flow = m / (b + 50 + 300)
    coc_cond = hy.conductivity_us_cm[0, -1] / tp.makeup_conductivity_us_cm
    assert coc_flow == pytest.approx(coc_cond, rel=1e-6)
    assert coc_cond == pytest.approx(tp.coc_setpoint, rel=1e-3)
    assert b == pytest.approx(ideal_blowdown(12000, tp.coc_setpoint, 50, 300), rel=1e-3)
    assert b + 50 + 300 == pytest.approx(12000 / (tp.coc_setpoint - 1), rel=1e-3)


def test_ideal_blowdown_clips_and_validates():
    assert ideal_blowdown(3000, 4.0, 100, 5000) == 0.0
    with pytest.raises(ValueError):
        ideal_blowdown(1000, 1.0)


def test_leak_lowers_blowdown_not_makeup_at_steady_state(tp):
    e, d, lk, _, hy = _run(tp, n=4000, leak_at=1000, leak=1000)
    before = hy.blowdown_kg_h[0, 900:1000].mean()
    after = hy.blowdown_kg_h[0, -200:].mean()
    assert before - after == pytest.approx(1000, rel=0.05)
    net = hy.makeup_kg_h[0] - e                       # remove weather/load-driven evaporation
    assert net[-200:].mean() == pytest.approx(net[900:1000].mean(), abs=50)   # leak masked in makeup


def test_stuck_closed_raises_conductivity(tp):
    n = 400
    e, d = np.full(n, 13000.0), np.full(n, 40.0)
    stuck = np.zeros(n, bool)
    stuck[100:300] = True
    hy = basin_dynamics(e, d, 0.0, tp, steady_state(13000, 40, tp), stuck, np.zeros(n))
    assert np.all(hy.blowdown_kg_h[0, 100:300] == 0)
    assert hy.conductivity_us_cm[0, 299] > 1.2 * hy.conductivity_us_cm[0, 99]
    assert hy.blowdown_cmd_kg_h[0, 299] > 0           # controller still commands bleed


def test_no_negative_flows(tp):
    _, _, _, _, hy = _run(tp, leak_at=10, leak=20000)    # leak bigger than all blowdown
    for x in (hy.makeup_kg_h, hy.blowdown_kg_h, hy.blowdown_cmd_kg_h, hy.conductivity_us_cm):
        assert np.all(x >= 0)
    assert np.all(drift_kg_h(np.array([0.0, 1e4]), tp) >= 0)
    assert np.all(circulation_kg_h(np.array([-5.0]), tp) == 0)
    f = evaporative_fraction(np.array([-40, 0, 25, 60.0]), tp)
    assert np.all((f >= tp.f_evap_min) & (f <= tp.f_evap_max))


def test_ledgers_identity(tp):
    e, d, lk, _, hy = _run(tp, leak_at=500, leak=400)
    led = ledger(hy.makeup_kg_h, hy.blowdown_kg_h, e, d, lk)
    assert led.withdrawal_kg == pytest.approx(led.discharge_kg + led.consumption_kg, rel=1e-12)
    assert led.consumption_kg == pytest.approx(led.evaporation_kg + led.drift_kg + led.leak_kg)
