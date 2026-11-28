import numpy as np
import pytest

from physics.energy import chiller_cop, chiller_tower, dry_fraction, warm_water


def _inputs(n=200, seed=1):
    r = np.random.default_rng(seed)
    p_it = r.uniform(3000, 10000, n)
    t_db = r.uniform(-5, 45, n)
    t_wb = t_db - r.uniform(0, 15, n)
    return p_it, t_db, t_wb


def test_chiller_condenser_identity(fac):
    p_it, _, t_wb = _inputs()
    en = chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c)
    np.testing.assert_allclose(en.q_condenser_kw, en.q_cooling_kw + en.w_compressor_kw)
    np.testing.assert_allclose(en.q_condenser_kw, en.q_cooling_kw * (1 + 1 / en.cop))
    assert np.all((en.cop >= fac.chiller.cop_min) & (en.cop <= fac.chiller.cop_max))


def test_chiller_first_law_closure(fac):
    """Heat in (IT + chw pump + compressor + cw pump) = heat rejected to tower water."""
    p_it, _, t_wb = _inputs()
    en = chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c)
    heat_in = en.q_it_kw + en.p_chw_pump_kw + en.w_compressor_kw + en.p_cw_pump_kw
    np.testing.assert_allclose(en.q_rejected_kw, heat_in, rtol=1e-12)
    np.testing.assert_allclose(en.q_it_kw, en.p_it_kw)    # all IT electricity becomes heat


def test_warm_water_closure_and_split(fac):
    p_it, t_db, t_wb = _inputs()
    en = warm_water(p_it, t_db, t_wb, fac.warm, fac.aux, fac.tower.range_c)
    np.testing.assert_allclose(en.w_compressor_kw, 0.0)
    np.testing.assert_allclose(en.q_rejected_kw, en.q_it_kw + en.p_chw_pump_kw + en.p_cw_pump_kw, rtol=1e-12)
    np.testing.assert_allclose(en.q_tower_kw + en.q_dry_kw, en.q_rejected_kw)
    fd = dry_fraction(t_db, fac.warm)
    assert np.all((fd >= 0) & (fd <= 1))
    assert dry_fraction(np.array([0.0]), fac.warm)[0] == 1.0
    assert dry_fraction(np.array([40.0]), fac.warm)[0] == 0.0


def test_cop_falls_with_wet_bulb(fac):
    cop, _ = chiller_cop(np.array([5.0, 15.0, 25.0, 30.0]), fac.chiller, fac.tower.range_c)
    assert np.all(np.diff(cop) <= 0)


def test_pue_is_output_not_multiplier(fac):
    """Doubling auxiliary coefficients must not change heat rejected beyond the pump heat terms."""
    p_it, _, t_wb = _inputs()
    en = chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c)
    assert np.all(en.pue_cooling_boundary > 1.0)
    np.testing.assert_allclose(en.pue_cooling_boundary, (en.p_it_kw + en.p_cooling_total_kw) / en.p_it_kw)
    # fan power leaves with the air: changing it does not change water-side heat
    en2 = chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c, fan_power_mult=2.0)
    np.testing.assert_allclose(en2.q_rejected_kw, en.q_rejected_kw)
    assert np.all(en2.p_tower_fan_kw >= en.p_tower_fan_kw)


def test_no_negative_energy_flows(fac):
    p_it, t_db, t_wb = _inputs()
    for en in (chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c),
               warm_water(p_it, t_db, t_wb, fac.warm, fac.aux, fac.tower.range_c)):
        for k in ("q_cooling_kw", "w_compressor_kw", "q_rejected_kw", "q_tower_kw", "q_dry_kw", "p_chw_pump_kw",
                  "p_cw_pump_kw", "p_tower_fan_kw", "p_dry_fan_kw"):
            assert np.all(getattr(en, k) >= 0), k


def test_warm_water_infeasible_hours_not_clamped(fac):
    """When T_wb + approach exceeds the supply setpoint the attainable temperature is reported."""
    t_db = np.array([40.0, 35.0, 10.0])
    t_wb = np.array([30.0, 25.0, 5.0])
    en = warm_water(np.full(3, 8000.0), t_db, t_wb, fac.warm, fac.aux, fac.tower.range_c)
    over = 30.0 + fac.warm.tower_approach_c - fac.warm.facility_supply_c
    assert en.supply_exceeded.tolist() == [True, False, False]
    assert en.supply_shortfall_c[0] == pytest.approx(over)
    assert en.t_supply_c[0] == pytest.approx(30.0 + fac.warm.tower_approach_c)
    assert en.t_supply_c[1] == pytest.approx(fac.warm.facility_supply_c)
    assert en.t_tower_water_c[0] == pytest.approx(en.t_supply_c[0] + fac.tower.range_c / 2)
