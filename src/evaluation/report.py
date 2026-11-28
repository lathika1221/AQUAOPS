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
    target = cfg["monte_carlo"]["detection_probability_target"]
    out = ["# AQUAOPS P0 results (auto-generated)", ""]
    out += [
        "> All facility data are **synthetic (synthetic=true)**: a simulated 10 MW IT facility driven by **real** "
        "Open-Meteo hourly weather. Nothing here is a real-world validation. Every number below is copied from the "
        "CSV files in this folder, produced by `python experiments/run_p0.py --config experiments/p0.yaml`.",
        "",
        f"* Git commit: `{meta.get('git_commit')}`; config sha256 `{str(meta.get('config_sha256'))[:12]}`; seed {meta.get('seed')}; "
        f"quick mode: {meta.get('quick')}; runtime {meta.get('runtime_s')} s.",
        f"* Splits (time-based): train {cfg['splits']['train']}, validation {cfg['splits']['validation']}, test {cfg['splits']['test']}.",
        f"* Detector thresholds calibrated on the clean validation year to <= {cfg['detection']['false_alarm_target_per_30d']} "
        f"false-alarm episodes per 30 days, persistence {cfg['detection']['min_persistence_h']} h.",
        "",
        "## Weather provenance",
        "",
    ]
    for site, m in meta.get("weather", {}).items():
        out.append(f"* **{site}**: {m.get('source')} | retrieved {m.get('retrieval_date_utc')} | "
                   f"lat {m.get('returned_latitude')}, lon {m.get('returned_longitude')}, elev {m.get('returned_elevation_m')} m | "
                   f"tz {m.get('timezone')} | {m.get('period')} | wet bulb: {m.get('wet_bulb_source')} | "
                   f"interpolated hours: {m.get('n_interpolated_hours')}")
    test_year = pd.Timestamp(cfg["splits"]["test"][0]).year
    out += ["", f"## Climate comparison (test year {test_year})", ""]
    c = clim[clim.year == test_year][["site", "mode", "t_db_mean_c", "t_wb_mean_c", "t_wb_p99_c", "pue_energy_weighted", "cop_mean",
                                 "withdrawal_m3", "discharge_m3", "consumption_m3", "wue_consumption_l_per_kwh_it",
                                 "dry_only_hours", "supply_setpoint_exceeded_hours"]]
    out += [md_table(c), "", "Full per-year table: `climate_comparison.csv`.", ""]
    out += [f"## Minimum detectable leak (P_d >= {target}, 72 h leaks)", "",
            "`n/a` means the target was not reached within the tested grid (max shown). `pd_at_zero_leak` is the "
            "share of no-leak windows that alarmed anyway (the false-detection floor).", ""]
    out += [md_table(mdl[["site", "mode", "scenario", "detector", "mdl_lph", "mdl_pct_of_mean_makeup", "pd_at_zero_leak",
                          "fa_achieved_clean_test_per_30d", "max_leak_tested_lph"]]), ""]
    out += ["## Detection by fault type (fault-labelled test year)", "", md_table(byf), ""]
    out += ["### Alarms during normal fan-staging events", "", md_table(normal), ""]
    out += ["### Hour-level metrics on the fault-labelled test year", "",
            "Hour-level recall is low by construction for slow faults (alarms need time to accumulate evidence); "
            "event-level rates above are the primary measure.", "",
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
    out += ["## Figures", "", "* `figures/water_balance_residual_<site>.png`", "* `figures/detection_probability_vs_leak.png`",
            "* `figures/sensitivity_mdl_by_scenario.png`", "", "## Limitations", "", "See `docs/LIMITATIONS.md`.", ""]
    p = r / "RESULTS.md"
    p.write_text("\n".join(out))
    return p
