"""Nominal physics model applied to MEASURED inputs, and water-balance residuals.

The detector never sees the true plant parameters: it evaluates the nominal
config model (f_evap, drift, h_fg) on measured IT power and measured weather.
"""
from __future__ import annotations

from typing import Mapping

import numpy as np
from numpy.typing import NDArray

from physics.water import drift_kg_h, evaporation_kg_h, evaporative_fraction
from simulation.facility import Facility, energy

F = NDArray[np.float64]


def rolling_mean(x: F, w: int) -> F:
    """Trailing rolling mean along the last axis; first w-1 values are NaN."""
    x = np.asarray(x, float)
    if w <= 1:
        return x.copy()
    c = np.cumsum(np.concatenate([np.zeros(x.shape[:-1] + (1,)), x], axis=-1), axis=-1)
    out = np.full(x.shape, np.nan)
    out[..., w - 1:] = (c[..., w:] - c[..., :-w]) / w
    return out


def rolling_median(x: F, w: int, min_frac: float = 0.5) -> F:
    """Trailing rolling median along the last axis (NaN until min_frac*w samples exist)."""
    import pandas as pd

    x = np.asarray(x, float)
    flat = x.reshape(-1, x.shape[-1])
    med = pd.DataFrame(flat.T).rolling(w, min_periods=max(1, int(w * min_frac))).median().to_numpy().T
    return med.reshape(x.shape)


def nominal_water_model(meas: Mapping[str, F], mode: str, fac: Facility) -> dict[str, F]:
    """Expected evaporation and drift from measured IT power and site weather (kg/h)."""
    p_it = np.asarray(meas["m_p_it_kw"], float)
    t_db = np.asarray(meas["m_t_db_c"], float)
    t_wb = np.asarray(meas["m_t_wb_c"], float)
    shape = p_it.shape
    en = energy(mode, fac, p_it.ravel(), t_db.ravel(), t_wb.ravel())
    f = evaporative_fraction(t_db.ravel(), fac.tower)
    e = evaporation_kg_h(en.q_tower_kw, f, en.t_tower_water_c, fac.tower)
    d = drift_kg_h(en.q_tower_kw, fac.tower)
    return {"e_hat_kg_h": e.reshape(shape), "d_hat_kg_h": d.reshape(shape), "q_tower_hat_kw": en.q_tower_kw.reshape(shape)}


def residual_features(meas: Mapping[str, F], mode: str, fac: Facility) -> dict[str, F]:
    nm = nominal_water_model(meas, mode, fac)
    cset = fac.tower.coc_setpoint * fac.tower.makeup_conductivity_us_cm
    out = dict(meas)
    out.update(nm)
    # water balance: M - B - E_hat - D_hat = L + (measurement and model errors)
    out["r_water_kg_h"] = meas["m_makeup_kg_h"] - meas["m_blowdown_kg_h"] - nm["e_hat_kg_h"] - nm["d_hat_kg_h"]
    # valve consistency: measured blowdown vs controller command
    out["r_valve_kg_h"] = meas["m_blowdown_kg_h"] - meas["blowdown_cmd_kg_h"]
    # conductivity deviation from setpoint (relative)
    out["r_cond"] = meas["m_conductivity_us_cm"] / cset - 1.0
    out["m_net_kg_h"] = meas["m_makeup_kg_h"] - meas["m_blowdown_kg_h"]
    return out
