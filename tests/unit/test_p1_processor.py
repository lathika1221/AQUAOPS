"""Batch processor: DLQ routing, duplicates, late events, idempotent state handling (in-memory store)."""
from __future__ import annotations

import json
from typing import Any

import pytest

from aquaops_stream.processing.processor import Message, Processor
from p1_helpers import key_of, make_event, payload, toy_model


class MemStore:
    """Stands in for the database: committed telemetry ids and checkpoints."""

    def __init__(self) -> None:
        self.ids: set[str] = set()
        self.cp: dict[str, dict[str, Any]] = {}

    def load_checkpoint(self, pipeline: str, key: str):
        return self.cp.get(key)

    def existing_event_ids(self, ids: list[str]) -> set[str]:
        return self.ids & set(ids)

    def commit(self, res) -> None:
        self.ids |= {r["event_id"] for r in res.telemetry}
        for c in res.checkpoints:
            stored = self.cp.get(c["stream_key"])
            assert (stored["revision"] if stored else 0) == c["expected_revision"], "stale checkpoint"
            self.cp[c["stream_key"]] = json.loads(json.dumps({**{k: c[k] for k in ("model_sha256", "events_applied", "detector_state",
                                                                                   "incident_state")},
                                                              "revision": c["expected_revision"] + 1}, default=str))


def msgs(events, start_offset=0, partition=0):
    return [Message("raw", partition, start_offset + i, key_of(e), payload(e)) for i, e in enumerate(events)]


@pytest.fixture()
def proc():
    store = MemStore()
    return Processor({("chennai", "chiller_tower"): toy_model()}, store, "test", "c1"), store


def run(p, store, batch):
    res = p.process(batch)
    store.commit(res)
    p.commit_state(res)
    return res


def test_valid_batch_is_scored_in_order(proc):
    p, store = proc
    res = run(p, store, msgs([make_event(i) for i in range(30)]))
    assert res.counters.processed == 30 and res.counters.scored == 30 and not res.dlq
    assert [s["event_time"] for s in res.scores] == sorted(s["event_time"] for s in res.scores)
    assert res.offsets[("raw", 0)] == 30
    assert all(s["synthetic"] for s in res.scores)
    assert {"z_water", "z_valve", "z_cond"} <= set(res.scores[-1]["residuals"])


def test_duplicates_are_not_applied_twice(proc):
    p, store = proc
    evs = [make_event(i) for i in range(20)]
    run(p, store, msgs(evs))
    before = p.cache["sim-chennai-fault_injected|chiller_tower"].detector.state.to_json()
    res = run(p, store, msgs(evs[5:15], start_offset=20) + msgs([evs[19]], start_offset=40))
    assert res.counters.duplicates == 11 and res.counters.processed == 0 and not res.scores
    assert p.cache["sim-chennai-fault_injected|chiller_tower"].detector.state.to_json() == before
    assert {d["category"] for d in res.dq} == {"duplicate"}


def test_duplicate_inside_one_batch(proc):
    p, store = proc
    e = make_event(0)
    res = run(p, store, msgs([e, e]))
    assert res.counters.processed == 1 and res.counters.duplicates == 1


@pytest.mark.parametrize("bad,reason", [
    (b"{oops", "malformed_json"),
    (payload({k: v for k, v in make_event(1).items() if k != "makeup_kg_h"}), "missing_required_measurement"),
    (payload(make_event(1, event_time_utc="2024-01-01T06:00:00+05:30")), "invalid_timestamp"),
])
def test_invalid_messages_go_to_dlq(proc, bad, reason):
    p, store = proc
    res = run(p, store, [Message("raw", 0, 7, b"k", bad)])
    assert res.counters.rejected == 1 and len(res.dlq) == 1
    env = json.loads(res.dlq[0][1])
    assert env["reason"] == reason and env["source_offset"] == 7
    assert res.dq[0]["sent_to_dlq"] and res.dq[0]["category"] == "rejected"
    assert res.offsets[("raw", 0)] == 8          # a poison message never blocks the partition


def test_key_mismatch_rejected(proc):
    p, store = proc
    e = make_event(0)
    res = run(p, store, [Message("raw", 0, 0, b"other|key", payload(e))])
    assert json.loads(res.dlq[0][1])["reason"] == "partition_key_mismatch"


def test_redelivered_hour_is_a_duplicate_and_older_new_hour_is_late(proc):
    p, store = proc
    run(p, store, msgs([make_event(i) for i in range(10)]))
    res = run(p, store, msgs([make_event(4, makeup_kg_h=1.0)], 10))        # same facility/mode/hour -> same id
    assert res.counters.duplicates == 1 and not res.telemetry
    run(p, store, msgs([make_event(i) for i in range(12, 15)], 11))         # hours 10 and 11 never arrived (gap)
    res = run(p, store, msgs([make_event(10)], 20))                         # hour 10 arrives after hour 14
    assert res.counters.late == 1 and res.telemetry[0]["arrival_status"] == "late" and not res.scores
    assert res.dq[0]["category"] == "late"


def test_gap_marks_data_quality(proc):
    p, store = proc
    res = run(p, store, msgs([make_event(0), make_event(1), make_event(5)]))
    assert res.counters.gaps == 1
    assert res.scores[-1]["data_quality_status"] == "gap_before"
    assert any(i["category"] == "data_quality" for i in res.incidents.values())


def test_failed_transaction_leaves_committed_state_untouched(proc):
    p, store = proc
    run(p, store, msgs([make_event(i) for i in range(10)]))
    key = "sim-chennai-fault_injected|chiller_tower"
    committed = p.cache[key].detector.state.to_json()
    batch = msgs([make_event(i) for i in range(10, 20)], 10)
    r1 = p.process(batch)                          # "transaction fails": no store.commit, no commit_state
    assert p.cache[key].detector.state.to_json() == committed
    r2 = p.process(batch)                          # redelivery after the failure gives identical output
    assert [s["anomaly_score"] for s in r1.scores] == [s["anomaly_score"] for s in r2.scores]


def test_state_survives_restart_via_checkpoint(proc):
    p, store = proc
    evs = [make_event(i) for i in range(60)]
    run(p, store, msgs(evs[:30]))
    p2 = Processor({("chennai", "chiller_tower"): toy_model()}, store, "test", "c2")      # new process
    a = run(p2, store, msgs(evs[30:], 30))
    ref = Processor({("chennai", "chiller_tower"): toy_model()}, MemStore(), "test", "ref").process(msgs(evs))
    assert [s["anomaly_score"] for s in a.scores] == [s["anomaly_score"] for s in ref.scores[30:]]


def test_model_change_is_refused(proc):
    p, store = proc
    run(p, store, msgs([make_event(i) for i in range(5)]))
    p2 = Processor({("chennai", "chiller_tower"): toy_model(threshold=9.0)}, store, "test", "c2")
    with pytest.raises(RuntimeError, match="immutable"):
        p2.process(msgs([make_event(5)], 5))
