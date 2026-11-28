"""Fetch and cache real hourly weather from the Open-Meteo historical archive.

No synthetic weather is generated anywhere in AQUAOPS. If the cache is missing,
:func:`load_site_weather` raises ``FileNotFoundError``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from weather.psychro import stull_wet_bulb_c

RENAME = {
    "temperature_2m": "t_db_c",
    "relative_humidity_2m": "rh_pct",
    "wet_bulb_temperature_2m": "t_wb_c",
    "dew_point_2m": "t_dp_c",
    "surface_pressure": "p_hpa",
}


@dataclass(frozen=True)
class SiteSpec:
    key: str
    name: str
    latitude: float
    longitude: float
    local_tz: str


def cache_paths(cache_dir: Path, site: str, start: str, end: str, model: str) -> tuple[Path, Path]:
    stem = f"{site}_{model}_{start}_{end}"
    return Path(cache_dir) / f"{stem}.csv", Path(cache_dir) / f"{stem}.meta.json"


def _get(url: str, params: dict[str, Any], retries: int = 5) -> dict[str, Any]:
    import requests

    last: Exception | None = None
    for i in range(retries):
        try:
            r = requests.get(url, params=params, timeout=120)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001 - retried then re-raised
            last = e
            time.sleep(2**i)
    raise RuntimeError(f"Open-Meteo request failed after {retries} tries: {last}")


def payload_to_frame(payload: dict[str, Any], hourly: list[str]) -> tuple[pd.DataFrame, str]:
    h = payload["hourly"]
    df = pd.DataFrame({"time_utc": pd.to_datetime(h["time"])})
    for var in hourly:
        if var in h:
            df[RENAME.get(var, var)] = pd.to_numeric(pd.Series(h[var]), errors="coerce")
    wb_source = "open-meteo:wet_bulb_temperature_2m"
    if "t_wb_c" not in df or df["t_wb_c"].isna().all():
        df["t_wb_c"] = stull_wet_bulb_c(df["t_db_c"], df["rh_pct"])
        wb_source = "derived:stull_2011(temperature_2m, relative_humidity_2m)"
    return df, wb_source


def fetch_site(
    site: SiteSpec,
    start: str,
    end: str,
    hourly: list[str],
    api_url: str,
    cache_dir: Path,
    model: str,
    timezone: str = "GMT",
    model_rationale: str = "",
) -> Path:
    """Download one site's hourly archive and write CSV + provenance JSON."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    params = {
        "latitude": site.latitude,
        "longitude": site.longitude,
        "start_date": start,
        "end_date": end,
        "hourly": ",".join(hourly),
        "models": model,
        "timezone": timezone,
    }
    payload = _get(api_url, params)
    df, wb_source = payload_to_frame(payload, hourly)
    csv_path, meta_path = cache_paths(cache_dir, site.key, start, end, model)
    df.to_csv(csv_path, index=False, float_format="%.3f")
    meta = {
        "source": f"Open-Meteo Historical Weather API, model pinned to '{model}'",
        "model": model,
        "model_rationale": model_rationale,
        "api_url": api_url,
        "request_params": params,
        "retrieval_date_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "site": asdict(site),
        "returned_latitude": payload.get("latitude"),
        "returned_longitude": payload.get("longitude"),
        "returned_elevation_m": payload.get("elevation"),
        "timezone": payload.get("timezone"),
        "utc_offset_seconds": payload.get("utc_offset_seconds"),
        "period": {"start": start, "end": end},
        "units": {RENAME.get(k, k): v for k, v in payload.get("hourly_units", {}).items()},
        "wet_bulb_source": wb_source,
        "n_rows": int(len(df)),
        "n_missing": {c: int(df[c].isna().sum()) for c in df.columns if c != "time_utc"},
        "synthetic": False,
    }
    meta_path.write_text(json.dumps(meta, indent=2))
    return csv_path


def load_site_weather(cache_dir: Path, site: str, start: str, end: str, model: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load cached real weather. Gaps up to 6 h are linearly interpolated and counted."""
    csv_path, meta_path = cache_paths(Path(cache_dir), site, start, end, model)
    if not csv_path.exists():
        raise FileNotFoundError(
            f"No cached Open-Meteo data at {csv_path}. Run `python -m weather.openmeteo "
            "--config experiments/p0.yaml` with network access. Synthetic weather is never substituted."
        )
    df = pd.read_csv(csv_path, parse_dates=["time_utc"])
    meta: dict[str, Any] = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    cols = ["t_db_c", "rh_pct", "t_wb_c"]
    n_gap = int(df[cols].isna().any(axis=1).sum())
    df[cols] = df[cols].interpolate(limit=6, limit_direction="both")
    if df[cols].isna().any().any():
        raise ValueError(f"{site}: weather gaps longer than 6 h remain after interpolation")
    df["t_wb_c"] = np.minimum(df["t_wb_c"], df["t_db_c"])
    meta["n_interpolated_hours"] = n_gap
    return df, meta


def main() -> None:
    import yaml

    ap = argparse.ArgumentParser(description="Fetch Open-Meteo hourly archive for configured sites")
    ap.add_argument("--config", default="experiments/p0.yaml")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(a.config).read_text())["weather"]
    cache = Path(cfg["cache_dir"])
    for key, s in cfg["sites"].items():
        spec = SiteSpec(key=key, **s)
        csv_path, _ = cache_paths(cache, key, cfg["start_date"], cfg["end_date"], cfg["model"])
        if csv_path.exists() and not a.force:
            print(f"{key}: cached at {csv_path}")
            continue
        p = fetch_site(spec, cfg["start_date"], cfg["end_date"], cfg["hourly"], cfg["api_url"], cache, cfg["model"],
                       cfg["timezone"], cfg.get("model_rationale", ""))
        print(f"{key}: wrote {p}")


if __name__ == "__main__":
    main()
