"""Psychrometric helpers."""
from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray


def stull_wet_bulb_c(t_db_c: ArrayLike, rh_pct: ArrayLike) -> NDArray[np.float64]:
    """Wet-bulb temperature (deg C) from dry bulb and RH using Stull (2011).

    Stull, R. (2011) J. Appl. Meteor. Climatol. 50, 2267-2269. Valid for
    RH 5-99 % and -20..50 C near sea-level pressure; error about +-0.3 C.
    Used as a cross-check and as a flagged fallback only.
    """
    t = np.asarray(t_db_c, dtype=float)
    rh = np.clip(np.asarray(rh_pct, dtype=float), 1.0, 100.0)
    return (
        t * np.arctan(0.151977 * np.sqrt(rh + 8.313659))
        + np.arctan(t + rh)
        - np.arctan(rh - 1.676331)
        + 0.00391838 * rh**1.5 * np.arctan(0.023101 * rh)
        - 4.686035
    )
