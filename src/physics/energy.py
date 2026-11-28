"""Facility energy balance: IT heat, cooling-loop load, chiller, heat rejection, auxiliaries.

Sign/energy conventions (all kW, hourly-average power):
* All IT electrical power becomes heat: Q_IT = P_IT (first law; no PUE multiplier).
* Q_cooling: heat removed by the facility water / chilled-water loop =
  captured IT heat + heat of the loop pumps (pump work dissipates in the water).
* Chiller: Q_condenser = Q_cooling + W_compressor = Q_cooling * (1 + 1/COP).
* Heat rejected to the tower water = Q_condenser + condenser-water pump heat.
* Tower fan and dry-cooler fan power leaves with the exhaust air (not added to water).
* A cooling-boundary PUE proxy is computed as an output only:
  (P_IT + modelled cooling power) / P_IT. It omits UPS / power-distribution losses,
  lighting and other facility overheads, so it is NOT a facility PUE.
* Thermal feasibility: the supply temperature actually attainable is reported.
  In warm-water mode it is never clamped to the setpoint; hours where the
  setpoint cannot be met are flagged and the shortfall (K) is reported.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
from numpy.typing import NDArray

F = NDArray[np.float64]
C_TO_K = 273.15


@dataclass(frozen=True)
class ChillerParams:
    evap_leaving_c: float
    tower_approach_c: float
    condenser_lift_c: float
    evaporator_offset_c: float
    carnot_efficiency: float
    cop_min: float
    cop_max: float
    min_condenser_water_c: float

    @classmethod
    def from_cfg(cls, c: Mapping[str, Any]) -> "ChillerParams":
        return cls(**{k: float(c[k]) for k in cls.__dataclass_fields__})


@dataclass(frozen=True)
class WarmWaterParams:
    facility_supply_c: float
    dry_cooler_approach_c: float
    tower_approach_c: float
    dry_partial_band_c: float

    @classmethod
    def from_cfg(cls, c: Mapping[str, Any]) -> "WarmWaterParams":
        return cls(**{k: float(c[k]) for k in cls.__dataclass_fields__})


@dataclass(frozen=True)
class AuxParams:
    chw_pump_kw_per_kw_cooling: float
    cw_pump_kw_per_kw_rejected: float
    tower_fan_kw_per_kw_rejected: float
    dry_cooler_fan_kw_per_kw: float

    @classmethod
    def from_cfg(cls, c: Mapping[str, Any]) -> "AuxParams":
        return cls(**{k: float(c[k]) for k in cls.__dataclass_fields__})


@dataclass
class EnergyResult:
    p_it_kw: F
    q_it_kw: F
    q_cooling_kw: F
    cop: F                 # NaN where no chiller
    w_compressor_kw: F
    q_condenser_kw: F      # = q_cooling + w_compressor (chiller) or q_cooling (no chiller)
    q_rejected_kw: F       # total heat leaving via dry cooler + tower
    q_tower_kw: F          # part rejected in the evaporative tower
    q_dry_kw: F            # part rejected sensibly in a dry cooler
    t_tower_water_c: F     # mean tower water temperature (for h_fg)
    p_chw_pump_kw: F
    p_cw_pump_kw: F
    p_tower_fan_kw: F
    p_dry_fan_kw: F
    supply_exceeded: NDArray[np.bool_]   # supply setpoint not achievable (thermally infeasible hour)
    t_supply_c: F                        # attainable facility/chilled-water supply temperature
    supply_shortfall_c: F                # max(attainable - setpoint, 0)

    @property
    def p_cooling_total_kw(self) -> F:
        return self.w_compressor_kw + self.p_chw_pump_kw + self.p_cw_pump_kw + self.p_tower_fan_kw + self.p_dry_fan_kw

    @property
    def pue_cooling_boundary(self) -> F:
        """(P_IT + modelled cooling power) / P_IT. Not facility PUE: no UPS/distribution/other losses."""
        return (self.p_it_kw + self.p_cooling_total_kw) / self.p_it_kw


def chiller_cop(t_wb_c: F, p: ChillerParams, range_c: float) -> tuple[F, F]:
    """COP from a fraction of the Carnot COP between refrigerant temperatures.

    Returns (COP, condenser-water-leaving-tower temperature). Condenser water
    leaves the tower at T_wb + approach, floored at ``min_condenser_water_c``.
    """
    t_cw = np.maximum(np.asarray(t_wb_c, float) + p.tower_approach_c, p.min_condenser_water_c)
    t_cond_k = t_cw + range_c + p.condenser_lift_c + C_TO_K
    t_evap_k = p.evap_leaving_c - p.evaporator_offset_c + C_TO_K
    cop = p.carnot_efficiency * t_evap_k / (t_cond_k - t_evap_k)
    return np.clip(cop, p.cop_min, p.cop_max), t_cw


def _fan_load(t_wb_c: F, approach_c: float, floor_c: float) -> F:
    """Fraction of design tower-fan power. Fans throttle when the wet bulb is far below need."""
    margin = floor_c - (t_wb_c + approach_c)
    return np.clip(1.0 - margin / 10.0, 0.2, 1.0)


def chiller_tower(
    p_it_kw: F,
    t_wb_c: F,
    p: ChillerParams,
    aux: AuxParams,
    range_c: float,
    capture: float = 1.0,
    fan_power_mult: F | float = 1.0,
) -> EnergyResult:
    """Water-cooled chiller with an evaporative cooling tower."""
    p_it = np.asarray(p_it_kw, float)
    q_it = p_it.copy()
    # Q_cool = capture*Q_IT + P_chw, with P_chw = k*Q_cool  ->  Q_cool = capture*Q_IT/(1-k)
    k = aux.chw_pump_kw_per_kw_cooling
    q_cool = capture * q_it / (1.0 - k)
    p_chw = k * q_cool
    cop, t_cw = chiller_cop(t_wb_c, p, range_c)
    w = q_cool / cop
    q_cond = q_cool + w
    p_cw = aux.cw_pump_kw_per_kw_rejected * q_cond
    q_rej = q_cond + p_cw
    fan = aux.tower_fan_kw_per_kw_rejected * q_rej * _fan_load(np.asarray(t_wb_c, float), p.tower_approach_c, p.min_condenser_water_c)
    fan = fan * np.asarray(fan_power_mult, float)
    zeros = np.zeros_like(p_it)
    return EnergyResult(
        p_it_kw=p_it, q_it_kw=q_it, q_cooling_kw=q_cool, cop=cop, w_compressor_kw=w,
        q_condenser_kw=q_cond, q_rejected_kw=q_rej, q_tower_kw=q_rej, q_dry_kw=zeros,
        t_tower_water_c=t_cw + range_c / 2.0, p_chw_pump_kw=p_chw, p_cw_pump_kw=p_cw,
        p_tower_fan_kw=fan, p_dry_fan_kw=zeros.copy(), supply_exceeded=np.zeros_like(p_it, dtype=bool),
        t_supply_c=np.full_like(p_it, p.evap_leaving_c), supply_shortfall_c=zeros.copy(),
    )


def dry_fraction(t_db_c: F, p: WarmWaterParams) -> F:
    """Share of heat rejected sensibly by the dry cooler (1 = fully dry, 0 = fully evaporative)."""
    limit = p.facility_supply_c - p.dry_cooler_approach_c
    return np.clip((limit - np.asarray(t_db_c, float)) / p.dry_partial_band_c, 0.0, 1.0)


def warm_water(
    p_it_kw: F,
    t_db_c: F,
    t_wb_c: F,
    p: WarmWaterParams,
    aux: AuxParams,
    range_c: float,
    capture: float = 1.0,
    fan_power_mult: F | float = 1.0,
) -> EnergyResult:
    """Warm-water direct-to-chip cooling, no chiller; hybrid dry cooler + evaporative tower."""
    p_it = np.asarray(p_it_kw, float)
    q_it = p_it.copy()
    k = aux.chw_pump_kw_per_kw_cooling
    q_cool = capture * q_it / (1.0 - k)
    p_chw = k * q_cool
    p_cw = aux.cw_pump_kw_per_kw_rejected * q_cool
    q_rej = q_cool + p_cw
    fd = dry_fraction(t_db_c, p)
    q_dry = fd * q_rej
    q_tower = q_rej - q_dry
    t_wb = np.asarray(t_wb_c, float)
    # Attainable supply from the evaporative path is T_wb + approach. When it is below the
    # setpoint, controls hold the setpoint; when above, the supply runs warm (shortfall).
    # Fully dry hours are feasible by construction (T_db <= setpoint - dry approach - band).
    t_attain_evap = t_wb + p.tower_approach_c
    evap_used = fd < 1.0
    shortfall = np.where(evap_used, np.maximum(t_attain_evap - p.facility_supply_c, 0.0), 0.0)
    exceeded = shortfall > 0.0
    t_supply = p.facility_supply_c + shortfall
    fan = aux.tower_fan_kw_per_kw_rejected * q_tower * np.asarray(fan_power_mult, float)
    dry_fan = aux.dry_cooler_fan_kw_per_kw * q_dry
    zeros = np.zeros_like(p_it)
    return EnergyResult(
        p_it_kw=p_it, q_it_kw=q_it, q_cooling_kw=q_cool, cop=np.full_like(p_it, np.nan),
        w_compressor_kw=zeros, q_condenser_kw=q_cool, q_rejected_kw=q_rej, q_tower_kw=q_tower,
        q_dry_kw=q_dry, t_tower_water_c=t_supply + range_c / 2.0, p_chw_pump_kw=p_chw,
        p_cw_pump_kw=p_cw, p_tower_fan_kw=fan, p_dry_fan_kw=dry_fan, supply_exceeded=exceeded,
        t_supply_c=t_supply, supply_shortfall_c=shortfall,
    )
