"""Stateful, causal streaming adapter for the P0 ``PhysicsResidual`` detector.

For a stream of contiguous hourly samples x[0..t], P0 computes at index t

* rw[t]    = r_water[t] - (a + b * e_hat[t])                       (training-year recalibration)
* water[t] = mean(rw[t-w+1..t]) - median(rw[t-lag-W+1 .. t-lag])  (needs >= W/2 values in the median window)
* valve[t] = mean(v[t-2..t])     - median(v[t-lag-W+1 .. t-lag])
* cond[t]  = mean(rc[t-2..t])
* z_k      = (component_k - median_k) / std_k                     (training-year statistics)
* score[t] = fmax(|z_water|, |z_valve|, max(z_cond, 0))           (fmax ignores undefined parts)
* alarm[t] = score > threshold for ``persistence`` consecutive samples (undefined score = below)

Every term uses only samples <= t, so the batch detector is already causal. This
adapter keeps exactly the history those windows need (lag + W samples of rw and
v, 3 of rc, and the alarm run length), so each new event is scored from current
and past events only. The state is a plain JSON-serialisable dict so that the
consumer can checkpoint it in the same database transaction as the scores.

Differences from the batch implementation (documented, tested):

1. Rolling means: P0 uses cumulative-sum differences; this adapter averages the
   window directly. Results agree to floating-point rounding (~1e-12).
2. Gaps: P0 assumes a gap-free series. Here, a missing hour is entered as an
   undefined (NaN) sample, so windows containing it are undefined until it
   leaves them. (In P0 a NaN would make every later cumulative-sum mean NaN.)
3. Late / out-of-order events are not inserted into the past; see ``apply``.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from itertools import islice
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from aquaops_stream.contracts.telemetry import iso, parse_time
from aquaops_stream.detection.model import DetectorModel

STATE_FORMAT = 1
HOUR = timedelta(hours=1)
MAX_GAP_FILL_H = 24 * 60     # longer gaps reset the history (treated like a cold start)


def _f(x: float) -> float | None:
    return None if x is None or not math.isfinite(x) else float(x)


def _nan(x: float | None) -> float:
    return float("nan") if x is None else float(x)


@dataclass
class ScoreResult:
    event_time: datetime
    score: float               # NaN when no component is defined
    alarm: bool
    status: str                # warming_up | normal | elevated | alarm
    warmup_complete: bool
    z_water: float
    z_valve: float
    z_cond: float
    water_component_kg_h: float
    valve_component_kg_h: float
    rw_kg_h: float
    dominant: str | None
    samples_seen: int
    gap_filled_h: int

    def residuals(self) -> dict[str, float | None]:
        return {"z_water": _f(self.z_water), "z_valve": _f(self.z_valve), "z_cond": _f(self.z_cond),
                "water_balance_residual_kg_h": _f(self.water_component_kg_h),
                "valve_residual_kg_h": _f(self.valve_component_kg_h), "water_balance_raw_kg_h": _f(self.rw_kg_h)}


@dataclass
class StreamState:
    model_sha256: str
    hist_len: int
    rw: deque = field(default_factory=deque)
    v: deque = field(default_factory=deque)
    rc: deque = field(default_factory=deque)
    run: int = 0                     # consecutive samples with score > threshold
    last_time: datetime | None = None
    last_event_id: str | None = None
    samples_seen: int = 0
    events_applied: int = 0

    def to_json(self) -> dict[str, Any]:
        return {"format": STATE_FORMAT, "model_sha256": self.model_sha256, "hist_len": self.hist_len,
                "rw": [_f(x) for x in self.rw], "v": [_f(x) for x in self.v], "rc": [_f(x) for x in self.rc],
                "run": self.run, "last_time": iso(self.last_time) if self.last_time else None,
                "last_event_id": self.last_event_id, "samples_seen": self.samples_seen, "events_applied": self.events_applied}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "StreamState":
        if d.get("format") != STATE_FORMAT:
            raise ValueError(f"unsupported detector state format {d.get('format')}")
        n = int(d["hist_len"])
        return cls(d["model_sha256"], n, deque((_nan(x) for x in d["rw"]), maxlen=n), deque((_nan(x) for x in d["v"]), maxlen=n),
                   deque((_nan(x) for x in d["rc"]), maxlen=3), int(d["run"]),
                   parse_time(d["last_time"]) if d.get("last_time") else None, d.get("last_event_id"),
                   int(d["samples_seen"]), int(d["events_applied"]))


class StreamingPhysicsDetector:
    """Scores one ordered stream (one facility + cooling system) with a frozen DetectorModel."""

    def __init__(self, model: DetectorModel, state: StreamState | None = None):
        self.model = model
        self.hist_len = model.baseline_lag + max(model.baseline_window, model.window, 3)
        self.min_base = max(1, int(model.baseline_window * 0.5))      # P0 rolling_median min_frac=0.5
        st = self.model.stats_map
        self._z = {k: st[k] for k in ("water", "valve", "cond")}
        if state is None:
            state = self.fresh_state()
        if state.model_sha256 != model.model_sha256:
            raise ValueError("detector state was produced by a different model; refusing to mix models in one replay "
                             "(reset the stream state to start a new evaluation)")
        self.state = state

    def fresh_state(self) -> StreamState:
        n = self.hist_len
        return StreamState(self.model.model_sha256, n, deque(maxlen=n), deque(maxlen=n), deque(maxlen=3))

    # ------------------------------------------------------------------ classification of arrivals
    def classify_arrival(self, event_time: datetime) -> str:
        """'next' (the expected hour), 'gap' (newer, hours missing) or 'late' (not newer than the last applied
        event). Exact redeliveries are recognised earlier by event_id (database + batch), so 'late' here means a
        new event for an hour the detector has already passed: it is stored but cannot be scored causally."""
        last = self.state.last_time
        if last is None:
            return "next"
        if event_time <= last:
            return "late"
        return "next" if event_time - last == HOUR else "gap"

    # ------------------------------------------------------------------ scoring
    def _baseline(self, h: deque) -> float:
        n = len(h)
        end = n - self.model.baseline_lag           # exclusive end index of the lagged window
        if end <= 0:
            return float("nan")
        start = max(0, end - self.model.baseline_window)
        arr = np.fromiter(islice(h, start, end), float, end - start)
        ok = arr[np.isfinite(arr)]
        return float(np.median(ok)) if len(ok) >= self.min_base else float("nan")

    @staticmethod
    def _tail_mean(h: deque, w: int) -> float:
        if len(h) < w:
            return float("nan")
        vals = list(islice(h, len(h) - w, None))
        return float(sum(vals) / w)          # NaN propagates: a window containing a gap is undefined

    def _push(self, rw: float, v: float, rc: float) -> None:
        s = self.state
        s.rw.append(rw)
        s.v.append(v)
        s.rc.append(rc)
        s.samples_seen += 1

    def apply(self, event_time: datetime, event_id: str, r_water: float, e_hat: float, r_valve: float, r_cond: float) -> ScoreResult:
        """Apply one in-order event and return its score. Call ``classify_arrival`` first; duplicates and
        late events must NOT be passed here (the consumer records them without touching the state)."""
        s = self.state
        gap = 0
        if s.last_time is not None:
            steps = int((event_time - s.last_time) / HOUR)
            if steps < 1:
                raise ValueError("apply() called with an event that is not newer than the last applied event")
            gap = steps - 1
            if gap > MAX_GAP_FILL_H:
                keep = (s.events_applied, s.samples_seen)
                self.state = s = self.fresh_state()
                s.events_applied, s.samples_seen = keep
            else:
                for _ in range(gap):
                    self._push(float("nan"), float("nan"), float("nan"))
                    s.run = 0
        a, b = self.model.coef
        rw = r_water - (a + b * e_hat)
        self._push(rw, r_valve, r_cond)
        m = self.model
        water = self._tail_mean(s.rw, m.window) - (self._baseline(s.rw) if m.baseline_window > 0 else 0.0)
        valve = self._tail_mean(s.v, 3) - (self._baseline(s.v) if m.baseline_window > 0 else 0.0)
        cond = self._tail_mean(s.rc, 3)
        zw = (water - self._z["water"][0]) / self._z["water"][1]
        zv = (valve - self._z["valve"][0]) / self._z["valve"][1]
        zc = (cond - self._z["cond"][0]) / self._z["cond"][1]
        parts = {"water": abs(zw), "valve": abs(zv), "cond": float("nan") if math.isnan(zc) else max(zc, 0.0)}
        finite = {k: x for k, x in parts.items() if not math.isnan(x)}
        score = max(finite.values()) if finite else float("nan")       # == np.fmax over the three parts
        above = (not math.isnan(score)) and score > m.threshold
        s.run = s.run + 1 if above else 0
        # P0 persistent(): needs `persistence` consecutive samples; for the first samples of a series the
        # window does not exist yet, which the run counter reproduces because it starts at zero.
        alarm = s.run >= m.persistence
        warm = len(finite) == 3
        dominant = max(finite, key=finite.get) if finite else None      # P0 attribution(): argmax, NaN as -1
        if alarm:
            status = "alarm"
        elif not warm:
            status = "warming_up"
        elif above:
            status = "elevated"
        else:
            status = "normal"
        s.last_time, s.last_event_id = event_time, event_id
        s.events_applied += 1
        return ScoreResult(event_time, score, alarm, status, warm, zw, zv, zc, water, valve, rw, dominant, s.samples_seen, gap)
