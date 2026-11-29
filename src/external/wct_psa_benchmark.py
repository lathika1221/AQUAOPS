"""P3.2: benchmark of the unchanged AQUAOPS P0 tower physics against the PSA pilot tower.

Strictly an evaluation. Every prediction comes from existing P0 functions with the
parameters in ``experiments/p0.yaml`` exactly as pinned at the P3.1 baseline. Nothing is
fitted: no function here reads a measured target to set a parameter, and the tests check
that predictions do not change when the targets change.

Population: ``Exp2.nc`` + ``Exp3.nc`` (132 rows, 131 distinct). The one observation present
in both is kept in Exp3 (provisional hold-out) and its copy is excluded from the Exp2
development set. ``Exp1.nc`` is not used.

Benchmark A (temperatures). P0 prescribes the water leaving the tower as
``t_cw = max(T_wb + tower_approach_c, min_condenser_water_c)`` (``energy.chiller_cop``) and the
hot water entering it as ``t_cw + range_c``. These are prescriptions from wet bulb, a fixed
approach, a floor and a fixed range, not a heat-and-mass-transfer model.

Benchmark B (evaporation, conditioned sub-model). The measured water-side duty
``Q_water = q * rho(Tin) * cp * (Tin - Tout) / 3600`` is fed to the P0 evaporation equation
``E = f_evap(Tamb) * Q * 3600 / h_fg(T_mean)`` (``water.evaporation_kg_h``) and compared with
the makeup flow ``q_w_lost`` used as an evaporation proxy (steady state; see
docs/p3/EXTERNAL_DATASETS.md). ``Q_water`` is a water-side estimate; it is not the
steam-side thermal power the article reports, and no scaling links the two.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
import yaml

from external import wct_psa as w
from physics.energy import ChillerParams, chiller_cop
from physics.properties import latent_heat_vaporization_kj_kg, water_density_kg_m3
from physics.water import TowerParams, evaporation_kg_h, evaporative_fraction
from weather.psychro import stull_wet_bulb_c

# Pinned baseline: parameters are read from experiments/p0.yaml and must hash to this value.
P0_BASELINE_COMMIT = "0ca0b05bea5fa35f4f5fe02d4a04d0bff13ddbeb"
P0_CONFIG_SHA256 = "cc632b3e2ef0d2c2c367e88de63b8b33cbebf365b4b4de5f8787114bfd10eb49"

EVAL_CAMPAIGNS = ("Exp2", "Exp3")
HOLDOUT = "Exp3"
# Makeup water temperature is not recorded. q_w_lost [L/h] -> kg/h with the density of water
# at 25 C (0.99705 kg/L); over 5-40 C the density spans 0.99222-0.99997 kg/L, i.e. within
# -0.5 % / +0.3 % of this value, well inside the meter uncertainty.
MAKEUP_DENSITY_REF_C = 25.0
STULL_FORMULA_U_K = 0.3      # Stull (2011) stated accuracy, also in weather.psychro docstring
COVERAGE_K = 2.0

BANDS: dict[str, tuple[list[float], list[str]]] = {
    "Tamb": ([-np.inf, 15, 20, 25, 30, 35, np.inf], ["<15", "15-20", "20-25", "25-30", "30-35", ">=35"]),
    "HR": ([-np.inf, 20, 30, 40, 60, np.inf], ["<20", "20-30", "30-40", "40-60", ">=60"]),
    "t_wb_c": ([-np.inf, 10, 14, 18, np.inf], ["<10", "10-14", "14-18", ">=18"]),
    "w_fan": ([-np.inf, 25, 40, 60, np.inf], ["<25", "25-40", "40-60", ">=60"]),
    "q": ([-np.inf, 9.8, 15, 20, np.inf], ["<9.8 (below rated)", "9.8-15", "15-20", ">=20"]),
}


# ------------------------------------------------------------------ P0 parameters
@dataclass(frozen=True)
class P0Snapshot:
    chiller: ChillerParams
    tower: TowerParams
    config_sha256: str

    def table(self) -> dict[str, Any]:
        """The P0 values this benchmark uses, with their config keys."""
        return {
            "chiller.tower_approach_c": self.chiller.tower_approach_c,
            "chiller.min_condenser_water_c": self.chiller.min_condenser_water_c,
            "tower.range_c": self.tower.range_c,
            "tower.cp_water_kj_kgk": self.tower.cp_water_kj_kgk,
            "tower.f_evap_ref": self.tower.f_evap_ref,
            "tower.f_evap_ref_db_c": self.tower.f_evap_ref_db_c,
            "tower.f_evap_slope_per_c": self.tower.f_evap_slope_per_c,
            "tower.f_evap_min": self.tower.f_evap_min,
            "tower.f_evap_max": self.tower.f_evap_max,
            "tower.latent_heat_clip_kj_kg": list(self.tower.latent_heat_clip_kj_kg),
        }


def load_p0(config_path: Path, expected_sha256: str | None = P0_CONFIG_SHA256) -> P0Snapshot:
    raw = Path(config_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(f"{config_path} sha256 {digest} != pinned {expected_sha256}: P0 config changed")
    cfg = yaml.safe_load(raw)
    return P0Snapshot(ChillerParams.from_cfg(cfg["chiller"]), TowerParams.from_cfg(cfg["tower"]), digest)


# ------------------------------------------------------------------ cohort
PLAUSIBILITY_FLAGS = ("tamb_equals_tin", "small_approach", "consumption_above_heat_equiv",
                      "consumption_below_heat_equiv", "tout_below_wet_bulb", "non_positive_range")


def build_cohort(obs: pd.DataFrame, flags: pd.DataFrame, attrs: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """Exp2 + Exp3 rows with cohort membership. Measured values are copied, never altered.

    Duplicates (identical in all seven fields) keep the Exp3 copy, then the earliest row.
    """
    sel = obs["campaign"].isin(EVAL_CAMPAIGNS).to_numpy()
    c = obs.loc[sel].copy()
    f = flags.set_index("complete_row").loc[c["complete_row"]]
    key = c[list(w.FIELDS)].apply(tuple, axis=1)
    c["dup_group"] = pd.factorize(key)[0]
    priority = (c["campaign"] != HOLDOUT).astype(int)                 # Exp3 first
    order = np.lexsort((c["complete_row"].to_numpy(), priority.to_numpy()))
    keep = np.ones(len(c), bool)
    keep[order] = ~key.iloc[order].duplicated().to_numpy()
    c["is_duplicate_copy"] = ~keep
    c["in_combined_distinct"] = keep
    c["in_exp2_dev"] = keep & (c["campaign"] == "Exp2").to_numpy()
    c["in_exp3_holdout"] = (c["campaign"] == HOLDOUT).to_numpy() & keep
    lo, hi = attrs["q"]["valid_range"]
    c["rated_flow"] = ((c["q"] >= lo) & (c["q"] <= hi)).to_numpy()
    hit = np.zeros(len(c), bool)
    for name in PLAUSIBILITY_FLAGS:
        hit |= f[name].to_numpy().astype(bool)
    c["p31_plausibility_flag"] = hit
    c["p31_flags"] = [",".join(n for n in PLAUSIBILITY_FLAGS if bool(f.iloc[i][n])) for i in range(len(c))]
    return c.reset_index(drop=True)


VIEWS = {
    "full": "all 131 distinct Exp2+Exp3 observations, flags retained",
    "rated_flow": "only rows with q inside the FT-001 declared range [9.8, 25] m3/h",
    "excl_p31_flags": "full minus rows with a P3.1 plausibility flag (some flags use target variables; diagnostic only)",
}
SUBSETS = {
    "combined_distinct": "in_combined_distinct",
    "exp2_dev": "in_exp2_dev",
    "exp3_holdout": "in_exp3_holdout",
}


def view_mask(c: pd.DataFrame, view: str, subset: str) -> np.ndarray:
    m = c[SUBSETS[subset]].to_numpy(bool).copy()
    if view == "rated_flow":
        m &= c["rated_flow"].to_numpy(bool)
    elif view == "excl_p31_flags":
        m &= ~c["p31_plausibility_flag"].to_numpy(bool)
    elif view != "full":
        raise KeyError(view)
    return m


# ------------------------------------------------------------------ benchmarks
def benchmark_temperature(c: pd.DataFrame, p0: P0Snapshot) -> pd.DataFrame:
    """Benchmark A. Uses only Tamb and HR as inputs; Tin/Tout are targets."""
    tamb, hr = c["Tamb"].to_numpy(float), c["HR"].to_numpy(float)
    twb = stull_wet_bulb_c(tamb, hr)
    _, t_cw = chiller_cop(twb, p0.chiller, p0.tower.range_c)            # P0: max(T_wb + approach, floor)
    tin_m, tout_m = c["Tin"].to_numpy(float), c["Tout"].to_numpy(float)
    out = pd.DataFrame({"complete_row": c["complete_row"].to_numpy()})
    out["t_wb_c"] = twb
    out["floor_active"] = twb + p0.chiller.tower_approach_c < p0.chiller.min_condenser_water_c
    out["tout_pred_c"] = t_cw
    out["tin_pred_c"] = t_cw + p0.tower.range_c
    out["tout_err_k"] = out["tout_pred_c"] - tout_m
    out["tin_err_k"] = out["tin_pred_c"] - tin_m
    out["range_meas_k"] = tin_m - tout_m
    out["range_err_k"] = p0.tower.range_c - out["range_meas_k"]          # Tin error = Tout error + this
    out["approach_meas_k"] = tout_m - twb
    out["approach_p0_k"] = t_cw - twb
    return out


def makeup_kg_per_l() -> float:
    return float(water_density_kg_m3(MAKEUP_DENSITY_REF_C)) / 1000.0


def benchmark_evaporation(c: pd.DataFrame, p0: P0Snapshot) -> pd.DataFrame:
    """Benchmark B (conditioned). Inputs: q, Tin, Tout, Tamb. Target: q_w_lost."""
    tin, tout = c["Tin"].to_numpy(float), c["Tout"].to_numpy(float)
    q, tamb = c["q"].to_numpy(float), c["Tamb"].to_numpy(float)
    out = pd.DataFrame({"complete_row": c["complete_row"].to_numpy()})
    out["rho_in_kg_m3"] = water_density_kg_m3(tin)
    out["m_dot_water_kg_h"] = q * out["rho_in_kg_m3"]
    out["q_water_kw"] = out["m_dot_water_kg_h"] * p0.tower.cp_water_kj_kgk * (tin - tout) / 3600.0
    out["t_water_mean_c"] = (tin + tout) / 2.0
    out["h_fg_kj_kg"] = latent_heat_vaporization_kj_kg(out["t_water_mean_c"], clip=p0.tower.latent_heat_clip_kj_kg)
    out["f_evap_p0"] = evaporative_fraction(tamb, p0.tower)
    out["e_pred_kg_h"] = evaporation_kg_h(out["q_water_kw"], out["f_evap_p0"], out["t_water_mean_c"], p0.tower)
    out["e_meas_kg_h"] = c["q_w_lost"].to_numpy(float) * makeup_kg_per_l()
    with np.errstate(divide="ignore", invalid="ignore"):
        f_imp = out["e_meas_kg_h"] * out["h_fg_kj_kg"] / (out["q_water_kw"] * 3600.0)
    out["f_evap_implied"] = np.where(out["q_water_kw"] > 0, f_imp, np.nan)
    out["e_err_kg_h"] = out["e_pred_kg_h"] - out["e_meas_kg_h"]
    out["f_evap_err"] = out["f_evap_p0"] - out["f_evap_implied"]
    return out


# ------------------------------------------------------------------ metrics
METRIC_KEYS = ("n", "n_invalid", "bias", "mae", "rmse", "wape", "median_ae", "p90_ae", "p95_ae")


def error_metrics(pred: Iterable[float], actual: Iterable[float]) -> dict[str, Any]:
    """Errors are pred - actual. Non-finite pairs are excluded and counted. Empty -> None values.

    WAPE = sum|err| / sum|actual|, reported only when sum|actual| > 0.
    """
    p, a = np.asarray(list(pred), float), np.asarray(list(actual), float)
    if p.shape != a.shape:
        raise ValueError(f"pred and actual differ in length: {p.shape} vs {a.shape}")
    ok = np.isfinite(p) & np.isfinite(a)
    e, a = p[ok] - a[ok], a[ok]
    res: dict[str, Any] = {"n": int(ok.sum()), "n_invalid": int((~ok).sum())}
    if e.size == 0:
        return res | {k: None for k in METRIC_KEYS[2:]}
    ae = np.abs(e)
    denom = float(np.abs(a).sum())
    return res | {
        "bias": float(e.mean()), "mae": float(ae.mean()), "rmse": float(np.sqrt((e**2).mean())),
        "wape": float(ae.sum() / denom) if denom > 0 else None,
        "median_ae": float(np.median(ae)), "p90_ae": float(np.quantile(ae, 0.90)),
        "p95_ae": float(np.quantile(ae, 0.95)),
    }


QUANTITIES = {  # name: (pred column, actual column, unit, frame)
    "Tout": ("tout_pred_c", "Tout", "K", "A"),
    "Tin": ("tin_pred_c", "Tin", "K", "A"),
    "range": ("range_p0_k", "range_meas_k", "K", "A"),
    "approach": ("approach_p0_k", "approach_meas_k", "K", "A"),
    "evaporation": ("e_pred_kg_h", "e_meas_kg_h", "kg/h", "B"),
    "f_evap": ("f_evap_p0", "f_evap_implied", "-", "B"),
}


def joined(c: pd.DataFrame, a: pd.DataFrame, b: pd.DataFrame, p0: P0Snapshot) -> pd.DataFrame:
    j = c.merge(a, on="complete_row").merge(b, on="complete_row")
    j["range_p0_k"] = p0.tower.range_c
    return j


def metrics_table(j: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for view in VIEWS:
        for subset in SUBSETS:
            m = view_mask(j, view, subset)
            for qn, (pc, ac, unit, _) in QUANTITIES.items():
                rows.append({"view": view, "subset": subset, "quantity": qn, "unit": unit,
                             "band_variable": "", "band": "",
                             **error_metrics(j.loc[m, pc].astype(float), j.loc[m, ac].astype(float))})
    for var, (edges, labels) in BANDS.items():
        band = pd.cut(j[var].astype(float), edges, labels=labels, right=False)
        for lab in labels:
            m = view_mask(j, "full", "combined_distinct") & (band == lab).to_numpy()
            for qn in ("Tout", "Tin", "evaporation"):
                pc, ac, unit, _ = QUANTITIES[qn]
                rows.append({"view": "full", "subset": "combined_distinct", "quantity": qn, "unit": unit,
                             "band_variable": var, "band": lab,
                             **error_metrics(j.loc[m, pc].astype(float), j.loc[m, ac].astype(float))})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ uncertainty
# Instrument statements as published. Each entry: (NetCDF attribute text, README text).
INSTRUMENT_SOURCES = {
    "Tin/Tout": ("0.03 + 0.005 x T", "0.03 + 0.005*T (T in degC)"),
    "q": ("±0.65% of reading", "± 0.65 % o.r., range 9.8-25 m3/h"),
    "Tamb": ("±0.4", "± 0.4 @20 °C"),
    "HR": ("±3", "± 3 % o.r @20 °C"),
    "q_w_lost": ("±0.5% of full scale", "± 0.5 % of F.S + 2.5 % o.r, range 0.05-2 m3/h"),
}
SCENARIOS = {
    "metadata": "HR +-3 %RH absolute; q_w_lost +-0.5 % of 2000 L/h full scale (NetCDF attributes)",
    "readme": "HR +-3 % of reading; q_w_lost +-(0.5 % of full scale + 2.5 % of reading) (archive README)",
}
FULL_SCALE_L_H = 2000.0


def uncertainty(c: pd.DataFrame, a: pd.DataFrame, b: pd.DataFrame, p0: P0Snapshot) -> pd.DataFrame:
    """First-order (linearised, independent errors) propagation of the stated instrument limits.

    Stated limits are treated as standard uncertainties (k=1); the sources do not give a
    coverage factor. Flow rows outside the FT-001 rated range get no flow uncertainty (NaN),
    so nothing that depends on it is claimed for them.
    """
    tin, tout = c["Tin"].to_numpy(float), c["Tout"].to_numpy(float)
    q, tamb, hr = c["q"].to_numpy(float), c["Tamb"].to_numpy(float), c["HR"].to_numpy(float)
    qwl = c["q_w_lost"].to_numpy(float)
    lo, hi = 9.8, 25.0
    out = pd.DataFrame({"complete_row": c["complete_row"].to_numpy()})
    u_tin, u_tout = 0.03 + 0.005 * tin, 0.03 + 0.005 * tout
    u_dt = np.hypot(u_tin, u_tout)
    out["u_tin_k"], out["u_tout_k"], out["u_range_k"] = u_tin, u_tout, u_dt
    u_q_rel = np.where((q >= lo) & (q <= hi), 0.0065, np.nan)
    out["u_q_rel"] = u_q_rel
    dt = tin - tout
    u_qw_rel = np.hypot(u_q_rel, u_dt / dt)
    out["u_q_water_rel"] = u_qw_rel
    out["u_q_water_kw"] = u_qw_rel * b["q_water_kw"].to_numpy()

    # f_evap_P0 sensitivity to Tamb (zero where the P0 clip is active)
    f = b["f_evap_p0"].to_numpy()
    active = (f > p0.tower.f_evap_min) & (f < p0.tower.f_evap_max)
    u_f_p0 = np.where(active, abs(p0.tower.f_evap_slope_per_c) * 0.4, 0.0)
    u_epred_rel = np.hypot(u_qw_rel, u_f_p0 / f)
    out["u_e_pred_kg_h"] = u_epred_rel * b["e_pred_kg_h"].to_numpy()

    d = 1e-4
    dwb_dt = (stull_wet_bulb_c(tamb + d, hr) - stull_wet_bulb_c(tamb - d, hr)) / (2 * d)
    dwb_dh = (stull_wet_bulb_c(tamb, hr + d) - stull_wet_bulb_c(tamb, hr - d)) / (2 * d)
    floor = a["floor_active"].to_numpy(bool)
    e_err, tout_err = b["e_err_kg_h"].to_numpy(), a["tout_err_k"].to_numpy()
    for s in SCENARIOS:
        u_hr = np.full_like(hr, 3.0) if s == "metadata" else 0.03 * hr
        u_qwl = np.full_like(qwl, 0.005 * FULL_SCALE_L_H) if s == "metadata" else 0.005 * FULL_SCALE_L_H + 0.025 * qwl
        u_twb = np.hypot(dwb_dt * 0.4, dwb_dh * u_hr)
        u_emeas = u_qwl * makeup_kg_per_l()
        out[f"u_twb_k__{s}"] = u_twb
        out[f"u_e_meas_kg_h__{s}"] = u_emeas
        out[f"u_f_implied__{s}"] = np.hypot(u_emeas / b["e_meas_kg_h"].to_numpy(), u_qw_rel) * b["f_evap_implied"].to_numpy()
        u_tout_pred = np.where(floor, 0.0, np.hypot(u_twb, STULL_FORMULA_U_K))
        u_tout_cmp = np.hypot(u_tout_pred, u_tout)
        out[f"u_tout_cmp_k__{s}"] = u_tout_cmp
        out[f"tout_within_k2__{s}"] = np.abs(tout_err) <= COVERAGE_K * u_tout_cmp
        u_e_cmp = np.hypot(out["u_e_pred_kg_h"].to_numpy(), u_emeas)
        out[f"u_e_cmp_kg_h__{s}"] = u_e_cmp
        within = np.abs(e_err) <= COVERAGE_K * u_e_cmp
        out[f"e_within_k2__{s}"] = pd.array(np.where(np.isfinite(u_e_cmp), within, pd.NA), dtype="boolean")
    return out
