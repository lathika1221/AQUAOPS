"""Forecasts of hourly makeup (withdrawal) water, kg/h.

* persistence:        y_hat(t+h) = y(t)
* physics:            nominal tower model on forecast inputs at t+h, then a linear
                      calibration y ~ a + b*phys fitted on the clean training year.
                      Steady-state makeup M = E * CoC/(CoC-1) (total non-evaporative
                      loss = E/(CoC-1), drift included in it).
* physics_residual:   physics forecast + persistence of the current physics residual.

Forecast inputs: IT power by persistence of the measured value at t; weather is the
REAL observed weather at t+h plus Gaussian forecast error of configured size. We
have no archived weather forecasts, so this error model is a stated assumption.
"""
from __future__ import annotations

from typing import Mapping

import numpy as np
from numpy.typing import NDArray

from detection.features import nominal_water_model
from simulation.facility import Facility

F = NDArray[np.float64]


def shift_forward(x: F, h: int) -> F:
    """Value at t+h aligned to issue time t (NaN past the end)."""
    out = np.full(len(x), np.nan)
    out[: len(x) - h] = x[h:]
    return out


def physics_makeup(p_it: F, t_db: F, t_wb: F, mode: str, fac: Facility) -> F:
    nm = nominal_water_model({"m_p_it_kw": p_it, "m_t_db_c": t_db, "m_t_wb_c": t_wb}, mode, fac)
    coc = fac.tower.coc_setpoint
    return nm["e_hat_kg_h"] * coc / (coc - 1.0)


class Forecaster:
    def __init__(self, mode: str, fac: Facility, sigma_t: Mapping[int, float], sigma_rh: Mapping[int, float]) -> None:
        self.mode, self.fac = mode, fac
        self.sigma_t, self.sigma_rh = sigma_t, sigma_rh
        self.a, self.b = 0.0, 1.0

    def fit(self, meas: Mapping[str, F]) -> "Forecaster":
        phys = physics_makeup(meas["m_p_it_kw"], meas["m_t_db_c"], meas["m_t_wb_c"], self.mode, self.fac)
        y = np.asarray(meas["m_makeup_kg_h"])
        ok = np.isfinite(phys) & np.isfinite(y)
        if np.ptp(phys[ok]) > 1e-9:
            self.b, self.a = (float(v) for v in np.polyfit(phys[ok], y[ok], 1))
        else:
            self.a, self.b = float(np.mean(y[ok])), 0.0
        return self

    def predict(self, meas: Mapping[str, F], real_weather: Mapping[str, F], h: int, rng: np.random.Generator) -> dict[str, F]:
        y = np.asarray(meas["m_makeup_kg_h"], float)
        n = len(y)
        t_db_f = shift_forward(np.asarray(real_weather["t_db_c"]), h) + rng.normal(0, self.sigma_t[h], n)
        t_wb_f = shift_forward(np.asarray(real_weather["t_wb_c"]), h) + rng.normal(0, self.sigma_t[h], n)
        t_wb_f = np.minimum(t_wb_f, t_db_f)
        p_it_f = np.asarray(meas["m_p_it_kw"], float)          # persistence of IT load
        ok = np.isfinite(t_db_f)
        phys = np.full(n, np.nan)
        phys[ok] = self.a + self.b * physics_makeup(p_it_f[ok], t_db_f[ok], t_wb_f[ok], self.mode, self.fac)
        now = self.a + self.b * physics_makeup(p_it_f, np.asarray(meas["m_t_db_c"]), np.asarray(meas["m_t_wb_c"]), self.mode, self.fac)
        return {
            "persistence": y.copy(),
            "physics": np.maximum(phys, 0.0),
            "physics_residual": np.maximum(phys + (y - now), 0.0),
        }
