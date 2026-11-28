"""Thermophysical properties of liquid water."""
from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

F = NDArray[np.float64]


def latent_heat_vaporization_kj_kg(t_c: ArrayLike, clip: tuple[float, float] | None = None) -> F:
    """Latent heat of vaporisation of water h_fg(T) in kJ/kg.

    Henderson-Sellers (1984), Q. J. R. Meteorol. Soc. 110, 1186-1190:
        h_fg = 1.91846e6 * (T / (T - 33.91))**2  J/kg,  T in K.
    Gives ~2454 kJ/kg at 20 C, ~2430 kJ/kg at 30 C and ~2406 kJ/kg at 40 C,
    i.e. the 2,400-2,430 kJ/kg band for typical tower water of 30-40 C.
    ``clip`` optionally bounds the result to a configured range.
    """
    tk = np.asarray(t_c, dtype=float) + 273.15
    h = 1.91846e6 * (tk / (tk - 33.91)) ** 2 / 1000.0
    if clip is not None:
        h = np.clip(h, clip[0], clip[1])
    return h


def water_density_kg_m3(t_c: ArrayLike) -> F:
    """Density of air-free liquid water (kg/m3), Thiesen-Scheel-Diesselhorst / Tilton & Taylor form.

    ~999.7 at 10 C, ~995.6 at 30 C, ~992.2 at 40 C.
    """
    t = np.asarray(t_c, dtype=float)
    return 1000.0 * (1.0 - (t + 288.9414) / (508929.2 * (t + 68.12963)) * (t - 3.9863) ** 2)
