"""Read P0 processed datasets and turn rows into telemetry events.

Sources (written by P0 ``experiments/run_p0.py`` or by ``prepare-data`` below,
which calls the same P0 functions):

* ``clean_<site>_<mode>.csv.gz``  clean facility, 2022-2024 hourly
* ``eval_<site>_<mode>.csv.gz``   same facility with P0's evaluation faults injected in 2024
* ``events_<site>_<mode>.csv``    ground-truth fault schedule (offline evaluation only)

Column mapping into the event contract (only observable quantities):

=====================  ===========================  =========================================
event field            P0 column                    note
=====================  ===========================  =========================================
p_it_kw                m_p_it_kw                    sensor layer (noise, bias, drift)
makeup_kg_h            m_makeup_kg_h                sensor layer
blowdown_kg_h          m_blowdown_kg_h              sensor layer
blowdown_cmd_kg_h      blowdown_cmd_kg_h            controller output (digital, exact)
conductivity_us_cm     m_conductivity_us_cm         sensor layer
t_db_c / t_wb_c        m_t_db_c / m_t_wb_c          sensor layer on real ERA5 weather
rh_pct                 m_rh_pct                     sensor layer
t_supply_c ...         t_supply_c, supply_*,        simulated BMS operating values (noise-free)
                       cop, *_kw
=====================  ===========================  =========================================

Never mapped: ``label_*``, ``leak_kg_h``, ``evap_kg_h``, ``drift_kg_h``, ``f_evap`` and
other plant truth that a real facility cannot meter.
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pandas as pd

from aquaops_stream import p0
from aquaops_stream.contracts.telemetry import SCHEMA_VERSION, facility_id, iso, make_event_id
from aquaops_stream.settings import MODES, ROOT, SITES, processed_dir

MEAS_MAP = {
    "p_it_kw": "m_p_it_kw", "makeup_kg_h": "m_makeup_kg_h", "blowdown_kg_h": "m_blowdown_kg_h",
    "blowdown_cmd_kg_h": "blowdown_cmd_kg_h", "conductivity_us_cm": "m_conductivity_us_cm",
    "t_db_c": "m_t_db_c", "t_wb_c": "m_t_wb_c", "rh_pct": "m_rh_pct",
}
OPER_MAP = {
    "t_supply_c": "t_supply_c", "supply_shortfall_c": "supply_shortfall_c", "q_cooling_kw": "q_cooling_kw", "cop": "cop",
    "w_compressor_kw": "w_compressor_kw", "p_chw_pump_kw": "p_chw_pump_kw", "p_cw_pump_kw": "p_cw_pump_kw",
    "p_tower_fan_kw": "p_tower_fan_kw", "p_dry_fan_kw": "p_dry_fan_kw",
}
USECOLS = ["time_utc", *MEAS_MAP.values(), *OPER_MAP.values(), "thermal_feasible"]
VARIANT_FILE = {"clean": "clean", "fault_injected": "eval"}


@dataclass(frozen=True)
class StreamSpec:
    site: str
    mode: str
    variant: str            # "clean" | "fault_injected"

    @property
    def path(self) -> Path:
        return processed_dir() / f"{VARIANT_FILE[self.variant]}_{self.site}_{self.mode}.csv.gz"

    @property
    def facility_id(self) -> str:
        return facility_id(self.site, self.variant)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_frame(spec: StreamSpec, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """Rows of one dataset, ordered by time, optionally restricted to [start, end] (inclusive, UTC)."""
    if not spec.path.exists():
        raise FileNotFoundError(f"{spec.path} not found. Generate it with `make data` "
                                "(python -m aquaops_stream.replay.datasets prepare).")
    df = pd.read_csv(spec.path, usecols=USECOLS, parse_dates=["time_utc"])
    df["sequence_no"] = np.arange(len(df))
    if start:
        df = df[df.time_utc >= pd.Timestamp(start)]
    if end:
        e = pd.Timestamp(end)
        if len(end) <= 10:                  # a date means the whole day
            e = e + pd.Timedelta(hours=23)
        df = df[df.time_utc <= e]
    return df.sort_values("time_utc").reset_index(drop=True)


def _num(v: Any) -> float | None:
    f = float(v)
    return f if np.isfinite(f) else None


def row_events(spec: StreamSpec, df: pd.DataFrame, replay_id: str, weather_source: str, weather_model: str,
               setpoint_c: float) -> Iterator[dict[str, Any]]:
    """Yield event dicts (without ingestion_time_utc, which the producer stamps at publish)."""
    fid = spec.facility_id
    times = pd.DatetimeIndex(df["time_utc"]).tz_localize("UTC")
    cols = {k: df[v].to_numpy(float) for k, v in {**MEAS_MAP, **OPER_MAP}.items()}
    feas = df["thermal_feasible"].astype(str).str.lower().eq("true").to_numpy()
    seq = df["sequence_no"].to_numpy()
    for i in range(len(df)):
        t = iso(times[i].to_pydatetime())
        ev: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION, "event_id": make_event_id(fid, spec.mode, t), "facility_id": fid,
            "site": spec.site, "cooling_mode": spec.mode, "dataset_variant": spec.variant, "event_time_utc": t,
            "replay_id": replay_id, "sequence_no": int(seq[i]), "synthetic": True,
            "weather_source": weather_source, "weather_model": weather_model,
        }
        for k in MEAS_MAP:
            ev[k] = _num(cols[k][i])
        for k in OPER_MAP:
            ev[k] = _num(cols[k][i])
        ev["supply_setpoint_c"] = setpoint_c
        ev["thermal_feasible"] = bool(feas[i])
        parts = [ev[k] for k in ("w_compressor_kw", "p_chw_pump_kw", "p_cw_pump_kw", "p_tower_fan_kw", "p_dry_fan_kw")]
        ev["cooling_power_kw"] = float(sum(p for p in parts if p is not None))
        yield ev


def load_labels(site: str, mode: str) -> pd.DataFrame:
    """Ground-truth fault schedule for OFFLINE evaluation only. The consumer never reads this."""
    return pd.read_csv(processed_dir() / f"events_{site}_{mode}.csv", parse_dates=["start_time_utc", "end_time_utc"])


def resolve_streams(site: str, mode: str, variant: str) -> list[StreamSpec]:
    sites = SITES if site == "all" else (site,)
    modes = MODES if mode == "all" else (mode,)
    variants = ("clean", "fault_injected") if variant == "all" else (variant,)
    for s in sites:
        if s not in SITES:
            raise SystemExit(f"unknown site {s}; choose from {SITES} or all")
    for m in modes:
        if m not in MODES:
            raise SystemExit(f"unknown mode {m}; choose from {MODES} or all")
    return [StreamSpec(s, m, v) for s in sites for m in modes for v in variants]


# ---------------------------------------------------------------------------- dataset preparation
def prepare(sites: list[str] | None = None, out_dir: Path | None = None) -> list[Path]:
    """Write clean_/eval_/events_ files for each site and mode with the P0 functions and the P0 config.

    This is the dataset part of ``experiments/run_p0.py`` without the Monte Carlo and reporting stages
    (about a minute instead of ~7). The same seeds and code paths are used, so files are identical to the
    ones ``run_p0.py`` writes; ``tests/integration/test_datasets_match_p0.py`` checks this.
    """
    cfg = p0.load_cfg()
    fac = p0.facility(cfg)
    wcfg = cfg["weather"]
    out = Path(out_dir or processed_dir())
    out.mkdir(parents=True, exist_ok=True)
    seed = int(cfg["seed"])
    base_scen = cfg["sensors"]["scenario"]
    written = []
    for site in sites or list(wcfg["sites"]):
        cache = Path(wcfg["cache_dir"])
        cache = cache if cache.is_absolute() else ROOT / cache
        wdf, _ = p0.load_site_weather(cache, site, wcfg["start_date"], wcfg["end_date"], wcfg["model"])
        te = p0.split_indices(wdf["time_utc"], cfg)["test"]
        for mode in cfg["modes"]:
            clean = p0.build_realisation(cfg, fac, site, wdf, mode, base_scen, 0)
            events = p0.generate_schedule(cfg["faults"]["evaluation_schedule"], len(te), p0.rng_for(seed, "schedule", site, mode),
                                          offset=int(te[0]), prefix=f"{site}-{mode}-")
            evald = p0.build_realisation(cfg, fac, site, wdf, mode, base_scen, 0, events)
            p = out / f"events_{site}_{mode}.csv"
            p0.events_frame(events, wdf["time_utc"], site, mode).to_csv(p, index=False)
            written.append(p)
            for name, r in (("clean", clean), ("eval", evald)):
                frame = r.truth_df.copy()
                for k, v in r.meas.items():
                    frame[k] = v
                frame["scenario"] = base_scen
                p = out / f"{name}_{site}_{mode}.csv.gz"
                frame.to_csv(p, index=False, float_format="%.4g")
                written.append(p)
            print(f"{site}/{mode}: wrote clean, eval and events files", flush=True)
    return written


def weather_identity(cfg: dict[str, Any]) -> tuple[str, str]:
    return str(cfg["weather"]["source"]), str(cfg["weather"]["model"])


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.replay.datasets")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prepare", help="regenerate P0 processed datasets (needs the committed ERA5 cache)")
    pr.add_argument("--sites", nargs="*", default=None)
    pr.add_argument("--out", default=None)
    sub.add_parser("check", help="list which datasets are present")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare(a.sites, Path(a.out) if a.out else None)
    else:
        missing = [s.path for s in resolve_streams("all", "all", "all") if not s.path.exists()]
        for s in resolve_streams("all", "all", "all"):
            print(("ok      " if s.path.exists() else "MISSING ") + str(s.path))
        raise SystemExit(1 if missing else 0)


if __name__ == "__main__":
    main()

