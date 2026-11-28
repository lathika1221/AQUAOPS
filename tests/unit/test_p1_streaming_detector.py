"""Streaming adapter vs the P0 batch PhysicsResidual on identical ordered inputs (synthetic arrays)."""
from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pytest

from aquaops_stream.detection.model import DetectorModel
from aquaops_stream.detection.streaming import StreamingPhysicsDetector, StreamState
from p1_helpers import T0, toy_model


def series(n: int, seed: int = 0, fault_at: int | None = None) -> dict[str, np.ndarray]:
    r = np.random.default_rng(seed)
    e_hat = 9000 + 2000 * np.sin(np.arange(n) / 24 * 2 * np.pi) + r.normal(0, 100, n)
    rw = 50 + 0.02 * e_hat + r.normal(0, 250, n)
    if fault_at is not None:
        rw[fault_at:fault_at + 30] += 2500.0
    return {"r_water_kg_h": rw, "e_hat_kg_h": e_hat, "r_valve_kg_h": r.normal(0, 60, n), "r_cond": r.normal(0, 0.02, n)}


def run_stream(model: DetectorModel, f: dict[str, np.ndarray], restart_every: int = 0):
    det = StreamingPhysicsDetector(model)
    out = []
    for i in range(len(f["r_cond"])):
        if restart_every and i and i % restart_every == 0:
            det = StreamingPhysicsDetector(model, StreamState.from_json(json.loads(json.dumps(det.state.to_json()))))
        out.append(det.apply(T0 + timedelta(hours=i), str(i), f["r_water_kg_h"][i], f["e_hat_kg_h"][i], f["r_valve_kg_h"][i], f["r_cond"][i]))
    return det, out


@pytest.mark.parametrize("restart_every", [0, 7, 50])
def test_stream_equals_batch(restart_every):
    m = toy_model()
    f = series(400, fault_at=200)
    batch = m.to_p0()
    bs, ba = batch.score(f), batch.alarms(f)
    _, res = run_stream(m, f, restart_every)
    ss = np.array([r.score for r in res])
    sa = np.array([r.alarm for r in res])
    assert np.array_equal(np.isnan(bs), np.isnan(ss))
    ok = ~np.isnan(bs)
    np.testing.assert_allclose(ss[ok], bs[ok], rtol=1e-9, atol=1e-9)
    assert np.array_equal(sa, ba)
    assert sa[200:240].any()            # the injected step is detected
    # P0 attribution agrees wherever every component is defined
    attr = batch.attribution(f)
    warm = np.array([r.warmup_complete for r in res])
    assert all(r.dominant == a for r, a, w in zip(res, attr, warm) if w)


def test_warmup_is_reported_explicitly():
    m = toy_model()
    _, res = run_stream(m, series(60))
    first_full = next(i for i, r in enumerate(res) if r.warmup_complete)
    assert first_full + 1 == m.min_history_h
    assert all(r.status in ("warming_up", "alarm") for r in res[:first_full])
    assert all(r.status != "warming_up" for r in res[first_full:])


def test_scores_are_causal():
    """Changing future observations must not change any past score."""
    m = toy_model()
    f = series(300)
    g = {k: v.copy() for k, v in f.items()}
    g["r_water_kg_h"][150:] += 1e5
    _, a = run_stream(m, f)
    _, b = run_stream(m, g)
    np.testing.assert_array_equal([r.score for r in a[:150]], [r.score for r in b[:150]])


def test_arrival_classification_and_gap_handling():
    m = toy_model()
    det = StreamingPhysicsDetector(m)
    f = series(10)
    det.apply(T0, "a", f["r_water_kg_h"][0], f["e_hat_kg_h"][0], f["r_valve_kg_h"][0], f["r_cond"][0])
    assert det.classify_arrival(T0 + timedelta(hours=1)) == "next"
    assert det.classify_arrival(T0 + timedelta(hours=4)) == "gap"
    assert det.classify_arrival(T0) == "late"
    assert det.classify_arrival(T0 - timedelta(hours=2)) == "late"
    r = det.apply(T0 + timedelta(hours=4), "b", 0.0, 9000.0, 0.0, 0.0)
    assert r.gap_filled_h == 3 and det.state.samples_seen == 5 and det.state.events_applied == 2
    with pytest.raises(ValueError):
        det.apply(T0 + timedelta(hours=2), "c", 0.0, 9000.0, 0.0, 0.0)


def test_state_from_another_model_is_refused():
    a, b = toy_model(threshold=3.0), toy_model(threshold=3.5)
    st = StreamingPhysicsDetector(a).state
    with pytest.raises(ValueError, match="different model"):
        StreamingPhysicsDetector(b, st)


def test_model_json_roundtrip_and_tamper_detection():
    m = toy_model()
    d = m.to_json()
    assert DetectorModel.from_json(json.loads(json.dumps(d))) == m
    d["params"]["threshold"] = 99.0
    with pytest.raises(ValueError, match="hash mismatch"):
        DetectorModel.from_json(d)
