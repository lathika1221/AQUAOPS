"""Pointwise physics features for validated events, computed with the P0 nominal model.

P0's ``residual_features`` is purely pointwise (no time windows), so evaluating
it on a batch of events, or one event at a time, gives the same numbers as
evaluating it on the whole series. All time-window logic lives in the stateful
detector (``detection.streaming``).
"""
from __future__ import annotations

from typing import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from aquaops_stream import p0

F = NDArray[np.float64]

# event field -> P0 measured-channel name expected by detection.features.residual_features
EVENT_TO_P0 = {
    "makeup_kg_h": "m_makeup_kg_h", "blowdown_kg_h": "m_blowdown_kg_h", "conductivity_us_cm": "m_conductivity_us_cm",
    "p_it_kw": "m_p_it_kw", "t_db_c": "m_t_db_c", "t_wb_c": "m_t_wb_c", "blowdown_cmd_kg_h": "blowdown_cmd_kg_h",
}
FEATURE_KEYS = ("r_water_kg_h", "e_hat_kg_h", "d_hat_kg_h", "r_valve_kg_h", "r_cond")


def features_from_columns(cols: Mapping[str, F], mode: str, fac: p0.Facility) -> dict[str, F]:
    meas = {EVENT_TO_P0[k]: np.asarray(cols[k], float) for k in EVENT_TO_P0}
    f = p0.residual_features(meas, mode, fac)
    return {k: np.asarray(f[k], float) for k in FEATURE_KEYS}


def features_for_events(events: Sequence[Mapping[str, object]], mode: str, fac: p0.Facility) -> dict[str, F]:
    cols = {k: np.array([float(e[k]) for e in events]) for k in EVENT_TO_P0}  # type: ignore[arg-type]
    return features_from_columns(cols, mode, fac)
