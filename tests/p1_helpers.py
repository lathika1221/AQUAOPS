"""Shared helpers for P1 tests (simulated telemetry only)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from aquaops_stream.contracts.telemetry import encode, facility_id, iso, iso_us, make_event_id, stream_key
from aquaops_stream.detection.model import DetectorModel

T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)


def make_event(i: int, site: str = "chennai", mode: str = "chiller_tower", variant: str = "fault_injected",
               t0: datetime = T0, **over: Any) -> dict[str, Any]:
    t = iso(t0 + timedelta(hours=i))
    fid = facility_id(site, variant)
    rng = np.random.default_rng(i)
    ev = {
        "schema_version": "1.0", "event_id": make_event_id(fid, mode, t), "facility_id": fid, "site": site,
        "cooling_mode": mode, "dataset_variant": variant, "event_time_utc": t,
        "ingestion_time_utc": iso_us(datetime.now(timezone.utc)), "replay_id": "test", "sequence_no": i, "synthetic": True,
        "weather_source": "open-meteo-archive", "weather_model": "era5",
        "p_it_kw": 7200.0 + 50 * rng.normal(), "makeup_kg_h": 14000.0 + 200 * rng.normal(), "blowdown_kg_h": 3500.0 + 80 * rng.normal(),
        "blowdown_cmd_kg_h": 3500.0, "conductivity_us_cm": 1600.0 + 20 * rng.normal(), "t_db_c": 30.0 + rng.normal(),
        "t_wb_c": 24.0 + 0.5 * rng.normal(), "rh_pct": 60.0, "t_supply_c": 14.0, "supply_setpoint_c": 14.0,
        "supply_shortfall_c": 0.0, "thermal_feasible": True, "q_cooling_kw": 7300.0, "cop": 6.0, "w_compressor_kw": 1200.0,
        "p_chw_pump_kw": 80.0, "p_cw_pump_kw": 85.0, "p_tower_fan_kw": 60.0, "p_dry_fan_kw": 0.0, "cooling_power_kw": 1425.0,
    }
    ev.update(over)
    return ev


def key_of(ev: dict[str, Any]) -> bytes:
    return stream_key(ev["facility_id"], ev["cooling_mode"]).encode()


def payload(ev: dict[str, Any]) -> bytes:
    return encode(ev)


def toy_model(site: str = "chennai", mode: str = "chiller_tower", threshold: float = 3.0, window: int = 4,
              baseline_window: int = 24, baseline_lag: int = 6, persistence: int = 3) -> DetectorModel:
    return DetectorModel(site, mode, persistence, window, baseline_window, baseline_lag, (50.0, 0.02),
                         (("cond", 0.0, 0.02), ("valve", 0.0, 60.0), ("water", 0.0, 250.0)), threshold, (("test", True),))


def jdump(x: Any) -> Any:
    return json.loads(json.dumps(x))
