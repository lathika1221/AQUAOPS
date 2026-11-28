"""Fault events with ground-truth labels.

Fault types
-----------
leak                 cooling-water loss from basin/loop, severity in L/h (true flow).
stuck_blowdown       blowdown valve stuck; severity = open fraction of valve capacity (0 = stuck closed).
makeup_meter_drift   makeup meter reading drifts linearly; severity in % of reading per day.
fan_staging          NORMAL operating event (is_fault=False): fan staging change alters fan power
                     and the latent/sensible split; severity = f_evap multiplier.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from numpy.typing import NDArray

FAULT_TYPES = ("leak", "stuck_blowdown", "makeup_meter_drift", "fan_staging")
UNITS = {"leak": "L/h", "stuck_blowdown": "valve_open_fraction", "makeup_meter_drift": "pct_per_day", "fan_staging": "f_evap_multiplier"}


@dataclass(frozen=True)
class FaultEvent:
    event_id: str
    fault_type: str
    start_idx: int           # inclusive hour index into the series
    end_idx: int             # exclusive
    severity: float
    is_fault: bool = True
    extra: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.fault_type not in FAULT_TYPES:
            raise ValueError(f"unknown fault type {self.fault_type}")
        if self.end_idx <= self.start_idx:
            raise ValueError("event must have positive duration")

    @property
    def severity_units(self) -> str:
        return UNITS[self.fault_type]


@dataclass
class EventArrays:
    leak_lph: NDArray[np.float64]
    stuck: NDArray[np.bool_]
    stuck_fraction: NDArray[np.float64]
    meter_mult: NDArray[np.float64]
    f_evap_mult: NDArray[np.float64]
    fan_power_mult: NDArray[np.float64]
    label_fault: NDArray[np.bool_]           # True while a FAULT (not normal event) is active
    label_type: NDArray[np.object_]          # "none" or fault type
    label_event: NDArray[np.object_]


def events_to_arrays(events: Sequence[FaultEvent], n: int) -> EventArrays:
    a = EventArrays(
        leak_lph=np.zeros(n), stuck=np.zeros(n, bool), stuck_fraction=np.zeros(n), meter_mult=np.ones(n),
        f_evap_mult=np.ones(n), fan_power_mult=np.ones(n), label_fault=np.zeros(n, bool),
        label_type=np.full(n, "none", dtype=object), label_event=np.full(n, "", dtype=object),
    )
    for ev in events:
        s, e = max(ev.start_idx, 0), min(ev.end_idx, n)
        if e <= s:
            continue
        sl = slice(s, e)
        if ev.fault_type == "leak":
            a.leak_lph[sl] += ev.severity
        elif ev.fault_type == "stuck_blowdown":
            a.stuck[sl] = True
            a.stuck_fraction[sl] = ev.severity
        elif ev.fault_type == "makeup_meter_drift":
            hours = np.arange(e - s) + 1 + (s - ev.start_idx)
            a.meter_mult[sl] *= 1.0 + ev.severity / 100.0 * hours / 24.0
        elif ev.fault_type == "fan_staging":
            a.f_evap_mult[sl] *= ev.severity
            a.fan_power_mult[sl] *= float(ev.extra.get("power_mult", 1.0))
        a.label_type[sl] = ev.fault_type
        a.label_event[sl] = ev.event_id
        if ev.is_fault:
            a.label_fault[sl] = True
    return a


def _u(rng: np.random.Generator, lo_hi: Sequence[float]) -> float:
    return float(rng.uniform(lo_hi[0], lo_hi[1]))


def generate_schedule(cfg: Mapping[str, Any], n: int, rng: np.random.Generator, offset: int = 0, prefix: str = "ev") -> list[FaultEvent]:
    """Random, non-overlapping events within [offset, offset+n), separated by ``min_gap_h``."""
    specs: list[tuple[str, Mapping[str, Any]]] = []
    specs += [("leak", {})] * int(cfg["n_leak"])
    specs += [("stuck_blowdown", {})] * int(cfg["n_stuck_blowdown"])
    specs += [("makeup_meter_drift", {})] * int(cfg["n_meter_drift"])
    specs += [("fan_staging", {})] * int(cfg["n_fan_staging"])
    order = rng.permutation(len(specs))
    gap = int(cfg["min_gap_h"])
    events: list[FaultEvent] = []
    occupied: list[tuple[int, int]] = []
    for j, i in enumerate(order):
        ftype = specs[i][0]
        if ftype == "leak":
            dur, sev, extra, is_fault = int(_u(rng, cfg["leak_duration_h"])), _u(rng, cfg["leak_lph"]), {}, True
        elif ftype == "stuck_blowdown":
            closed = rng.random() < float(cfg["stuck_closed_probability"])
            dur, sev, extra, is_fault = int(_u(rng, cfg["stuck_duration_h"])), (0.0 if closed else _u(rng, cfg["stuck_open_fraction"])), {}, True
        elif ftype == "makeup_meter_drift":
            sign = 1.0 if rng.random() < 0.5 else -1.0
            dur, sev, extra, is_fault = int(_u(rng, cfg["meter_drift_duration_h"])), sign * _u(rng, cfg["meter_drift_pct_per_day"]), {}, True
        else:
            dur = int(_u(rng, cfg["fan_staging_duration_h"]))
            sev = _u(rng, cfg["fan_staging_f_evap_multiplier"])
            extra, is_fault = {"power_mult": _u(rng, cfg["fan_staging_power_multiplier"])}, False
        for _ in range(1000):
            s = int(rng.integers(gap, n - dur - gap))
            if all(s + dur + gap <= a or s >= b + gap for a, b in occupied):
                break
        else:
            raise RuntimeError("could not place event; reduce event count or gap")
        occupied.append((s, s + dur))
        events.append(FaultEvent(f"{prefix}{j:03d}", ftype, offset + s, offset + s + dur, round(sev, 4), is_fault, extra))
    return sorted(events, key=lambda e: e.start_idx)


def events_frame(events: Sequence[FaultEvent], times: pd.DatetimeIndex | pd.Series, site: str = "", mode: str = "") -> pd.DataFrame:
    t = pd.DatetimeIndex(times)
    rows = []
    for ev in events:
        d = asdict(ev)
        d.pop("extra")
        d.update(site=site, mode=mode, severity_units=ev.severity_units,
                 start_time_utc=t[ev.start_idx], end_time_utc=t[min(ev.end_idx, len(t)) - 1] + pd.Timedelta(hours=1),
                 synthetic=True, **{f"extra_{k}": v for k, v in ev.extra.items()})
        rows.append(d)
    return pd.DataFrame(rows)
