"""P3.3: calibration of the P0 evaporative-fraction level and slope on the PSA pilot tower.

Scope (approved): only ``tower.f_evap_ref`` (level at the fixed reference dry bulb) and
``tower.f_evap_slope_per_c`` (dry-bulb slope) are estimated. Every other P0 equation and
parameter is used exactly as pinned in ``experiments/p0.yaml`` (SHA-256 checked by
``wct_psa_benchmark.load_p0``), including the reference dry bulb (25 C) and the clip
``[f_evap_min, f_evap_max]``. The temperature model (fixed approach, floor, fixed range) is not
touched: ``f_evap`` does not enter it, so Benchmark A of P3.2 is unaffected by this phase.

Fit set: Exp2 development rows (P3.2 cohort policy, so the Exp2 copy of the Exp2/Exp3 duplicate
is excluded) with ``q`` inside the FT-001 rated range. Exp3 is never read by the fit; it is only
evaluated. The evaporation sub-model is the P3.2 Benchmark B, conditioned on the measured
water-side duty ``Q_water``, with ``q_w_lost`` as the steady-state evaporation proxy.

Loss: ordinary (unweighted) least squares on evaporation in kg/h,
``sum_i (E_pred_i(theta) - E_meas_i)^2`` with ``E_pred = clip(f_ref + s*(Tamb - 25), f_min, f_max)
* Q_water * 3600 / h_fg(T_mean)`` (``physics.water``). Box bounds are in ``BOUNDS``. Because the
clip makes the loss piecewise quadratic, the minimiser is started from several fixed points and
the lowest loss is kept (deterministic). Parameter uncertainty: nonparametric bootstrap over the
fit rows with a fixed seed.

The fitted values are a candidate only. Nothing here writes to ``experiments/p0.yaml`` or changes
a P0 default; adoption is a separate decision.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

from external import wct_psa_benchmark as bm
from physics.water import evaporation_kg_h, evaporative_fraction

PARAMS = ("f_evap_ref", "f_evap_slope_per_c")
# Plausibility bounds, set before fitting and not tuned to the result. The level must lie inside
# P0's own clip range; the slope may be up to 5x the P0 value or mildly negative, so the data can
# contradict P0's sign assumption without the bound deciding it. Bounds that bind are reported.
BOUNDS: dict[str, tuple[float, float]] = {"f_evap_ref": (0.55, 0.95), "f_evap_slope_per_c": (-0.01, 0.03)}
BOOTSTRAP_N = 2000
BOOTSTRAP_SEED = 20261129
HOLDOUT_BOOTSTRAP_SEED = 20261130
CI = (2.5, 97.5)
# Makeup-meter sensitivity (README / Palenzuela et al. 2022 FT-004 statement: 0.5 % FS + 2.5 % o.r.)
METER_GAIN = 0.025
METER_OFFSET_L_H = 0.005 * bm.FULL_SCALE_L_H

EVAL_SETS = {  # name: (description, mask builder)
    "exp2_fit": ("Exp2 rated-flow rows used for fitting (in-sample)",
                 lambda c: c.in_exp2_dev & c.rated_flow),
    "exp2_dev_all": ("all Exp2 development rows, incl. below-rated flow (not all used for fitting)",
                     lambda c: c.in_exp2_dev),
    "exp3_holdout": ("Exp3 hold-out, all rows (never used for fitting)", lambda c: c.in_exp3_holdout),
    "exp3_holdout_rated": ("Exp3 hold-out, rated-flow rows", lambda c: c.in_exp3_holdout & c.rated_flow),
}


def fit_mask(c: pd.DataFrame) -> np.ndarray:
    return EVAL_SETS["exp2_fit"][1](c).to_numpy(bool)


# ------------------------------------------------------------------ model
def with_f_evap(p0: bm.P0Snapshot, f_ref: float, slope: float, **tower_overrides: float) -> bm.P0Snapshot:
    """A copy of the P0 snapshot with only the f_evap level/slope (and, for diagnostics, overrides) changed."""
    return replace(p0, tower=replace(p0.tower, f_evap_ref=float(f_ref), f_evap_slope_per_c=float(slope),
                                     **tower_overrides))


def duty_term(b: pd.DataFrame) -> np.ndarray:
    """k_i = Q_water * 3600 / h_fg [kg/h per unit f]; E_pred = f * k (for Q_water > 0)."""
    return b["q_water_kw"].to_numpy(float) * 3600.0 / b["h_fg_kj_kg"].to_numpy(float)


def predict_e(theta: np.ndarray, tamb: np.ndarray, b: pd.DataFrame, p0: bm.P0Snapshot,
              **tower_overrides: float) -> np.ndarray:
    tower = with_f_evap(p0, theta[0], theta[1], **tower_overrides).tower
    f = evaporative_fraction(tamb, tower)
    return evaporation_kg_h(b["q_water_kw"].to_numpy(float), f, b["t_water_mean_c"].to_numpy(float), tower)


@dataclass(frozen=True)
class FitResult:
    theta: tuple[float, float]
    loss: float               # sum of squared residuals [kg^2/h^2]
    n: int
    bound_active: dict[str, bool]
    n_clip_max: int           # fit rows where f is held at f_evap_max
    n_clip_min: int

    def as_dict(self) -> dict[str, Any]:
        return {"f_evap_ref": self.theta[0], "f_evap_slope_per_c": self.theta[1], "loss_sse": self.loss,
                "n": self.n, "rmse_kg_h": float(np.sqrt(self.loss / self.n)) if self.n else None,
                "bound_active": self.bound_active, "n_clip_max": self.n_clip_max, "n_clip_min": self.n_clip_min}


def _ols_unclipped(tamb, k, e, t_ref):
    x = np.c_[k, k * (tamb - t_ref)]
    beta, *_ = np.linalg.lstsq(x, e, rcond=None)
    return beta


def fit(tamb: np.ndarray, b: pd.DataFrame, e_meas: np.ndarray, p0: bm.P0Snapshot,
        fixed_slope: float | None = None, **tower_overrides: float) -> FitResult:
    """Bounded least squares on kg/h. ``fixed_slope`` fits the level only (diagnostic)."""
    tamb, e_meas = np.asarray(tamb, float), np.asarray(e_meas, float)
    lo = np.array([BOUNDS[p][0] for p in PARAMS])
    hi = np.array([BOUNDS[p][1] for p in PARAMS])
    t_ref = p0.tower.f_evap_ref_db_c

    def resid(x):
        th = np.array([x[0], fixed_slope]) if fixed_slope is not None else x
        return predict_e(th, tamb, b, p0, **tower_overrides) - e_meas

    starts = [np.clip(_ols_unclipped(tamb, duty_term(b), e_meas, t_ref), lo, hi),
              np.array([p0.tower.f_evap_ref, p0.tower.f_evap_slope_per_c]), (lo + hi) / 2]
    best = None
    for s in starts:
        x0, l_, h_ = (s[:1], lo[:1], hi[:1]) if fixed_slope is not None else (s, lo, hi)
        r = least_squares(resid, np.clip(x0, l_ + 1e-9, h_ - 1e-9), bounds=(l_, h_), method="trf",
                          x_scale=np.array([0.1, 0.01])[: len(x0)], xtol=1e-12, ftol=1e-12, gtol=1e-12)
        cost = float((r.fun ** 2).sum())
        if best is None or cost < best[1] - 1e-9:
            best = (r.x, cost)
    x = best[0]
    th = (float(x[0]), float(fixed_slope)) if fixed_slope is not None else (float(x[0]), float(x[1]))
    tower = with_f_evap(p0, *th, **tower_overrides).tower
    f = th[0] + th[1] * (tamb - t_ref)
    tol = 1e-6
    active = {p: bool(abs(v - BOUNDS[p][0]) < tol or abs(v - BOUNDS[p][1]) < tol) for p, v in zip(PARAMS, th)}
    if fixed_slope is not None:
        active["f_evap_slope_per_c"] = False
    return FitResult(th, best[1], int(len(e_meas)), active,
                     int((f >= tower.f_evap_max).sum()), int((f <= tower.f_evap_min).sum()))


def fit_from_cohort(c: pd.DataFrame, b: pd.DataFrame, p0: bm.P0Snapshot,
                    target: Callable[[np.ndarray], np.ndarray] | None = None, **kw) -> FitResult:
    """Fit on the Exp2 rated-flow rows only. ``target`` transforms E_meas (meter sensitivity)."""
    m = fit_mask(c)
    e = b.loc[m, "e_meas_kg_h"].to_numpy(float)
    if target is not None:
        e = target(e)
    return fit(c.loc[m, "Tamb"].to_numpy(float), b.loc[m].reset_index(drop=True), e, p0, **kw)


# ------------------------------------------------------------------ evaluation
def evaluate(c: pd.DataFrame, b_by_model: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for model, b in b_by_model.items():
        for name, (_, mk) in EVAL_SETS.items():
            m = mk(c).to_numpy(bool)
            for qty, pc, ac in (("evaporation", "e_pred_kg_h", "e_meas_kg_h"),
                                ("f_evap", "f_evap_p0", "f_evap_implied")):
                rows.append({"model": model, "set": name, "quantity": qty,
                             "unit": "kg/h" if qty == "evaporation" else "-", "band_variable": "", "band": "",
                             **bm.error_metrics(b.loc[m, pc], b.loc[m, ac])})
            for var in ("Tamb", "w_fan"):
                edges, labels = bm.BANDS[var]
                band = pd.cut(c[var].astype(float), edges, labels=labels, right=False)
                for lab in labels:
                    mb = m & (band == lab).to_numpy()
                    rows.append({"model": model, "set": name, "quantity": "evaporation", "unit": "kg/h",
                                 "band_variable": var, "band": lab,
                                 **bm.error_metrics(b.loc[mb, "e_pred_kg_h"], b.loc[mb, "e_meas_kg_h"])})
    return pd.DataFrame(rows)


def _ev_metrics(pred, act) -> tuple[float, float, float]:
    e = pred - act
    return float(e.mean()), float(np.abs(e).mean()), float(np.sqrt((e ** 2).mean()))


def bootstrap(c: pd.DataFrame, b: pd.DataFrame, p0: bm.P0Snapshot, point: FitResult,
              n: int = BOOTSTRAP_N, seed: int = BOOTSTRAP_SEED) -> pd.DataFrame:
    """Row bootstrap of the fit set; each draw is refitted and evaluated on the Exp3 hold-out.

    Captures parameter uncertainty from the finite Exp2 sample only; the Exp3 rows are fixed.
    """
    m = fit_mask(c)
    tamb = c.loc[m, "Tamb"].to_numpy(float)
    bf = b.loc[m].reset_index(drop=True)
    e = bf["e_meas_kg_h"].to_numpy(float)
    h = c.in_exp3_holdout.to_numpy(bool)
    t_h, b_h = c.loc[h, "Tamb"].to_numpy(float), b.loc[h].reset_index(drop=True)
    e_h = b_h["e_meas_kg_h"].to_numpy(float)
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        idx = rng.integers(0, len(e), len(e))
        r = fit(tamb[idx], bf.iloc[idx].reset_index(drop=True), e[idx], p0)
        bias, mae, rmse = _ev_metrics(predict_e(np.array(r.theta), t_h, b_h, p0), e_h)
        out.append({"draw": i, "f_evap_ref": r.theta[0], "f_evap_slope_per_c": r.theta[1],
                    "exp3_bias_kg_h": bias, "exp3_mae_kg_h": mae, "exp3_rmse_kg_h": rmse})
    return pd.DataFrame(out)


def holdout_paired_bootstrap(e_meas: np.ndarray, e_base: np.ndarray, e_cal: np.ndarray,
                             n: int = BOOTSTRAP_N, seed: int = HOLDOUT_BOOTSTRAP_SEED) -> dict[str, Any]:
    """Paired row bootstrap of the Exp3 metric change (calibrated minus baseline) at fixed parameters.

    Expresses how much the 17-row hold-out itself could move the comparison.
    """
    rng = np.random.default_rng(seed)
    d = {"mae": [], "rmse": [], "abs_bias": []}
    for _ in range(n):
        i = rng.integers(0, len(e_meas), len(e_meas))
        b0, m0, r0 = _ev_metrics(e_base[i], e_meas[i])
        b1, m1, r1 = _ev_metrics(e_cal[i], e_meas[i])
        d["mae"].append(m1 - m0)
        d["rmse"].append(r1 - r0)
        d["abs_bias"].append(abs(b1) - abs(b0))
    res = {}
    for k, v in d.items():
        v = np.asarray(v)
        res[k] = {"ci95": [float(np.percentile(v, CI[0])), float(np.percentile(v, CI[1]))],
                  "share_draws_improved": float((v < 0).mean())}
    return res
