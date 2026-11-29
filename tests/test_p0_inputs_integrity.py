"""P0 input integrity: the pinned configuration and the committed ERA5 weather cache.

These checks fail closed. A changed `experiments/p0.yaml`, a re-fetched or edited weather
CSV, or provenance metadata that no longer matches the configuration makes them fail, so
any change to the P0 inputs has to be made deliberately (update the pinned hash or
`data/raw/weather/SHA256SUMS` in the same commit and explain why).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "experiments" / "p0.yaml"
WEATHER = ROOT / "data" / "raw" / "weather"
# sha256 of experiments/p0.yaml used for every committed P0 result (reports/run_metadata.json)
P0_CONFIG_SHA256 = "cc632b3e2ef0d2c2c367e88de63b8b33cbebf365b4b4de5f8787114bfd10eb49"
P0_SEED = 20261130


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def cfg() -> dict:
    return yaml.safe_load(CONFIG.read_text())


def test_config_is_pinned() -> None:
    assert _sha(CONFIG) == P0_CONFIG_SHA256, "experiments/p0.yaml changed; P0 results were produced with the pinned file"


def test_seed_and_time_splits(cfg: dict) -> None:
    assert cfg["seed"] == P0_SEED
    s = cfg["splits"]
    train, val, test = (pd.Timestamp(x) for x in (s["train"][1], s["validation"][0], s["test"][0]))
    assert train < val < test, "splits must be time-ordered and non-overlapping"
    assert pd.Timestamp(s["validation"][1]) < test


def test_committed_run_metadata_matches_config() -> None:
    meta = json.loads((ROOT / "reports" / "run_metadata.json").read_text())
    assert meta["config_sha256"] == P0_CONFIG_SHA256
    assert meta["seed"] == P0_SEED
    assert meta["quick"] is False


def _manifest() -> dict[str, str]:
    out = {}
    for line in (WEATHER / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        out[name] = digest
    return out


def test_weather_manifest_covers_every_configured_site(cfg: dict) -> None:
    w = cfg["weather"]
    expected = {f"{k}_{w['model']}_{w['start_date']}_{w['end_date']}.csv" for k in w["sites"]}
    assert set(_manifest()) == expected


@pytest.mark.parametrize("name", sorted(_manifest()))
def test_weather_csv_checksum(name: str) -> None:
    assert _sha(WEATHER / name) == _manifest()[name], f"{name} differs from the committed ERA5 cache"


@pytest.mark.parametrize("site", ["phoenix", "dublin", "chennai"])
def test_weather_provenance_matches_config(cfg: dict, site: str) -> None:
    w = cfg["weather"]
    stem = f"{site}_{w['model']}_{w['start_date']}_{w['end_date']}"
    meta = json.loads((WEATHER / f"{stem}.meta.json").read_text())
    df = pd.read_csv(WEATHER / f"{stem}.csv", parse_dates=["time_utc"])
    sc = w["sites"][site]
    rp = meta["request_params"]
    assert meta["synthetic"] is False
    assert meta["model"] == rp["models"] == w["model"] == "era5"
    assert meta["api_url"] == w["api_url"]
    assert (rp["latitude"], rp["longitude"]) == (sc["latitude"], sc["longitude"])
    assert (rp["start_date"], rp["end_date"]) == (w["start_date"], w["end_date"])
    assert rp["hourly"].split(",") == w["hourly"]
    assert meta["timezone"] == "GMT" and meta["utc_offset_seconds"] == 0
    # ERA5 grid is 0.25 deg: the returned cell must be the nearest one
    assert abs(meta["returned_latitude"] - sc["latitude"]) <= 0.25
    assert abs(meta["returned_longitude"] - sc["longitude"]) <= 0.25
    # contents agree with the metadata: hourly, complete, UTC, no gaps
    hours = pd.date_range(w["start_date"], pd.Timestamp(w["end_date"]) + pd.Timedelta(hours=23), freq="h")
    assert meta["n_rows"] == len(df) == len(hours)
    assert (df["time_utc"].values == hours.values).all()
    assert all(v == 0 for v in meta["n_missing"].values())
    assert int(df.isna().sum().sum()) == 0
    # physical plausibility of the reanalysis values
    assert (df["t_wb_c"] <= df["t_db_c"] + 0.5).all()
    assert df["rh_pct"].between(0, 100).all()
    assert df["p_hpa"].between(850, 1100).all()
