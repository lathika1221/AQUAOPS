"""Write reports/RESULTS.md from the CSVs produced by the pipeline. Numbers are copied, never edited."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd


def md_table(df: pd.DataFrame, floatfmt: str = "{:.3g}") -> str:
    def fmt(v: Any) -> str:
        if isinstance(v, (float, np.floating)):
            return "n/a" if not np.isfinite(v) else floatfmt.format(v)
        return str(v)

    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def write_report(rep_dir: Path, cfg: Mapping[str, Any], meta: Mapping[str, Any]) -> Path:
    r = Path(rep_dir)
    clim = pd.read_csv(r / "climate_comparison.csv")
    mdl = pd.read_csv(r / "minimum_detectable_leak.csv")
    byf = pd.read_csv(r / "detection_by_fault.csv")
    pm = pd.read_csv(r / "detection_point_metrics.csv")
    fc = pd.read_csv(r / "forecast_performance.csv")
    normal = pd.read_csv(r / "alarms_during_normal_events.csv")
    fa = pd.read_csv(r / "false_alarms_clean_test.csv")
    pdc = pd.read_csv(r / "detection_probability_by_leak.csv")
    target = cfg["monte_carlo"]["detection_probability_target"]
    fa_target = cfg["detection"]["false_alarm_target_per_30d"]
    test_year = pd.Timestamp(cfg["splits"]["test"][0]).year
    out = ["# AQUAOPS P0 results (auto-generated)", ""]
    out += [
        "> All facility data are **synthetic (synthetic=true)**: a simulated 10 MW IT facility driven by **real** "
        "Open-Meteo hourly weather. Nothing here is a real-world validation. Every number below is copied from the "
        "CSV files in this folder, produced by `python experiments/run_p0.py --config experiments/p0.yaml`.",
        "",
        "> **Test CI is not experiment validation.** The `tests` GitHub workflow runs pytest only; its end-to-end test "
        "uses a small analytic fixture, not the cached Open-Meteo data. These results come from a full local run of the "
        "experiment command (commit below). The manual `experiment` workflow can reproduce them on GitHub.",
        "",
        f"* Git commit: `{meta.get('git_commit')}`; config sha256 `{str(meta.get('config_sha256'))[:12]}`; seed {meta.get('seed')}; "
        f"quick mode: {meta.get('quick')}; runtime {meta.get('runtime_s')} s.",
        f"* Splits (time-based): train {cfg['splits']['train']}, validation {cfg['splits']['validation']}, test {cfg['splits']['test']}.",
        f"* Detector thresholds calibrated on the clean validation year to <= {fa_target} "
        f"false-alarm episodes per 30 days, persistence {cfg['detection']['min_persistence_h']} h.",
        "",
        "## Weather provenance",
        "",
    ]
    for site, m in meta.get("weather", {}).items():
        out.append(f"* **{site}**: {m.get('source')} | model `{m.get('model')}` | retrieved {m.get('retrieval_date_utc')} | "
                   f"lat {m.get('returned_latitude')}, lon {m.get('returned_longitude')}, elev {m.get('returned_elevation_m')} m | "
                   f"tz {m.get('timezone')} | {m.get('period')} | wet bulb: {m.get('wet_bulb_source')} | "
                   f"interpolated hours: {m.get('n_interpolated_hours')}")
    out += ["", f"## Climate comparison (test year {test_year})", "",
            "* `site_wue` = site water usage (makeup / withdrawal, which includes evaporation, blowdown and drift) per kWh of IT "
            "energy, following The Green Grid WUE boundary. `consumptive_intensity` = evaporation + drift + leakage per kWh IT "
            "(excludes blowdown, which is discharged). They are different metrics.",
            "* `pue_cooling_boundary_proxy` = (IT + modelled cooling power) / IT. It omits UPS, power distribution and other "
            "facility overheads, so it is **not** facility PUE.",
            "* `thermally_infeasible_hours`: warm-water hours where T_wb + tower approach exceeds the supply setpoint. The "
            "attainable (warmer) supply temperature is used in the simulation, not the setpoint; water and energy figures for "
            "such a case describe a plant that is **not meeting its design supply temperature** in those hours.", ""]
    c = clim[clim.year == test_year][["site", "mode", "t_db_mean_c", "t_wb_mean_c", "t_wb_p99_c", "pue_cooling_boundary_proxy",
                                      "cop_mean", "withdrawal_m3", "discharge_m3", "consumption_m3", "site_wue_l_per_kwh_it",
                                      "consumptive_intensity_l_per_kwh_it", "dry_only_hours", "thermally_infeasible_hours",
                                      "supply_shortfall_max_k", "supply_shortfall_kelvin_hours"]]
    out += [md_table(c), "", "Full per-year table: `climate_comparison.csv`.", ""]
    inf = clim[clim.thermally_infeasible_hours > 0]
    if len(inf):
        out += ["**Thermally infeasible operating hours (all years):**", "",
                md_table(inf[["site", "mode", "year", "thermally_infeasible_hours", "supply_shortfall_max_k",
                              "supply_shortfall_mean_k_when_infeasible", "supply_shortfall_kelvin_hours"]]), ""]

    out += ["## False alarms on the clean test year", "",
            f"Thresholds target {fa_target} false-alarm episode per 30 days on 2023; below is what was observed on clean 2024 "
            "data over all facility realisations (sites x modes x replicates).", ""]
    g = fa.groupby(["scenario", "detector"]).false_alarms_per_30d_clean_test.agg(["mean", "median", "min", "max", "count"]).reset_index()
    out += [md_table(g), "",
            f"Observed range over every realisation: {fa.false_alarms_per_30d_clean_test.min():.2f} to "
            f"{fa.false_alarms_per_30d_clean_test.max():.2f} per 30 days. Per site/mode detail: `false_alarms_summary.csv`.", ""]

    out += [f"## Minimum detectable leak (P_d >= {target}, {cfg['monte_carlo']['leak_duration_h']} h leaks)", "",
            "* `mdl_point_lph`: first crossing of a monotone (isotonic) fit of the detection curve, interpolated.",
            "* `mdl_optimistic_lph` / `mdl_conservative_lph`: smallest tested leak from which the 95 % Wilson upper / lower "
            "bound stays at or above the target for every larger tested leak.",
            "* `mdl_status`: `established` (conservative bound reached), `unstable` (only the point or optimistic bound "
            "reached: do not quote as a threshold), `not_reached`.",
            "* `pd_at_zero_leak` is the share of no-leak windows that alarmed anyway (false-detection floor).",
            f"* **Interval qualification:** the Wilson intervals treat the {int(cfg['monte_carlo']['episodes_per_magnitude']) * int(cfg['monte_carlo']['replicates'])} "
            f"windows per leak size ({cfg['monte_carlo']['episodes_per_magnitude']} windows x {cfg['monte_carlo']['replicates']} facility realisations) as "
            "independent Bernoulli trials. Windows within one realisation share its sampled plant parameters, sensor biases "
            "and the site's 2024 weather, so they are correlated. These are **episode-level binomial intervals conditional on "
            "this Monte Carlo design**, not cluster-adjusted uncertainty across a population of facilities, and are likely too "
            "narrow for that purpose. More independent realisations and a cluster-aware (by realisation) bootstrap are future work.", ""]
    for scen in cfg["uncertainty_scenarios"]:
        sub = mdl[mdl.scenario == scen]
        out += [f"### Scenario `{scen}`", "",
                md_table(sub[["site", "mode", "detector", "mdl_status", "mdl_point_lph", "mdl_optimistic_lph", "mdl_conservative_lph",
                              "mdl_point_pct_of_mean_makeup", "n_monotonicity_violations", "pd_at_zero_leak",
                              "fa_clean_test_mean_per_30d", "fa_clean_test_max_per_30d"]]), ""]
    base = cfg["sensors"]["scenario"]
    raw = pdc[pdc.scenario == base].copy()
    raw["pd [95% CI]"] = [f"{a:.2f} [{b:.2f}, {c:.2f}]" for a, b, c in zip(raw.pd, raw.pd_ci95_low, raw.pd_ci95_high)]
    piv = raw.pivot_table(index=["site", "mode", "detector"], columns="leak_lph", values="pd [95% CI]", aggfunc="first")
    piv.columns = [f"{int(x)} L/h" for x in piv.columns]
    out += [f"### Raw detection-probability curves (`{base}` scenario, n = {int(raw.n.iloc[0])} windows per point)", "",
            md_table(piv.reset_index()), "", "All scenarios: `detection_probability_by_leak.csv`.", ""]

    out += ["## Detection by fault type (fault-labelled test year)", "",
            "A fault counts as detected only if an alarm episode starts between fault start and 24 h after its end.", "",
            md_table(byf), ""]
    out += ["### Alarms during normal fan-staging events", "", md_table(normal), ""]
    out += ["### Hour-level metrics on the fault-labelled test year", "",
            "Hour-level recall is low by construction for slow faults; event-level rates above are the primary measure.", "",
            md_table(pm[["site", "mode", "detector", "precision", "recall", "fpr", "precision_excl_recovery", "fpr_excl_recovery",
                         "false_alarms_per_30d"]]), "",
            f"`*_excl_recovery` drops the {cfg['detection']['recovery_window_h']} h after each fault ends (basin chemistry "
            "is still returning to setpoint, so alarms there are physically explainable but labelled normal).", "",
            "### Where false-positive hours fall (fault-labelled test year)", "",
            md_table(pm[["site", "mode", "detector", "fp_hours", "fp_in_normal_event", "fp_in_post_fault_recovery", "fp_elsewhere"]]), ""]
    out += ["## Forecast performance (clean test year, makeup water)", "",
            "MAPE is computed only over hours with actual makeup >= "
            f"{cfg['forecasting']['mape_min_actual_m3h']} m3/h (`mape_hour_coverage` = share of hours included).", ""]
    out += [md_table(fc.sort_values(["site", "mode", "horizon_h", "model"])), ""]
    out += ["## Figures", "", "* `figures/water_balance_residual_<site>.png`",
            "* `figures/detection_probability_vs_leak.png` (shaded = 95 % Wilson interval)",
            "* `figures/sensitivity_mdl_by_scenario.png` (bar = optimistic to conservative MDL bracket)", "",
            "## Limitations", "", "See `docs/LIMITATIONS.md`.", ""]
    p = r / "RESULTS.md"
    p.write_text("\n".join(out))
    return p
