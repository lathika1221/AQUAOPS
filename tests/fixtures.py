"""TEST FIXTURES ONLY. Analytic weather used to exercise code paths in unit tests.

These series are NOT weather data and are never used for reported results; the
experiment loader only reads the Open-Meteo cache configured in experiments/p0.yaml.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from weather.openmeteo import cache_paths
from weather.psychro import stull_wet_bulb_c

ROOT = Path(__file__).resolve().parents[1]


def analytic_weather(start: str, end: str, mean_c: float, amp_c: float, rh: float, seed: int = 0) -> pd.DataFrame:
    t = pd.date_range(start, pd.Timestamp(end) + pd.Timedelta(hours=23), freq="h")
    doy = t.dayofyear.to_numpy()
    hr = t.hour.to_numpy()
    rng = np.random.default_rng(seed)
    t_db = mean_c + amp_c * np.sin(2 * np.pi * (doy - 110) / 365) + 5 * np.sin(2 * np.pi * (hr - 9) / 24) + rng.normal(0, 1, len(t))
    rh_s = np.clip(rh - 15 * np.sin(2 * np.pi * (hr - 9) / 24) + rng.normal(0, 3, len(t)), 5, 100)
    return pd.DataFrame({"time_utc": t, "t_db_c": t_db, "rh_pct": rh_s, "t_wb_c": stull_wet_bulb_c(t_db, rh_s)})


def small_config(tmp: Path, days: int = 45) -> tuple[Path, dict[str, Any]]:
    cfg = yaml.safe_load((ROOT / "experiments" / "p0.yaml").read_text())
    cfg = copy.deepcopy(cfg)
    s0 = pd.Timestamp("2022-01-01")
    b = [s0 + pd.Timedelta(days=days * i) for i in range(4)]
    cfg["weather"]["start_date"] = str(b[0].date())
    cfg["weather"]["end_date"] = str((b[3] - pd.Timedelta(days=1)).date())
    cfg["weather"]["cache_dir"] = str(tmp / "raw")
    cfg["weather"]["sites"] = {"testsite": {"name": "fixture", "latitude": 0.0, "longitude": 0.0, "local_tz": "UTC"}}
    cfg["splits"] = {n: [str(b[i].date()), str((b[i + 1] - pd.Timedelta(hours=1)))] for i, n in enumerate(["train", "validation", "test"])}
    ev = cfg["faults"]["evaluation_schedule"]
    ev.update(n_leak=2, n_stuck_blowdown=1, n_meter_drift=1, n_fan_staging=1, min_gap_h=24)
    cfg["monte_carlo"].update(episodes_per_magnitude=3, replicates=1, leak_lph=[200, 3200], context_h=72)
    cfg["detection"]["physics"].update(baseline_window_h=48, baseline_lag_h=12)
    cfg["detection"]["isolation_forest"]["n_estimators"] = 20
    cfg["uncertainty_scenarios"] = {k: cfg["uncertainty_scenarios"][k] for k in ("typical", "degraded")}
    cfg["output"] = {"processed_dir": str(tmp / "processed"), "reports_dir": str(tmp / "reports")}
    w = analytic_weather(cfg["weather"]["start_date"], cfg["weather"]["end_date"], 22, 8, 50)
    raw = Path(cfg["weather"]["cache_dir"])
    raw.mkdir(parents=True, exist_ok=True)
    csv, meta = cache_paths(raw, "testsite", cfg["weather"]["start_date"], cfg["weather"]["end_date"], cfg["weather"]["model"])
    w.to_csv(csv, index=False)
    meta.write_text(json.dumps({"source": "TEST FIXTURE (analytic, not weather data)", "synthetic": True}))
    p = tmp / "cfg.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return p, cfg
