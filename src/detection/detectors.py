"""Detectors with a common interface: fit(train) -> calibrate(validation) -> alarms(any).

Thresholds are calibrated on a CLEAN validation period (a different calendar
year from training and test) to meet a false-alarm-episode budget per 30 days.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Protocol

import numpy as np
from numpy.typing import NDArray

from detection.features import rolling_mean, rolling_median

F = NDArray[np.float64]
B = NDArray[np.bool_]


def persistent(exceed: B, n: int) -> B:
    """True at t when exceed held for the last n consecutive samples (last axis)."""
    if n <= 1:
        return exceed.copy()
    x = exceed.astype(np.int32)
    c = np.cumsum(np.concatenate([np.zeros(x.shape[:-1] + (1,), np.int32), x], axis=-1), axis=-1)
    out = np.zeros(x.shape, bool)
    out[..., n - 1:] = (c[..., n:] - c[..., :-n]) == n
    return out


def onsets(alarm: B) -> B:
    """True where an alarm episode starts (rising edge) along the last axis."""
    a = np.asarray(alarm, bool)
    prev = np.zeros_like(a)
    prev[..., 1:] = a[..., :-1]
    return a & ~prev


def alarm_episodes(alarm: B) -> int:
    a = np.asarray(alarm, bool)
    return int(np.sum(a[..., 1:] & ~a[..., :-1]) + np.sum(a[..., 0]))


def calibrate_threshold(score: F, persistence: int, target_per_30d: float) -> float:
    """Smallest threshold whose alarm-episode rate on ``score`` is <= target."""
    s = np.asarray(score, float)
    valid = np.isfinite(s)
    n_hours = int(valid.sum())
    budget = target_per_30d * n_hours / (30 * 24)
    cand = np.unique(np.quantile(s[valid], np.linspace(0.5, 1.0, 2001)))
    lo, hi = 0, len(cand) - 1
    s0 = np.where(valid, s, -np.inf)

    def ok(th: float) -> bool:
        return alarm_episodes(persistent(s0 > th, persistence)) <= budget

    if not ok(cand[hi]):
        return float(cand[hi])
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(cand[mid]):
            hi = mid
        else:
            lo = mid + 1
    return float(cand[lo])


class Detector(Protocol):
    name: str
    threshold: float

    def fit(self, train: Mapping[str, F]) -> "Detector": ...
    def score(self, feats: Mapping[str, F]) -> F: ...


@dataclass
class BaseDetector:
    persistence: int = 3
    threshold: float = np.inf
    name: str = "base"

    def calibrate(self, val: Mapping[str, F], target_per_30d: float) -> float:
        self.threshold = calibrate_threshold(self.score(val), self.persistence, target_per_30d)  # type: ignore[attr-defined]
        return self.threshold

    def alarms(self, feats: Mapping[str, F]) -> B:
        s = self.score(feats)  # type: ignore[attr-defined]
        return persistent(np.where(np.isfinite(s), s, -np.inf) > self.threshold, self.persistence)


@dataclass
class StaticThreshold(BaseDetector):
    """Fixed high limit on a raw metered signal (default: makeup minus blowdown, kg/h)."""
    signal: str = "m_net_kg_h"
    name: str = "static_threshold"

    def fit(self, train: Mapping[str, F]) -> "StaticThreshold":
        return self

    def score(self, feats: Mapping[str, F]) -> F:
        return np.asarray(feats[self.signal], float)


@dataclass
class PhysicsResidual(BaseDetector):
    """Max |z| over three physics residuals, each smoothed and standardised on the training year.

    * water balance: r = M - B - E_hat - D_hat, with a linear recalibration
      r ~ a + b*E_hat learned on clean training data (absorbs a constant bias in
      the nominal evaporative fraction), minus a lagged rolling baseline
      median (``baseline_window`` h ending ``baseline_lag`` h ago; 0 disables);
    * valve consistency: measured blowdown minus controller command (same lagged baseline);
    * conductivity deviation from setpoint.
    """
    window: int = 12
    baseline_window: int = 336
    baseline_lag: int = 72
    name: str = "physics_residual"
    coef: tuple[float, float] = (0.0, 0.0)
    stats: dict[str, tuple[float, float]] = field(default_factory=dict)

    def _components(self, f: Mapping[str, F]) -> dict[str, F]:
        a, b = self.coef
        rw = np.asarray(f["r_water_kg_h"]) - (a + b * np.asarray(f["e_hat_kg_h"]))
        water = rolling_mean(rw, self.window) - self._baseline(rw)
        valve_raw = np.asarray(f["r_valve_kg_h"], float)
        valve = rolling_mean(valve_raw, 3) - self._baseline(valve_raw)
        return {
            "water": water,
            "valve": valve,
            "cond": rolling_mean(np.asarray(f["r_cond"]), 3),
        }

    def _baseline(self, x: F) -> F | float:
        """Median over [t - lag - window, t - lag): absorbs slow meter drift and seasonal model
        bias; robust to faults covering less than half the window. 0 if disabled."""
        if self.baseline_window <= 0:
            return 0.0
        base = rolling_median(x, self.baseline_window)
        lagged = np.full(base.shape, np.nan)
        lagged[..., self.baseline_lag:] = base[..., : base.shape[-1] - self.baseline_lag]
        return lagged

    def fit(self, train: Mapping[str, F]) -> "PhysicsResidual":
        e = rolling_mean(np.asarray(train["e_hat_kg_h"]), self.window).ravel()
        r = rolling_mean(np.asarray(train["r_water_kg_h"]), self.window).ravel()
        ok = np.isfinite(e) & np.isfinite(r)
        b, a = np.polyfit(e[ok], r[ok], 1) if np.ptp(e[ok]) > 1e-9 else (0.0, float(np.mean(r[ok])))
        self.coef = (float(a), float(b))
        for k, v in self._components(train).items():
            v = v[np.isfinite(v)]
            self.stats[k] = (float(np.median(v)), float(max(np.std(v), 1e-9)))
        return self

    def z(self, feats: Mapping[str, F]) -> dict[str, F]:
        return {k: (v - self.stats[k][0]) / self.stats[k][1] for k, v in self._components(feats).items()}

    def _parts(self, feats: Mapping[str, F]) -> dict[str, F]:
        z = self.z(feats)
        # conductivity: high side only (over-concentration / scaling risk). Low conductivity after
        # dilution can persist for weeks when evaporation is ~0 (dry operation) and carries no
        # scaling risk; leaks and stuck-open valves are covered by the water and valve residuals.
        return {"water": np.abs(z["water"]), "valve": np.abs(z["valve"]), "cond": np.where(np.isnan(z["cond"]), np.nan, np.maximum(z["cond"], 0.0))}

    def score(self, feats: Mapping[str, F]) -> F:
        p = self._parts(feats)
        return np.fmax(np.fmax(p["water"], p["valve"]), p["cond"])

    def attribution(self, feats: Mapping[str, F]) -> NDArray[np.object_]:
        z = self._parts(feats)
        keys = list(z)
        stack = np.stack([np.nan_to_num(z[k], nan=-1) for k in keys])
        return np.array(keys, dtype=object)[np.argmax(stack, axis=0)]


IF_FEATURES = ("m_makeup_kg_h", "m_blowdown_kg_h", "m_conductivity_us_cm", "m_p_it_kw", "m_t_db_c", "m_t_wb_c",
               "e_hat_kg_h", "r_water_kg_h", "r_valve_kg_h")


@dataclass
class IsolationForestDetector(BaseDetector):
    """Isolation Forest on smoothed measured and residual features (comparison baseline)."""
    window: int = 12
    n_estimators: int = 200
    seed: int = 0
    name: str = "isolation_forest"
    model: object = None
    mu: F | None = None
    sd: F | None = None

    def _x(self, f: Mapping[str, F]) -> tuple[F, tuple[int, ...]]:
        cols = [rolling_mean(np.asarray(f[k], float), self.window) for k in IF_FEATURES]
        shape = cols[0].shape
        return np.stack([c.ravel() for c in cols], axis=1), shape

    def fit(self, train: Mapping[str, F]) -> "IsolationForestDetector":
        from sklearn.ensemble import IsolationForest

        x, _ = self._x(train)
        x = x[np.all(np.isfinite(x), axis=1)]
        self.mu, self.sd = x.mean(0), x.std(0) + 1e-9
        self.model = IsolationForest(n_estimators=self.n_estimators, random_state=self.seed, n_jobs=1).fit((x - self.mu) / self.sd)
        return self

    def score(self, feats: Mapping[str, F]) -> F:
        x, shape = self._x(feats)
        ok = np.all(np.isfinite(x), axis=1)
        s = np.full(len(x), np.nan)
        if ok.any():
            s[ok] = -self.model.score_samples((x[ok] - self.mu) / self.sd)  # type: ignore[union-attr]
        return s.reshape(shape)
