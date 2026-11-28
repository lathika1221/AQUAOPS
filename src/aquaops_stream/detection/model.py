"""Model preparation: fit the P0 physics detector on 2022, calibrate on 2023, serialise.

    python -m aquaops_stream.detection.model prepare            # all sites and modes
    python -m aquaops_stream.detection.model show --site dublin --mode warm_water

The detector is P0's ``PhysicsResidual`` constructed exactly as P0's
``make_detectors`` does, fitted with its own ``fit`` and calibrated with its own
``calibrate`` (false-alarm budget per 30 days on the CLEAN validation year).
The 2024 test year is never read here, so the streaming replay of 2024 cannot
leak into the thresholds.

Difference from the P0 batch run: P0 fitted on in-memory full-precision series;
here the detector is fitted from the processed CSV files that the stream also
replays (P0 wrote them with 4 significant digits). Thresholds therefore differ
slightly from ``reports/detector_thresholds.csv``; ``prepare`` records both.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from aquaops_stream import p0
from aquaops_stream.processing.features import EVENT_TO_P0, FEATURE_KEYS, features_from_columns
from aquaops_stream.replay.datasets import MEAS_MAP, StreamSpec, file_sha256
from aquaops_stream.settings import MODES, ROOT, SITES, models_dir

MODEL_FORMAT = "aquaops.physics_residual.v1"
DETECTOR = "physics_residual"


@dataclass(frozen=True)
class DetectorModel:
    """Immutable, serialisable parameters of one fitted and calibrated P0 PhysicsResidual detector."""
    site: str
    mode: str
    persistence: int
    window: int
    baseline_window: int
    baseline_lag: int
    coef: tuple[float, float]
    stats: tuple[tuple[str, float, float], ...]       # (component, median, std) from the training year
    threshold: float
    metadata: tuple[tuple[str, Any], ...] = ()

    def params(self) -> dict[str, Any]:
        return {"site": self.site, "mode": self.mode, "persistence": self.persistence, "window": self.window,
                "baseline_window": self.baseline_window, "baseline_lag": self.baseline_lag,
                "coef": list(self.coef), "stats": {k: [m, s] for k, m, s in self.stats}, "threshold": self.threshold}

    @cached_property
    def model_sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.params(), sort_keys=True).encode()).hexdigest()

    @cached_property
    def detector_version(self) -> str:
        return f"{DETECTOR}-v1+{self.model_sha256[:12]}"

    @property
    def stats_map(self) -> dict[str, tuple[float, float]]:
        return {k: (m, s) for k, m, s in self.stats}

    def to_p0(self) -> p0.PhysicsResidual:
        """Equivalent P0 batch detector (used by the batch-vs-stream equivalence checks)."""
        d = p0.PhysicsResidual(persistence=self.persistence, window=self.window, baseline_window=self.baseline_window,
                               baseline_lag=self.baseline_lag)
        d.coef = self.coef
        d.stats = dict(self.stats_map)
        d.threshold = self.threshold
        return d

    @property
    def min_history_h(self) -> int:
        """Samples after which every score component is defined (contiguous hourly data)."""
        need_base = self.baseline_lag + max(1, int(self.baseline_window * 0.5)) - 1
        return max(self.window - 1, 2, need_base) + 1

    def to_json(self) -> dict[str, Any]:
        return {"model_format": MODEL_FORMAT, "detector": DETECTOR, "detector_version": self.detector_version,
                "model_sha256": self.model_sha256, "params": self.params(), "metadata": dict(self.metadata)}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "DetectorModel":
        if d.get("model_format") != MODEL_FORMAT:
            raise ValueError(f"unsupported model format {d.get('model_format')}")
        p = d["params"]
        m = cls(p["site"], p["mode"], int(p["persistence"]), int(p["window"]), int(p["baseline_window"]), int(p["baseline_lag"]),
                (float(p["coef"][0]), float(p["coef"][1])), tuple((k, float(v[0]), float(v[1])) for k, v in sorted(p["stats"].items())),
                float(p["threshold"]), tuple(sorted(d.get("metadata", {}).items())))
        if d.get("model_sha256") and d["model_sha256"] != m.model_sha256:
            raise ValueError(f"model file for {m.site}/{m.mode} was modified: hash mismatch")
        return m


def model_path(site: str, mode: str, root: Path | None = None) -> Path:
    return (root or models_dir()) / f"{DETECTOR}_{site}_{mode}.json"


def load_model(site: str, mode: str, root: Path | None = None) -> DetectorModel:
    p = model_path(site, mode, root)
    if not p.exists():
        raise FileNotFoundError(f"{p} missing: run `python -m aquaops_stream.detection.model prepare`")
    return DetectorModel.from_json(json.loads(p.read_text()))


def load_all(root: Path | None = None) -> dict[tuple[str, str], DetectorModel]:
    return {(s, m): load_model(s, m, root) for s in SITES for m in MODES}


def _p0_threshold(site: str, mode: str) -> float | None:
    p = ROOT / "reports" / "detector_thresholds.csv"
    if not p.exists():
        return None
    t = pd.read_csv(p)
    r = t[(t.site == site) & (t["mode"] == mode) & (t.detector == DETECTOR)]
    return float(r.threshold.iloc[0]) if len(r) else None


def fit_model(site: str, mode: str, cfg: dict[str, Any] | None = None) -> DetectorModel:
    cfg = cfg or p0.load_cfg()
    fac = p0.facility(cfg)
    spec = StreamSpec(site, mode, "clean")
    df = pd.read_csv(spec.path, usecols=["time_utc", *MEAS_MAP.values()], parse_dates=["time_utc"])
    df = df.sort_values("time_utc").reset_index(drop=True)
    cols = {k: df[v].to_numpy(float) for k, v in MEAS_MAP.items() if k in EVENT_TO_P0}
    feats = features_from_columns(cols, mode, fac)
    splits = p0.split_indices(df["time_utc"], cfg)
    tr = {k: feats[k][splits["train"]] for k in FEATURE_KEYS}
    va = {k: feats[k][splits["validation"]] for k in FEATURE_KEYS}
    d = cfg["detection"]
    det = p0.PhysicsResidual(persistence=int(d["min_persistence_h"]), window=int(d["physics"]["smoothing_window_h"]),
                             baseline_window=int(d["physics"]["baseline_window_h"]), baseline_lag=int(d["physics"]["baseline_lag_h"]))
    det.fit(tr)
    target = float(d["false_alarm_target_per_30d"])
    thr = det.calibrate(va, target)
    va_fa = p0.p0_metrics.false_alarms_per_30d(det.alarms(va))
    meta = {
        "source_commit": p0.git_commit(), "p0_config_sha256": p0.config_sha256(),
        "training_dataset": spec.path.name, "training_dataset_sha256": file_sha256(spec.path),
        "train_period": list(cfg["splits"]["train"]), "calibration_period": list(cfg["splits"]["validation"]),
        "test_period_not_used": list(cfg["splits"]["test"]),
        "calibration_target_false_alarms_per_30d": target, "validation_false_alarms_per_30d": va_fa,
        "p0_batch_threshold_reference": _p0_threshold(site, mode),
        "fitted_on": "P0 processed CSV (4 significant digits), not P0 in-memory arrays",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "synthetic_training_data": True,
    }
    return DetectorModel(site, mode, det.persistence, det.window, det.baseline_window, det.baseline_lag,
                         (float(det.coef[0]), float(det.coef[1])), tuple((k, float(m), float(s)) for k, (m, s) in sorted(det.stats.items())),
                         float(thr), tuple(sorted(meta.items())))


def prepare(sites: list[str] | None = None, modes: list[str] | None = None, root: Path | None = None) -> list[DetectorModel]:
    out = root or models_dir()
    out.mkdir(parents=True, exist_ok=True)
    models = []
    for s in sites or SITES:
        for m in modes or MODES:
            mdl = fit_model(s, m)
            model_path(s, m, out).write_text(json.dumps(mdl.to_json(), indent=2, sort_keys=True) + "\n")
            meta = dict(mdl.metadata)
            print(f"{s}/{m}: {mdl.detector_version} threshold={mdl.threshold:.4f} (P0 batch {meta['p0_batch_threshold_reference']}) "
                  f"validation FA/30d={meta['validation_false_alarms_per_30d']:.3f}", flush=True)
            models.append(mdl)
    return models


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.detection.model")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prepare")
    pr.add_argument("--sites", nargs="*")
    pr.add_argument("--modes", nargs="*")
    sh = sub.add_parser("show")
    sh.add_argument("--site", required=True)
    sh.add_argument("--mode", required=True)
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare(a.sites, a.modes)
    else:
        print(json.dumps(load_model(a.site, a.mode).to_json(), indent=2))


if __name__ == "__main__":
    main()

