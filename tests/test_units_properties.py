import numpy as np
import pytest

from physics.properties import latent_heat_vaporization_kj_kg, water_density_kg_m3
from physics.units import KJ_PER_KWH, kg_to_litres, kj_to_kwh, kw_hours_to_kj, kwh_to_kj, litres_to_kg, m3_to_litres
from physics.water import TowerParams, evaporation_kg_h
from weather.psychro import stull_wet_bulb_c


def test_kwh_kj_roundtrip():
    assert KJ_PER_KWH == 3600.0
    assert kwh_to_kj(1.0) == pytest.approx(3600.0)
    assert kj_to_kwh(kwh_to_kj(12.5)) == pytest.approx(12.5)
    assert kw_hours_to_kj(10.0, 0.5) == pytest.approx(18000.0)


def test_mass_volume_conversion():
    assert kg_to_litres(1000.0, 1000.0) == pytest.approx(1000.0)
    assert kg_to_litres(995.6, 995.6) == pytest.approx(1000.0)
    assert litres_to_kg(kg_to_litres(123.4, 996.0), 996.0) == pytest.approx(123.4)
    assert m3_to_litres(1.5) == pytest.approx(1500.0)


def test_latent_heat_range_and_monotonic():
    t = np.array([20.0, 30.0, 35.0, 40.0])
    h = latent_heat_vaporization_kj_kg(t)
    assert np.all(np.diff(h) < 0)
    assert 2400 <= h[1] <= 2440 and 2400 <= h[3] <= 2430   # 30-40 C tower water
    assert latent_heat_vaporization_kj_kg(80.0, clip=(2400, 2430)) == 2400


def test_density_reference_values():
    assert water_density_kg_m3(4.0) == pytest.approx(1000.0, abs=0.05)
    assert water_density_kg_m3(30.0) == pytest.approx(995.65, abs=0.1)


def test_evaporation_dimensions(cfg):
    p = TowerParams.from_cfg(cfg["tower"])
    # 1000 kW for 1 h, all latent, at h_fg(T): E = 3.6e6 kJ / h_fg kg
    e = evaporation_kg_h(1000.0, 1.0, 30.0, p)
    assert e == pytest.approx(3.6e6 / latent_heat_vaporization_kj_kg(30.0), rel=1e-12)
    assert 1470 < e < 1490    # ~1.48 m3 per MWh of latent heat
    # dt-invariance of the hourly rate
    assert evaporation_kg_h(1000.0, 1.0, 30.0, p, dt_h=0.25) == pytest.approx(e)


def test_stull_reference():
    assert stull_wet_bulb_c(20.0, 50.0) == pytest.approx(13.7, abs=0.1)   # Stull (2011) worked example
    assert stull_wet_bulb_c(30.0, 99.0) == pytest.approx(30.0, abs=0.6)
