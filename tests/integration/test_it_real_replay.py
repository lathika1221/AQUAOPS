"""Replay CLI with real P0 data -> Redpanda -> consumer -> TimescaleDB, compared with the batch detector."""
from __future__ import annotations

import uuid

import numpy as np
import psycopg
import pytest

from aquaops_stream import p0
from aquaops_stream.detection.equivalence import batch_scores
from aquaops_stream.detection.model import load_model
from aquaops_stream.processing.features import EVENT_TO_P0, features_from_columns
from aquaops_stream.replay.cli import build_parser, run
from aquaops_stream.replay.datasets import MEAS_MAP, StreamSpec, load_frame
from pipeline_helpers import consumer, drain

SPEC = StreamSpec("dublin", "warm_water", "fault_injected")
pytestmark = pytest.mark.skipif(not SPEC.path.exists(), reason="P0 processed datasets not generated (make data)")


def test_replay_cli_end_to_end_matches_batch(dbs, ks, monkeypatch):
    monkeypatch.setenv("AQUAOPS_DB_NAME", dbs["app"].dbname)
    monkeypatch.setenv("AQUAOPS_TOPIC_SUFFIX", ks.topic_raw.split(".v1")[1])
    monkeypatch.setenv("AQUAOPS_TOPIC_PARTITIONS", "3")
    args = build_parser().parse_args(["--site", "dublin", "--mode", "warm_water", "--dataset", "fault-injected", "--speed", "0",
                                      "--start", "2024-01-01", "--end", "2024-03-31", "--replay-id", f"it-{uuid.uuid4().hex[:6]}"])
    summary = run(args)
    assert summary["status"] == "completed" and summary["delivered"] == 91 * 24
    c = consumer(ks, dbs["app"], f"it-{uuid.uuid4().hex[:6]}", batch=500)
    try:
        drain(c)
    finally:
        c.close()
    model = load_model("dublin", "warm_water")
    df = load_frame(SPEC, "2024-01-01", "2024-03-31")
    cols = {k: df[v].to_numpy(float) for k, v in MEAS_MAP.items() if k in EVENT_TO_P0}
    bs, ba, _ = batch_scores(model, features_from_columns(cols, "warm_water", p0.facility()))
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as conn:  # type: ignore[arg-type]
        # the session database also holds other tests' synthetic years for this stream: restrict to the replayed range
        rows = conn.execute("SELECT anomaly_score, alarm FROM anomaly_scores WHERE facility_id=%s AND cooling_mode=%s "
                            "AND event_time >= '2024-01-01' AND event_time < '2024-04-01' ORDER BY event_time",
                            (SPEC.facility_id, "warm_water")).fetchall()
        rr = conn.execute("SELECT status, events_published FROM replay_runs WHERE replay_id=%s", (args.replay_id,)).fetchone()
    ss = np.array([np.nan if r[0] is None else r[0] for r in rows])
    assert len(ss) == len(bs)
    assert np.array_equal(np.isnan(ss), np.isnan(bs))
    ok = ~np.isnan(bs)
    np.testing.assert_allclose(ss[ok], bs[ok], rtol=1e-9, atol=1e-9)
    assert np.array_equal(np.array([r[1] for r in rows]), ba)
    assert rr == ("completed", 91 * 24)
