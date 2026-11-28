"""Batch (P0) versus streaming scores on identical, ordered inputs.

    python -m aquaops_stream.detection.equivalence            # all sites/modes/variants, 2024 test year
    python -m aquaops_stream.detection.equivalence --restart-every 500   # also checkpoint/restore the state

The batch reference is P0's own ``PhysicsResidual.score`` / ``alarms`` evaluated on
the test-year slice, exactly as ``evaluation.pipeline.run`` evaluates it. The
stream reference feeds the same rows one by one through ``StreamingPhysicsDetector``;
with ``--restart-every N`` the state is serialised to JSON and restored every N
events, as the consumer does after a restart.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from aquaops_stream import p0
from aquaops_stream.detection.model import DetectorModel, load_model
from aquaops_stream.detection.streaming import StreamingPhysicsDetector, StreamState
from aquaops_stream.processing.features import EVENT_TO_P0, features_from_columns
from aquaops_stream.replay.datasets import MEAS_MAP, StreamSpec, load_frame, resolve_streams
from aquaops_stream.settings import ROOT

ABS_TOL = 1e-9          # z-score units
REL_TOL = 1e-9


def batch_scores(model: DetectorModel, feats: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray]]:
    det = model.to_p0()
    return det.score(feats), det.alarms(feats), det.z(feats)


def stream_scores(model: DetectorModel, feats: dict[str, np.ndarray], times: pd.DatetimeIndex,
                  restart_every: int = 0) -> tuple[np.ndarray, np.ndarray, list[str]]:
    det = StreamingPhysicsDetector(model)
    n = len(times)
    s, a, st = np.full(n, np.nan), np.zeros(n, bool), []
    for i in range(n):
        if restart_every and i and i % restart_every == 0:
            det = StreamingPhysicsDetector(model, StreamState.from_json(json.loads(json.dumps(det.state.to_json()))))
        t = times[i].to_pydatetime()
        assert det.classify_arrival(t) in ("next", "gap")
        r = det.apply(t, str(i), feats["r_water_kg_h"][i], feats["e_hat_kg_h"][i], feats["r_valve_kg_h"][i], feats["r_cond"][i])
        s[i], a[i] = r.score, r.alarm
        st.append(r.status)
    return s, a, st


def compare(spec: StreamSpec, start: str, end: str, restart_every: int = 0) -> dict[str, Any]:
    cfg = p0.load_cfg()
    fac = p0.facility(cfg)
    model = load_model(spec.site, spec.mode)
    df = load_frame(spec, start, end)
    cols = {k: df[v].to_numpy(float) for k, v in MEAS_MAP.items() if k in EVENT_TO_P0}
    feats = features_from_columns(cols, spec.mode, fac)
    times = pd.DatetimeIndex(df.time_utc).tz_localize("UTC")
    bs, ba, _ = batch_scores(model, feats)
    ss, sa, status = stream_scores(model, feats, times, restart_every)
    both = np.isfinite(bs) & np.isfinite(ss)
    nan_match = bool(np.array_equal(np.isnan(bs), np.isnan(ss)))
    diff = np.abs(bs[both] - ss[both])
    tol = ABS_TOL + REL_TOL * np.abs(bs[both])
    st = pd.Series(status)
    return {
        "site": spec.site, "mode": spec.mode, "variant": spec.variant, "start": start, "end": end, "n_events": int(len(df)),
        "restart_every": restart_every, "detector_version": model.detector_version,
        "undefined_score_positions_identical": nan_match, "n_scored_both": int(both.sum()),
        "max_abs_score_diff": float(diff.max()) if len(diff) else 0.0,
        "n_score_outside_tolerance": int(np.sum(diff > tol)), "alarm_mismatches": int(np.sum(ba != sa)),
        "alarm_hours_batch": int(ba.sum()), "alarm_hours_stream": int(sa.sum()),
        "warming_up_events": int((st == "warming_up").sum()), "min_history_h": model.min_history_h,
        "equivalent": bool(nan_match and np.all(diff <= tol) and np.array_equal(ba, sa)),
    }


def main() -> None:
    cfg = p0.load_cfg()
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.detection.equivalence")
    ap.add_argument("--site", default="all")
    ap.add_argument("--mode", default="all")
    ap.add_argument("--variant", default="all")
    ap.add_argument("--start", default=cfg["splits"]["test"][0])
    ap.add_argument("--end", default=cfg["splits"]["test"][1])
    ap.add_argument("--restart-every", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "reports" / "p1" / "batch_stream_equivalence.csv"))
    a = ap.parse_args()
    rows = [compare(s, a.start, a.end, a.restart_every) for s in resolve_streams(a.site, a.mode, a.variant)]
    df = pd.DataFrame(rows)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(a.out, index=False)
    print(df[["site", "mode", "variant", "n_events", "max_abs_score_diff", "alarm_mismatches", "equivalent"]].to_string(index=False))
    if not df.equivalent.all():
        raise SystemExit("batch and streaming scores are NOT equivalent for some streams")


if __name__ == "__main__":
    main()
