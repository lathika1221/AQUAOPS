"""Cooling-tower water and dissolved-solids balance, and the water ledgers.

Mass balance on the tower basin + loop (level held constant by the makeup valve):
    M = E + B + D + L                                   [kg/h]
Dissolved-solids balance (evaporation E carries no solids; B, D and L leave
at basin concentration C; makeup enters at C_m):
    d(m_basin * C)/dt = M*C_m - (B + D + L)*C
At steady state the cycles of concentration are
    CoC = C/C_m = M / (B + D + L)  =>  B + D + L = E / (CoC - 1).
So the textbook relation B = E/(CoC - 1) is only correct when D = L = 0. Here
the *total* non-evaporative loss equals E/(CoC-1); drift and leaks are
subtracted from it (``ideal_blowdown``) and never added on top.

The dynamic model (``basin_dynamics``) integrates C exactly over each hour for
constant flows and uses a PI conductivity controller for the blowdown valve.
A leak therefore lowers C, the controller closes the bleed, and the makeup flow
barely changes: the leak shows up as missing blowdown, which is what the
physics-residual detector exploits.

Ledgers (kg/h):
    withdrawal  = M
    discharge   = B                (to sewer, metered)
    consumption = E + D + L = withdrawal - discharge
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
from numpy.typing import ArrayLike, NDArray

from physics.properties import latent_heat_vaporization_kj_kg
from physics.units import S_PER_H

F = NDArray[np.float64]


@dataclass(frozen=True)
class TowerParams:
    range_c: float
    f_evap_ref: float
    f_evap_ref_db_c: float
    f_evap_slope_per_c: float
    f_evap_min: float
    f_evap_max: float
    drift_fraction_of_circulation: float
    basin_volume_m3: float
    coc_setpoint: float
    makeup_conductivity_us_cm: float
    blowdown_kp_kg_h: float
    blowdown_ki_per_h: float
    blowdown_valve_max_kg_h: float
    cp_water_kj_kgk: float
    latent_heat_clip_kj_kg: tuple[float, float]

    @classmethod
    def from_cfg(cls, c: Mapping[str, Any]) -> "TowerParams":
        kw = {k: c[k] for k in cls.__dataclass_fields__}
        kw = {k: (tuple(float(x) for x in v) if isinstance(v, (list, tuple)) else float(v)) for k, v in kw.items()}
        return cls(**kw)  # type: ignore[arg-type]

    @property
    def basin_mass_kg(self) -> float:
        return self.basin_volume_m3 * 1000.0


def evaporative_fraction(t_db_c: ArrayLike, p: TowerParams) -> F:
    """Latent share of tower heat rejection; lower in cold air (more sensible transfer)."""
    f = p.f_evap_ref + p.f_evap_slope_per_c * (np.asarray(t_db_c, float) - p.f_evap_ref_db_c)
    return np.clip(f, p.f_evap_min, p.f_evap_max)


def evaporation_kg_h(q_tower_kw: ArrayLike, f_evap: ArrayLike, t_water_c: ArrayLike, p: TowerParams, dt_h: float = 1.0) -> F:
    """E = f_evap * Q_rejected * time / h_fg(T), returned as kg per hour.

    Q [kW] * dt [h] * 3600 [s/h] = kJ ; kJ / h_fg [kJ/kg] = kg ; / dt -> kg/h.
    """
    h_fg = latent_heat_vaporization_kj_kg(t_water_c, clip=p.latent_heat_clip_kj_kg)
    e_kg = np.asarray(f_evap, float) * np.asarray(q_tower_kw, float) * dt_h * S_PER_H / h_fg
    return np.maximum(e_kg / dt_h, 0.0)


def circulation_kg_h(q_tower_kw: ArrayLike, p: TowerParams) -> F:
    """Tower circulating water flow: m = Q / (cp * range)  [kW / (kJ/kg/K * K) = kg/s] -> kg/h."""
    return np.maximum(np.asarray(q_tower_kw, float), 0.0) / (p.cp_water_kj_kgk * p.range_c) * S_PER_H


def drift_kg_h(q_tower_kw: ArrayLike, p: TowerParams, mult: ArrayLike | float = 1.0) -> F:
    return p.drift_fraction_of_circulation * circulation_kg_h(q_tower_kw, p) * np.asarray(mult, float)


def ideal_blowdown(e: ArrayLike, coc: float, drift: ArrayLike = 0.0, leak: ArrayLike = 0.0) -> F:
    """Steady-state blowdown that holds ``coc``: B = max(E/(CoC-1) - D - L, 0).

    If D + L exceeds E/(CoC-1) the setpoint cannot be held (B clips at 0, CoC falls).
    """
    if coc <= 1.0:
        raise ValueError("CoC must exceed 1")
    return np.maximum(np.asarray(e, float) / (coc - 1.0) - np.asarray(drift, float) - np.asarray(leak, float), 0.0)


@dataclass
class BasinState:
    conductivity: F      # uS/cm, shape (batch,)
    integral: F          # controller integral term, kg/h


@dataclass
class HydraulicsResult:
    makeup_kg_h: F
    blowdown_kg_h: F
    blowdown_cmd_kg_h: F
    conductivity_us_cm: F      # hour-average basin conductivity
    conductivity_end: F        # end-of-hour value (state)
    integral_end: F            # controller integral at end of hour (state)
    solids_in: F               # uS/cm * kg (proportional to dissolved mass)
    solids_out: F
    final_state: BasinState


def steady_state(e: float, d: float, p: TowerParams) -> BasinState:
    b = float(ideal_blowdown(e, p.coc_setpoint, d))
    cset = p.coc_setpoint * p.makeup_conductivity_us_cm
    return BasinState(conductivity=np.array([cset]), integral=np.array([b]))


def basin_dynamics(
    e_kg_h: F,
    drift: F,
    leak: F,
    p: TowerParams,
    state: BasinState,
    stuck: NDArray[np.bool_] | None = None,
    stuck_kg_h: F | None = None,
    dt_h: float = 1.0,
) -> HydraulicsResult:
    """Integrate the basin solids balance with a PI conductivity controller.

    Arrays have shape (batch, T); ``state`` arrays have shape (batch,).
    """
    e = np.atleast_2d(np.asarray(e_kg_h, float))
    d = np.broadcast_to(np.atleast_2d(np.asarray(drift, float)), e.shape)
    lk = np.broadcast_to(np.atleast_2d(np.asarray(leak, float)), e.shape)
    nb, nt = e.shape
    st = np.zeros(e.shape, bool) if stuck is None else np.broadcast_to(np.atleast_2d(stuck), e.shape)
    sv = np.zeros(e.shape) if stuck_kg_h is None else np.broadcast_to(np.atleast_2d(np.asarray(stuck_kg_h, float)), e.shape)
    cm = p.makeup_conductivity_us_cm
    cset = p.coc_setpoint * cm
    mass = p.basin_mass_kg
    bmax = p.blowdown_valve_max_kg_h
    c = np.broadcast_to(state.conductivity, (nb,)).astype(float).copy()
    integ = np.broadcast_to(state.integral, (nb,)).astype(float).copy()
    out_m, out_b, out_cmd, out_c, out_cend, out_i, s_in, s_out = (np.empty((nb, nt)) for _ in range(8))
    for t in range(nt):
        err = c / cset - 1.0
        integ = np.clip(integ + p.blowdown_ki_per_h * p.blowdown_kp_kg_h * err * dt_h, 0.0, bmax)
        cmd = np.clip(p.blowdown_kp_kg_h * err + integ, 0.0, bmax)
        b = np.where(st[:, t], sv[:, t], cmd)
        out_flow = b + d[:, t] + lk[:, t]
        m = e[:, t] + out_flow
        a = m * cm / mass
        k = out_flow / mass
        with np.errstate(divide="ignore", invalid="ignore"):
            css = np.where(k > 0, a / np.where(k > 0, k, 1.0), np.inf)
            decay = np.exp(-k * dt_h)
            c_end = np.where(k > 0, css + (c - css) * decay, c + a * dt_h)
            c_avg = np.where(k * dt_h > 1e-12, css + (c - css) * (1.0 - decay) / np.where(k > 0, k * dt_h, 1.0), 0.5 * (c + c_end))
        out_m[:, t], out_b[:, t], out_cmd[:, t] = m, b, cmd
        out_c[:, t], out_cend[:, t], out_i[:, t] = c_avg, c_end, integ
        s_in[:, t] = m * cm * dt_h
        s_out[:, t] = out_flow * c_avg * dt_h
        c = c_end
    return HydraulicsResult(out_m, out_b, out_cmd, out_c, out_cend, out_i, s_in, s_out, BasinState(c, integ))


@dataclass
class WaterLedger:
    withdrawal_kg: float
    discharge_kg: float
    consumption_kg: float
    evaporation_kg: float
    drift_kg: float
    leak_kg: float

    def as_dict(self) -> dict[str, float]:
        return dict(self.__dict__)


def ledger(makeup: ArrayLike, blowdown: ArrayLike, e: ArrayLike, drift: ArrayLike, leak: ArrayLike, dt_h: float = 1.0) -> WaterLedger:
    """Separate withdrawal / discharge / consumption ledgers (kg over the period)."""
    w = float(np.sum(makeup) * dt_h)
    dis = float(np.sum(blowdown) * dt_h)
    ev, dr, lk = (float(np.sum(x) * dt_h) for x in (e, drift, leak))
    return WaterLedger(w, dis, ev + dr + lk, ev, dr, lk)
