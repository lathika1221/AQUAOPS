"""End-to-end P0 experiment: simulate -> inject faults -> detect -> Monte Carlo MDL -> forecast -> report.

Run with:  python experiments/run_p0.py --config experiments/p0.yaml
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd
import yaml
from numpy.typing import NDArray

from detection.detectors import BaseDetector, onsets, IsolationForestDetector, PhysicsResidual, StaticThreshold
from detection.features import residual_features, rolling_mean
from evaluation import metrics as M
from evaluation import plots
from faults.events import FaultEvent, events_frame, events_to_arrays, generate_schedule
from forecasting.models import Forecaster, shift_forward
from physics.water import BasinState, basin_dynamics, ledger
from simulation.facility import Facility, PlantInputs, it_power_kw, sample_truth_params, simulate_truth
from simulation.rng import rng_for
from simulation.sensors import SensorBiases, measure, sample_biases
from weather.openmeteo import load_site_weather

F = NDArray[np.float64]
Arrays = dict[str, F]
TRUTH_KEYS = ("makeup_kg_h", "blowdown_kg_h", "conductivity_us_cm", "p_it_kw", "t_db_c", "t_wb_c", "rh_pct", "blowdown_cmd_kg_h")


def load_config(path: str | Path) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text())


def split_indices(times: pd.Series, cfg: Mapping[str, Any]) -> dict[str, NDArray[np.int64]]:
    t = pd.DatetimeIndex(times)
    out = {}
    for name, (a, b) in cfg["splits"].items():
        out[name] = np.flatnonzero((t >= pd.Timestamp(a)) & (t <= pd.Timestamp(b)))
    return out


def sl(d: Mapping[str, F], idx: NDArray[np.int64]) -> Arrays:
    return {k: np.asarray(v)[..., idx] for k, v in d.items() if np.ndim(v) >= 1}


@dataclass
class Realisation:
    site: str
    mode: str
    scenario: str
    rep: int
    truth_df: pd.DataFrame
    plant: PlantInputs
    biases: SensorBiases
    meas: Arrays
    feats: Arrays
    p_it: F


def build_realisation(cfg: Mapping[str, Any], fac: Facility, site: str, wdf: pd.DataFrame, mode: str, scen_name: str, rep: int,
                      events: list[FaultEvent] | None = None) -> Realisation:
    seed = int(cfg["seed"])
    scen = cfg["uncertainty_scenarios"][scen_name]
    n = len(wdf)
    tz = cfg["weather"]["sites"][site]["local_tz"]
    p_it = it_power_kw(pd.DatetimeIndex(wdf["time_utc"]), tz, fac.it, rng_for(seed, "it", site, rep))
    truth = sample_truth_params(n, scen, rng_for(seed, "truth", site, mode, scen_name, rep))
    biases = sample_biases(scen, rng_for(seed, "bias", site, mode, scen_name, rep))
    ev = events_to_arrays(events or [], n)
    df, pi, _ = simulate_truth(wdf, mode, fac, p_it, truth, ev)
    td = {k: df[k].to_numpy(float) for k in TRUTH_KEYS}
    meas = measure(td, scen, biases, rng_for(seed, "noise", site, mode, scen_name, rep), meter_mult=ev.meter_mult)
    feats = residual_features(meas, mode, fac)
    return Realisation(site, mode, scen_name, rep, df, pi, biases, meas, feats, p_it)


def make_detectors(cfg: Mapping[str, Any], seed: int) -> list[BaseDetector]:
    d = cfg["detection"]
    per = int(d["min_persistence_h"])
    dets: list[BaseDetector] = [
        StaticThreshold(persistence=per, signal="m_net_kg_h" if d["static"]["signal"] == "makeup_minus_blowdown" else "m_makeup_kg_h"),
        PhysicsResidual(persistence=per, window=int(d["physics"]["smoothing_window_h"]),
                        baseline_window=int(d["physics"]["baseline_window_h"]), baseline_lag=int(d["physics"]["baseline_lag_h"])),
    ]
    if d["isolation_forest"]["enabled"]:
        dets.append(IsolationForestDetector(persistence=per, window=int(d["isolation_forest"]["smoothing_window_h"]),
                                            n_estimators=int(d["isolation_forest"]["n_estimators"]), seed=seed))
    return dets


def fit_detectors(cfg: Mapping[str, Any], real: Realisation, splits: Mapping[str, NDArray[np.int64]]) -> list[BaseDetector]:
    dets = make_detectors(cfg, int(cfg["seed"]))
    tr, va = sl(real.feats, splits["train"]), sl(real.feats, splits["validation"])
    for det in dets:
        det.fit(tr)  # type: ignore[attr-defined]
        det.calibrate(va, float(cfg["detection"]["false_alarm_target_per_30d"]))
    return dets


# --------------------------------------------------------------------------- Monte Carlo
def mc_leak_windows(cfg: Mapping[str, Any], fac: Facility, real: Realisation, dets: list[BaseDetector],
                    test_idx: NDArray[np.int64]) -> pd.DataFrame:
    """Inject leaks of each magnitude at random test-year start times (common random numbers across magnitudes)."""
    mc = cfg["monte_carlo"]
    seed = int(cfg["seed"])
    scen = cfg["uncertainty_scenarios"][real.scenario]
    ctx, dur, grace = int(mc["context_h"]), int(mc["leak_duration_h"]), int(cfg["detection"]["event_grace_h"])
    k = int(mc["episodes_per_magnitude"])
    mags = [0.0] + [float(m) for m in mc["leak_lph"]]
    w = ctx + dur + grace
    t0, t1 = int(test_idx[0]), int(test_idx[-1]) + 1
    rng = rng_for(seed, "mcstart", real.site, real.mode, real.scenario, real.rep)
    starts = rng.integers(t0 + ctx + 1, t1 - dur - grace, size=k)
    idx = (starts - ctx)[:, None] + np.arange(w)[None, :]
    df = real.truth_df
    pi = real.plant
    c_end = df["conductivity_end_us_cm"].to_numpy()
    i_end = df["controller_integral_kg_h"].to_numpy()
    state = BasinState(conductivity=c_end[starts - ctx - 1], integral=i_end[starts - ctx - 1])
    rows = []
    for mag in mags:
        leak = np.zeros((k, w))
        leak[:, ctx:ctx + dur] = mag / 1000.0 * pi.rho_kg_m3[idx[:, ctx:ctx + dur]]
        hy = basin_dynamics(pi.evap_kg_h[idx], pi.drift_kg_h[idx], leak, fac.tower, state)
        td = {"makeup_kg_h": hy.makeup_kg_h, "blowdown_kg_h": hy.blowdown_kg_h, "conductivity_us_cm": hy.conductivity_us_cm,
              "blowdown_cmd_kg_h": hy.blowdown_cmd_kg_h}
        for key in ("p_it_kw", "t_db_c", "t_wb_c", "rh_pct"):
            td[key] = df[key].to_numpy(float)[idx]
        meas = measure(td, scen, real.biases, rng_for(seed, "mcnoise", real.site, real.mode, real.scenario, real.rep))
        feats = residual_features(meas, real.mode, fac)
        for det in dets:
            al = onsets(det.alarms(feats))[:, ctx:ctx + dur + grace]   # alarm must start during the leak window
            hit = al.any(axis=1)
            first = np.where(hit, np.argmax(al, axis=1), -1)
            for e in range(k):
                rows.append({"site": real.site, "mode": real.mode, "scenario": real.scenario, "rep": real.rep,
                             "detector": det.name, "leak_lph": mag, "episode": e, "start_idx": int(starts[e]),
                             "detected": bool(hit[e]), "delay_h": float(first[e]) if hit[e] else np.nan})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- forecasting
def run_forecasts(cfg: Mapping[str, Any], fac: Facility, real: Realisation, splits: Mapping[str, NDArray[np.int64]]) -> pd.DataFrame:
    fc = cfg["forecasting"]
    f = Forecaster(real.mode, fac, {int(k): float(v) for k, v in fc["weather_forecast_error_sigma_c"].items()},
                   {int(k): float(v) for k, v in fc["rh_forecast_error_sigma_pct"].items()})
    f.fit(sl(real.meas, splits["train"]))
    te = splits["test"]
    meas = sl(real.meas, te)
    wx = {k: real.truth_df[k].to_numpy(float)[te] for k in ("t_db_c", "t_wb_c")}
    y = meas["m_makeup_kg_h"]
    rows = []
    for h in fc["horizons_h"]:
        h = int(h)
        preds = f.predict(meas, wx, h, rng_for(int(cfg["seed"]), "fc", real.site, real.mode, h))
        actual = shift_forward(y, h)
        for name, p in preds.items():
            a_m3, p_m3 = actual / 1000.0, p / 1000.0
            mp, cov = M.mape(a_m3, p_m3, float(fc["mape_min_actual_m3h"]))
            rows.append({"site": real.site, "mode": real.mode, "horizon_h": h, "model": name,
                         "mae_m3h": M.mae(a_m3, p_m3), "mape_pct": mp, "mape_hour_coverage": cov, "wape_pct": M.wape(a_m3, p_m3),
                         "mean_actual_m3h": float(np.nanmean(a_m3))})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- climate summary
def climate_rows(real: Realisation, wdf: pd.DataFrame) -> list[dict[str, Any]]:
    df = real.truth_df.copy()
    df["year"] = pd.DatetimeIndex(df["time_utc"]).year
    out = []
    for yr, g in df.groupby("year"):
        led = ledger(g.makeup_kg_h, g.blowdown_kg_h, g.evap_kg_h, g.drift_kg_h, g.leak_kg_h)
        it_mwh = g.p_it_kw.sum() / 1000.0
        rho = g.rho_kg_m3.mean()
        to_m3 = 1.0 / rho
        cool = (g.w_compressor_kw + g.p_chw_pump_kw + g.p_cw_pump_kw + g.p_tower_fan_kw + g.p_dry_fan_kw).sum() / 1000.0
        out.append({
            "site": real.site, "mode": real.mode, "year": int(yr), "hours": len(g), "synthetic_facility": True, "weather_source": "open-meteo (real)",
            "t_db_mean_c": g.t_db_c.mean(), "t_db_p99_c": g.t_db_c.quantile(0.99), "t_wb_mean_c": g.t_wb_c.mean(),
            "t_wb_p99_c": g.t_wb_c.quantile(0.99), "rh_mean_pct": g.rh_pct.mean(),
            "it_energy_mwh": it_mwh, "compressor_mwh": g.w_compressor_kw.sum() / 1000.0,
            "pumps_mwh": (g.p_chw_pump_kw + g.p_cw_pump_kw).sum() / 1000.0,
            "fans_mwh": (g.p_tower_fan_kw + g.p_dry_fan_kw).sum() / 1000.0, "cooling_energy_mwh": cool,
            # not facility PUE: excludes UPS / power distribution / other overheads
            "pue_cooling_boundary_proxy": (it_mwh + cool) / it_mwh, "cop_mean": float(np.nanmean(g.cop)) if g.cop.notna().any() else np.nan,
            "withdrawal_m3": led.withdrawal_kg * to_m3, "discharge_m3": led.discharge_kg * to_m3,
            "consumption_m3": led.consumption_kg * to_m3, "evaporation_m3": led.evaporation_kg * to_m3, "drift_m3": led.drift_kg * to_m3,
            # Site WUE (The Green Grid boundary: site water usage = makeup/withdrawal, incl. evaporation,
            # blowdown and drift) vs net consumptive intensity (evaporation + drift + leak, excl. blowdown)
            "site_wue_l_per_kwh_it": led.withdrawal_kg * to_m3 * 1000.0 / (it_mwh * 1000.0),
            "consumptive_intensity_l_per_kwh_it": led.consumption_kg * to_m3 * 1000.0 / (it_mwh * 1000.0),
            "dry_only_hours": int(((g.q_tower_kw <= 0) & (g.q_dry_kw > 0)).sum()),
            "thermally_infeasible_hours": int(g.supply_exceeded.sum()),
            "supply_shortfall_max_k": float(g.supply_shortfall_c.max()),
            "supply_shortfall_mean_k_when_infeasible": float(g.supply_shortfall_c[g.supply_exceeded].mean()) if g.supply_exceeded.any() else 0.0,
            "supply_shortfall_kelvin_hours": float(g.supply_shortfall_c.sum()),
            "mean_coc": g.coc.mean(),
        })
    return out


# --------------------------------------------------------------------------- main
def _git_rev() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def run(config_path: str | Path, quick: bool = False, sites: list[str] | None = None) -> dict[str, Any]:
    t_start = time.time()
    cfg = load_config(config_path)
    if quick:
        cfg["monte_carlo"]["episodes_per_magnitude"] = 8
        cfg["monte_carlo"]["replicates"] = 1
        cfg["detection"]["isolation_forest"]["n_estimators"] = 50
    fac = Facility.from_cfg(cfg)
    wcfg = cfg["weather"]
    proc = Path(cfg["output"]["processed_dir"])
    rep_dir = Path(cfg["output"]["reports_dir"])
    fig_dir = rep_dir / "figures"
    for p in (proc, rep_dir, fig_dir):
        p.mkdir(parents=True, exist_ok=True)
    seed = int(cfg["seed"])
    base_scen = cfg["sensors"]["scenario"]
    site_list = sites or list(wcfg["sites"])
    weather_meta: dict[str, Any] = {}
    climate, ev_rows, pm_rows, fa_rows, mc_frames, fc_frames, thr_rows = [], [], [], [], [], [], []
    for site in site_list:
        wdf, meta = load_site_weather(Path(wcfg["cache_dir"]), site, wcfg["start_date"], wcfg["end_date"], wcfg["model"])
        weather_meta[site] = meta
        splits = split_indices(wdf["time_utc"], cfg)
        te = splits["test"]
        panels = []
        for mode in cfg["modes"]:
            print(f"[{time.time() - t_start:6.0f}s] {site}/{mode}: clean + fault-labelled datasets", flush=True)
            clean = build_realisation(cfg, fac, site, wdf, mode, base_scen, 0)
            events = generate_schedule(cfg["faults"]["evaluation_schedule"], len(te), rng_for(seed, "schedule", site, mode),
                                       offset=int(te[0]), prefix=f"{site}-{mode}-")
            evald = build_realisation(cfg, fac, site, wdf, mode, base_scen, 0, events)
            efr = events_frame(events, wdf["time_utc"], site, mode)
            efr.to_csv(proc / f"events_{site}_{mode}.csv", index=False)
            for name, r in (("clean", clean), ("eval", evald)):
                out = r.truth_df.copy()
                for k, v in r.meas.items():
                    out[k] = v
                out["scenario"] = base_scen
                out.to_csv(proc / f"{name}_{site}_{mode}.csv.gz", index=False, float_format="%.4g")
            climate += climate_rows(clean, wdf)

            dets = fit_detectors(cfg, clean, splits)
            clean_te, eval_te = sl(clean.feats, te), sl(evald.feats, te)
            ev_local = [FaultEvent(e.event_id, e.fault_type, e.start_idx - int(te[0]), e.end_idx - int(te[0]), e.severity, e.is_fault, e.extra)
                        for e in events]
            label = evald.truth_df["label_fault"].to_numpy()[te]
            normal_ev = evald.truth_df["label_type"].to_numpy()[te] == "fan_staging"
            rec = M.recovery_mask(ev_local, len(te), int(cfg["detection"]["recovery_window_h"])) & ~label
            for det in dets:
                thr_rows.append({"site": site, "mode": mode, "detector": det.name, "threshold": det.threshold})
                fa_rows.append({"site": site, "mode": mode, "scenario": base_scen, "rep": 0, "detector": det.name,
                                "false_alarms_per_30d_clean_test": M.false_alarms_per_30d(det.alarms(clean_te))})
                al = det.alarms(eval_te)
                pm = M.point_metrics(al, label)
                pm_x = M.point_metrics(al[~rec], label[~rec])
                er, summ = M.event_metrics(al, ev_local, int(cfg["detection"]["event_grace_h"]))
                pm_rows.append({"site": site, "mode": mode, "detector": det.name, **pm,
                                **{f"{k}_excl_recovery": v for k, v in pm_x.items() if k in ("precision", "recall", "fpr")},
                                **M.false_positive_breakdown(al, label, normal_ev, rec), **summ})
                er.insert(0, "detector", det.name)
                er.insert(0, "mode", mode)
                er.insert(0, "site", site)
                ev_rows.append(er)
                if isinstance(det, PhysicsResidual):
                    a, b = det.coef
                    rw = eval_te["r_water_kg_h"] - (a + b * eval_te["e_hat_kg_h"])
                    rho = evald.truth_df["rho_kg_m3"].to_numpy()[te]
                    panels.append({"time": evald.truth_df["time_utc"].to_numpy()[te], "residual": rolling_mean(rw / rho * 1000.0, det.window),
                                   "events": efr, "label": f"{site} - {mode} (test year, fault-labelled dataset)"})
            fc_frames.append(run_forecasts(cfg, fac, clean, splits))

            # Monte Carlo over uncertainty scenarios and facility realisations
            for scen in cfg["uncertainty_scenarios"]:
                for rep in range(int(cfg["monte_carlo"]["replicates"])):
                    print(f"[{time.time() - t_start:6.0f}s] {site}/{mode}: MC scenario={scen} rep={rep}", flush=True)
                    if scen == base_scen and rep == 0:
                        real, rd = clean, dets
                    else:
                        real = build_realisation(cfg, fac, site, wdf, mode, scen, rep)
                        rd = fit_detectors(cfg, real, splits)
                        for det in rd:
                            fa_rows.append({"site": site, "mode": mode, "scenario": scen, "rep": rep, "detector": det.name,
                                            "false_alarms_per_30d_clean_test": M.false_alarms_per_30d(det.alarms(sl(real.feats, te)))})
                    mc_frames.append(mc_leak_windows(cfg, fac, real, rd, te))
        plots.residual_plot(fig_dir / f"water_balance_residual_{site}.png", panels, f"Water-balance residual, {site}")

    # ---------------------------------------------------------------- aggregate + write
    target = float(cfg["monte_carlo"]["detection_probability_target"])
    test_year = pd.Timestamp(cfg["splits"]["test"][0]).year
    clim = pd.DataFrame(climate)
    clim.to_csv(proc / "climate_comparison.csv", index=False)
    clim.to_csv(rep_dir / "climate_comparison.csv", index=False)
    events_det = pd.concat(ev_rows, ignore_index=True)
    events_det.to_csv(rep_dir / "detection_by_event.csv", index=False)
    by_fault = (events_det[events_det.is_fault].groupby(["site", "mode", "detector", "fault_type"])
                .agg(n_events=("event_id", "count"), detected=("detected", "sum"), mean_delay_h=("delay_h", "mean")).reset_index())
    by_fault["detection_rate"] = by_fault.detected / by_fault.n_events
    normal = (events_det[~events_det.is_fault].groupby(["site", "mode", "detector"])
              .agg(n_normal_events=("event_id", "count"), alarmed_during=("alarm_during_event", "sum")).reset_index())
    by_fault.to_csv(rep_dir / "detection_by_fault.csv", index=False)
    normal.to_csv(rep_dir / "alarms_during_normal_events.csv", index=False)
    pm_df = pd.DataFrame(pm_rows)
    pm_df.to_csv(rep_dir / "detection_point_metrics.csv", index=False)
    fa_df = pd.DataFrame(fa_rows)
    fa_df.to_csv(rep_dir / "false_alarms_clean_test.csv", index=False)
    pd.DataFrame(thr_rows).to_csv(rep_dir / "detector_thresholds.csv", index=False)
    mc = pd.concat(mc_frames, ignore_index=True)
    mc.to_csv(rep_dir / "monte_carlo_episodes.csv.gz", index=False)
    pdc = (mc.groupby(["site", "mode", "scenario", "detector", "leak_lph"])
           .agg(pd=("detected", "mean"), k=("detected", "sum"), n=("detected", "size"), median_delay_h=("delay_h", "median"))
           .reset_index())
    pdc["pd_ci95_low"], pdc["pd_ci95_high"] = M.wilson_interval(pdc.k, pdc.n)
    pdc.to_csv(rep_dir / "detection_probability_by_leak.csv", index=False)
    fa_summary = (fa_df.groupby(["site", "mode", "scenario", "detector"]).false_alarms_per_30d_clean_test
                  .agg(["mean", "min", "max", "count"]).reset_index()
                  .rename(columns={"mean": "fa_mean_per_30d", "min": "fa_min_per_30d", "max": "fa_max_per_30d", "count": "n_realisations"}))
    fa_summary.to_csv(rep_dir / "false_alarms_summary.csv", index=False)
    mdl_rows = []
    for (site, mode, scen, det), g in pdc.groupby(["site", "mode", "scenario", "detector"]):
        g = g.sort_values("leak_lph")
        r = M.mdl_analysis(g.leak_lph.to_numpy(), g.k.to_numpy(), g.n.to_numpy(), target)
        fa = fa_df[(fa_df.site == site) & (fa_df["mode"] == mode) & (fa_df.scenario == scen) & (fa_df.detector == det)]
        c = clim[(clim.site == site) & (clim["mode"] == mode) & (clim.year == test_year)]
        mean_mk = float(c.withdrawal_m3.iloc[0] / c.hours.iloc[0] * 1000.0) if len(c) else np.nan
        pt = float(r["mdl_point"])  # type: ignore[arg-type]
        z0 = g[g.leak_lph == 0]
        mdl_rows.append({"site": site, "mode": mode, "scenario": scen, "detector": det, "pd_target": target,
                         "mdl_status": r["status"], "mdl_point_lph": pt, "mdl_optimistic_lph": r["mdl_optimistic"],
                         "mdl_conservative_lph": r["mdl_conservative"], "n_monotonicity_violations": r["n_monotonicity_violations"],
                         "episodes_per_level": int(g.n.iloc[0]), "mean_makeup_lph": mean_mk,
                         "mdl_point_pct_of_mean_makeup": pt / mean_mk * 100 if np.isfinite(pt) and mean_mk > 0 else np.nan,
                         "pd_at_zero_leak": float(z0.pd.iloc[0]) if len(z0) else np.nan,
                         "fa_target_per_30d": cfg["detection"]["false_alarm_target_per_30d"],
                         "fa_clean_test_mean_per_30d": float(fa.false_alarms_per_30d_clean_test.mean()) if len(fa) else np.nan,
                         "fa_clean_test_max_per_30d": float(fa.false_alarms_per_30d_clean_test.max()) if len(fa) else np.nan,
                         "max_leak_tested_lph": float(g.leak_lph.max())})
    mdl_df = pd.DataFrame(mdl_rows)
    mdl_df.to_csv(rep_dir / "minimum_detectable_leak.csv", index=False)
    fc_df = pd.concat(fc_frames, ignore_index=True)
    fc_df.to_csv(rep_dir / "forecast_performance.csv", index=False)

    plots.pd_curves(fig_dir / "detection_probability_vs_leak.png", pdc[pdc.scenario == base_scen],
                    f"Detection probability vs leak size ({base_scen} uncertainty, {cfg['monte_carlo']['leak_duration_h']} h leaks)", target)
    plots.sensitivity_plot(fig_dir / "sensitivity_mdl_by_scenario.png", mdl_df, list(cfg["uncertainty_scenarios"]),
                           f"Minimum detectable leak (P_d={target}) by sensor/model uncertainty scenario")
    run_meta = {
        "config": str(config_path), "config_sha256": hashlib.sha256(Path(config_path).read_bytes()).hexdigest(),
        "quick": quick, "seed": seed, "git_commit": _git_rev(), "python": platform.python_version(),
        "numpy": np.__version__, "pandas": pd.__version__, "runtime_s": round(time.time() - t_start, 1),
        "sites": site_list, "weather": weather_meta, "synthetic_facility_data": True,
    }
    (rep_dir / "run_metadata.json").write_text(json.dumps(run_meta, indent=2, default=str))
    from evaluation.report import write_report

    write_report(rep_dir, cfg, run_meta)
    print(f"done in {time.time() - t_start:.0f}s -> {rep_dir}")
    return run_meta
