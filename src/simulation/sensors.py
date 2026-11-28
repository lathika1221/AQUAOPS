"""Synthetic sensor layer: noise, calibration bias, slow drift and step changes.

Channels (prefix m_): makeup flow, blowdown flow, basin conductivity, IT power,
site dry bulb and wet bulb. ``blowdown_cmd_kg_h`` is a controller output (digital,
taken as exact). Uncertainty values come from a named scenario in the config;
each value is tagged instrument_spec_class or research_assumption.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
from numpy.typing import NDArray

F = NDArray[np.float64]
FLOW_CHANNELS = ("makeup", "blowdown")


def sv(scen: Mapping[str, Any], key: str) -> float:
    return float(scen[key]["value"])


@dataclass
class SensorBiases:
    """Static calibration errors of one facility's instruments (one draw per realisation)."""
    makeup_gain: float
    blowdown_gain: float
    cond_gain: float
    it_gain: float
    t_offset: float


def sample_biases(scen: Mapping[str, Any], rng: np.random.Generator) -> SensorBiases:
    fb = sv(scen, "flow_bias_rel_sigma")
    return SensorBiases(
        1 + rng.normal(0, fb), 1 + rng.normal(0, fb), 1 + rng.normal(0, sv(scen, "conductivity_noise_rel") / 2),
        1 + rng.normal(0, sv(scen, "it_power_noise_rel") / 2), float(rng.normal(0, sv(scen, "weather_temp_noise_c") / 2)),
    )


def _drift_and_steps(shape: tuple[int, ...], scen: Mapping[str, Any], rng: np.random.Generator) -> F:
    """Multiplicative slow drift (random walk) and random step changes along the last axis."""
    n = shape[-1]
    rw = rng.normal(0, sv(scen, "flow_drift_rw_rel_per_sqrt_day") / np.sqrt(24.0), shape).cumsum(axis=-1)
    p_step = sv(scen, "step_rate_per_year") / 8760.0
    steps = (rng.random(shape) < p_step) * rng.normal(0, sv(scen, "step_rel_sigma"), shape)
    return 1.0 + rw + steps.cumsum(axis=-1) if n else np.ones(shape)


def measure(truth: Mapping[str, F], scen: Mapping[str, Any], bias: SensorBiases, rng: np.random.Generator,
            meter_mult: F | float = 1.0) -> dict[str, F]:
    """Return measured channels. ``truth`` arrays share a shape (..., T)."""
    shape = np.shape(truth["makeup_kg_h"])
    fn = sv(scen, "flow_noise_rel")
    out: dict[str, F] = {}
    for ch, gain in (("makeup", bias.makeup_gain), ("blowdown", bias.blowdown_gain)):
        x = np.asarray(truth[f"{ch}_kg_h"], float)
        y = x * gain * _drift_and_steps(shape, scen, rng) * (1 + rng.normal(0, fn, shape))
        if ch == "makeup":
            y = y * meter_mult
        out[f"m_{ch}_kg_h"] = np.maximum(y, 0.0)
    out["m_conductivity_us_cm"] = np.asarray(truth["conductivity_us_cm"]) * bias.cond_gain * (1 + rng.normal(0, sv(scen, "conductivity_noise_rel"), shape))
    out["m_p_it_kw"] = np.asarray(truth["p_it_kw"]) * bias.it_gain * (1 + rng.normal(0, sv(scen, "it_power_noise_rel"), shape))
    tn = sv(scen, "weather_temp_noise_c")
    out["m_t_db_c"] = np.asarray(truth["t_db_c"]) + bias.t_offset + rng.normal(0, tn, shape)
    out["m_t_wb_c"] = np.minimum(np.asarray(truth["t_wb_c"]) + bias.t_offset + rng.normal(0, tn, shape), out["m_t_db_c"])
    out["m_rh_pct"] = np.clip(np.asarray(truth["rh_pct"]) + rng.normal(0, sv(scen, "rh_noise_pct"), shape), 1, 100)
    out["blowdown_cmd_kg_h"] = np.asarray(truth["blowdown_cmd_kg_h"], float)
    return out
