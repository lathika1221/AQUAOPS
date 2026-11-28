"""Ground-truth facility simulation (synthetic) on real hourly weather."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from faults.events import EventArrays
from physics.energy import AuxParams, ChillerParams, EnergyResult, WarmWaterParams, chiller_tower, warm_water
from physics.properties import latent_heat_vaporization_kj_kg, water_density_kg_m3
from physics.water import (
    BasinState,
    TowerParams,
    basin_dynamics,
    drift_kg_h,
    evaporation_kg_h,
    evaporative_fraction,
    steady_state,
)

F = NDArray[np.float64]
MODES = ("chiller_tower", "warm_water")


@dataclass(frozen=True)
class Facility:
    chiller: ChillerParams
    warm: WarmWaterParams
    aux: AuxParams
    tower: TowerParams
    it: Mapping[str, float]

    @classmethod
    def from_cfg(cls, cfg: Mapping[str, Any]) -> "Facility":
        return cls(
            ChillerParams.from_cfg(cfg["chiller"]), WarmWaterParams.from_cfg(cfg["warm_water"]),
            AuxParams.from_cfg(cfg["pumps"]), TowerParams.from_cfg(cfg["tower"]),
            {k: float(v) for k, v in cfg["facility"].items()},
        )


def it_power_kw(times_utc: pd.DatetimeIndex, local_tz: str, it: Mapping[str, float], rng: np.random.Generator) -> F:
    """Synthetic IT electrical load: mean + diurnal + weekly pattern + AR(1) noise, clipped 30-100 %."""
    loc = pd.DatetimeIndex(times_utc).tz_localize("UTC").tz_convert(local_tz)
    hour = loc.hour.to_numpy() + loc.minute.to_numpy() / 60.0
    weekday = (loc.dayofweek.to_numpy() < 5).astype(float)
    u = it["it_utilisation_mean"] + it["it_utilisation_diurnal_amp"] * np.sin(2 * np.pi * (hour - 9.0) / 24.0)
    u = u + it["it_utilisation_weekly_amp"] * (weekday - 5 / 7)
    phi, sig = it["it_utilisation_ar_phi"], it["it_utilisation_ar_sigma"]
    eps = rng.normal(0.0, sig, len(u))
    ar = np.empty(len(u))
    acc = 0.0
    for i, x in enumerate(eps):
        acc = phi * acc + x
        ar[i] = acc
    return np.clip(u + ar, 0.3, 1.0) * it["it_power_design_kw"]


def energy(mode: str, fac: Facility, p_it: F, t_db: F, t_wb: F, fan_power_mult: F | float = 1.0) -> EnergyResult:
    capture = fac.it.get("liquid_capture_fraction", 1.0)
    if mode == "chiller_tower":
        return chiller_tower(p_it, t_wb, fac.chiller, fac.aux, fac.tower.range_c, capture, fan_power_mult)
    if mode == "warm_water":
        return warm_water(p_it, t_db, t_wb, fac.warm, fac.aux, fac.tower.range_c, capture, fan_power_mult)
    raise ValueError(mode)


@dataclass
class TruthParams:
    """Facility-realisation deviations of the true plant from the nominal model."""
    f_evap_mult: F          # per-hour multiplier on nominal f_evap (bias * AR process)
    drift_mult: float


def sample_truth_params(n: int, scen: Mapping[str, Mapping[str, Any]], rng: np.random.Generator, ar_phi: float = 0.98) -> TruthParams:
    bias = 1.0 + rng.normal(0.0, scen["f_evap_bias_sigma"]["value"])
    sig = scen["f_evap_ar_sigma"]["value"] * np.sqrt(1 - ar_phi**2)
    eps = rng.normal(0.0, sig, n)
    ar = np.empty(n)
    acc = rng.normal(0.0, scen["f_evap_ar_sigma"]["value"])
    for i, x in enumerate(eps):
        acc = ar_phi * acc + x
        ar[i] = acc
    drift = float(np.exp(rng.normal(0.0, scen["drift_rate_bias_sigma"]["value"])))
    return TruthParams(f_evap_mult=bias * (1.0 + ar), drift_mult=drift)


@dataclass
class PlantInputs:
    """Fault-independent quantities for one site/mode/realisation (shape (T,))."""
    en: EnergyResult
    f_evap: F
    evap_kg_h: F
    drift_kg_h: F
    rho_kg_m3: F
    h_fg_kj_kg: F


def plant_inputs(mode: str, fac: Facility, p_it: F, t_db: F, t_wb: F, truth: TruthParams | None, ev: EventArrays | None) -> PlantInputs:
    fan_mult = 1.0 if ev is None else ev.fan_power_mult
    en = energy(mode, fac, p_it, t_db, t_wb, fan_mult)
    f = evaporative_fraction(t_db, fac.tower)
    if truth is not None:
        f = f * truth.f_evap_mult
    if ev is not None:
        f = f * ev.f_evap_mult
    f = np.clip(f, 0.0, 1.0)
    e = evaporation_kg_h(en.q_tower_kw, f, en.t_tower_water_c, fac.tower)
    d = drift_kg_h(en.q_tower_kw, fac.tower, 1.0 if truth is None else truth.drift_mult)
    rho = water_density_kg_m3(en.t_tower_water_c)
    hfg = latent_heat_vaporization_kj_kg(en.t_tower_water_c, clip=fac.tower.latent_heat_clip_kj_kg)
    return PlantInputs(en, f, e, d, rho, hfg)


def simulate_truth(
    weather: pd.DataFrame,
    mode: str,
    fac: Facility,
    p_it: F,
    truth: TruthParams | None,
    ev: EventArrays,
    state0: BasinState | None = None,
) -> tuple[pd.DataFrame, PlantInputs, Any]:
    """Full ground-truth series for one site and cooling mode."""
    t_db = weather["t_db_c"].to_numpy(float)
    t_wb = weather["t_wb_c"].to_numpy(float)
    pi = plant_inputs(mode, fac, p_it, t_db, t_wb, truth, ev)
    leak_kg = ev.leak_lph / 1000.0 * pi.rho_kg_m3    # L/h -> m3/h -> kg/h
    if state0 is None:
        warm = min(len(t_db), 24 * 14)
        state0 = steady_state(float(np.mean(pi.evap_kg_h[:warm])), float(np.mean(pi.drift_kg_h[:warm])), fac.tower)
    stuck_kg = ev.stuck_fraction * fac.tower.blowdown_valve_max_kg_h
    hy = basin_dynamics(pi.evap_kg_h, pi.drift_kg_h, leak_kg, fac.tower, state0, ev.stuck, stuck_kg)
    en = pi.en
    df = pd.DataFrame({
        "time_utc": weather["time_utc"].to_numpy(),
        "t_db_c": t_db, "rh_pct": weather["rh_pct"].to_numpy(float), "t_wb_c": t_wb,
        "p_it_kw": en.p_it_kw, "q_it_kw": en.q_it_kw, "q_cooling_kw": en.q_cooling_kw, "cop": en.cop,
        "w_compressor_kw": en.w_compressor_kw, "q_condenser_kw": en.q_condenser_kw,
        "q_rejected_kw": en.q_rejected_kw, "q_tower_kw": en.q_tower_kw, "q_dry_kw": en.q_dry_kw,
        "p_chw_pump_kw": en.p_chw_pump_kw, "p_cw_pump_kw": en.p_cw_pump_kw,
        "p_tower_fan_kw": en.p_tower_fan_kw, "p_dry_fan_kw": en.p_dry_fan_kw, "pue_cooling_boundary_proxy": en.pue_cooling_boundary,
        "supply_exceeded": en.supply_exceeded, "thermal_feasible": ~en.supply_exceeded,
        "t_supply_c": en.t_supply_c, "supply_shortfall_c": en.supply_shortfall_c, "t_tower_water_c": en.t_tower_water_c,
        "f_evap": pi.f_evap, "h_fg_kj_kg": pi.h_fg_kj_kg, "rho_kg_m3": pi.rho_kg_m3,
        "evap_kg_h": pi.evap_kg_h, "drift_kg_h": pi.drift_kg_h, "leak_kg_h": leak_kg,
        "blowdown_kg_h": hy.blowdown_kg_h[0], "blowdown_cmd_kg_h": hy.blowdown_cmd_kg_h[0],
        "makeup_kg_h": hy.makeup_kg_h[0], "conductivity_us_cm": hy.conductivity_us_cm[0],
        "conductivity_end_us_cm": hy.conductivity_end[0], "controller_integral_kg_h": hy.integral_end[0],
    })
    df["coc"] = df["conductivity_us_cm"] / fac.tower.makeup_conductivity_us_cm
    df["withdrawal_kg_h"] = df["makeup_kg_h"]
    df["discharge_kg_h"] = df["blowdown_kg_h"]
    df["consumption_kg_h"] = df["evap_kg_h"] + df["drift_kg_h"] + df["leak_kg_h"]
    df["label_fault"] = ev.label_fault
    df["label_type"] = ev.label_type
    df["label_event"] = ev.label_event
    df["mode"] = mode
    df["synthetic"] = True
    return df, pi, hy
