"""Explicit unit conversions. Every energy/water quantity in AQUAOPS goes through these.

Conventions: power kW, energy kWh or kJ, mass kg, mass flow kg/h, volume L or m3,
temperature deg C, latent heat kJ/kg.
"""
from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

KJ_PER_KWH: float = 3600.0      # 1 kWh = 1 kW * 3600 s = 3600 kJ
S_PER_H: float = 3600.0
L_PER_M3: float = 1000.0

F = NDArray[np.float64]


def kwh_to_kj(e_kwh: ArrayLike) -> F:
    return np.asarray(e_kwh, dtype=float) * KJ_PER_KWH


def kj_to_kwh(e_kj: ArrayLike) -> F:
    return np.asarray(e_kj, dtype=float) / KJ_PER_KWH


def kw_hours_to_kj(p_kw: ArrayLike, dt_h: float) -> F:
    """Energy (kJ) from a constant power (kW) held for dt_h hours."""
    return np.asarray(p_kw, dtype=float) * dt_h * S_PER_H


def kg_to_litres(m_kg: ArrayLike, rho_kg_m3: ArrayLike) -> F:
    """Mass of water (kg) to volume (L) at density rho (kg/m3)."""
    return np.asarray(m_kg, dtype=float) / np.asarray(rho_kg_m3, dtype=float) * L_PER_M3


def litres_to_kg(v_l: ArrayLike, rho_kg_m3: ArrayLike) -> F:
    return np.asarray(v_l, dtype=float) / L_PER_M3 * np.asarray(rho_kg_m3, dtype=float)


def m3_to_litres(v_m3: ArrayLike) -> F:
    return np.asarray(v_m3, dtype=float) * L_PER_M3
