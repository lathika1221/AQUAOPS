"""Real Redpanda + TimescaleDB: delivery semantics, DLQ, duplicates, late events, crashes and DB failures."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import psycopg
import pytest

from aquaops_stream.consumer.runner import DatabaseUnavailable
from aquaops_stream.detection.model import load_model
from aquaops_stream.processing.processor import Processor
from p1_helpers import key_of, make_event, payload
from pipeline_helpers import committed, consumer, drain, events, publish, publish_events, read_topic

STREAMS = {  # each test uses its own simulated stream and time base so tests never share telemetry
    "e2e": ("chennai", "chiller_tower", "fault_injected", 2011),
    "crash_after": ("dublin", "chiller_tower", "fault_injected", 2012),
    "crash_before": ("dublin", "warm_water", "fault_injected", 2013),
    "db_blip": ("phoenix", "chiller_tower", "fault_injected", 2014),
    "db_down": ("phoenix", "warm_water", "fault_injected", 2015),
    "late": ("chennai", "warm_water", "fault_injected", 2016),
    "restart": ("chennai", "chiller_tower", "clean", 2017),
}


def stream_events(name: str, n: int):
    site, mode, variant, year = STREAMS[name]
    return events(n, datetime(year, 1, 1, tzinfo=timezone.utc), site=site, mode=mode, variant=variant)


def q(dbs, sql, *args):
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
        return c.execute(sql, args).fetchall()


def reference_scores(evs):
    """Scores from the processor on a clean in-memory store: the logical result a single clean pass produces."""
    class Mem:
        def load_checkpoint(self, *_):
            return None

        def existing_event_ids(self, ids):
            return set()

    site, mode = evs[0]["site"], evs[0]["cooling_mode"]
    p = Processor({(site, mode): load_model(site, mode)}, Mem(), "ref", "ref")
    from aquaops_stream.processing.processor import Message
    res = p.process([Message("t", 0, i, key_of(e), payload(e)) for i, e in enumerate(evs)])
    return [(s["event_id"], s["anomaly_score"], s["alarm"]) for s in res.scores]


def stored_scores(dbs, evs):
    rows = q(dbs, "SELECT event_id, anomaly_score, alarm FROM anomaly_scores WHERE facility_id=%s AND cooling_mode=%s "
                  "AND event_time >= %s ORDER BY event_time", evs[0]["facility_id"], evs[0]["cooling_mode"], evs[0]["event_time_utc"])
    return [tuple(r) for r in rows]


def assert_same_scores(a, b):
    assert [x[0] for x in a] == [x[0] for x in b]
    for (_, sa, aa), (_, sb, ab) in zip(a, b):
        assert aa == ab
        assert (sa is None and sb is None) or abs(sa - sb) <= 1e-9 * max(1.0, abs(sb))


def test_end_to_end_dlq_and_duplicate_replay(dbs, ks):
    evs = stream_events("e2e", 120)
    bad = [(key_of(evs[0]), b"{not json"),
           (key_of(evs[0]), payload({k: v for k, v in evs[1].items() if k != "makeup_kg_h"})),
           (key_of(evs[0]), payload({**evs[2], "event_time_utc": evs[2]["event_time_utc"].replace("Z", "+05:30")}))]
    publish(ks, [(key_of(e), payload(e)) for e in evs[:60]] + bad + [(key_of(e), payload(e)) for e in evs[60:]])
    group = f"it-{uuid.uuid4().hex[:6]}"
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
    finally:
        c.close()
    fid, mode = evs[0]["facility_id"], evs[0]["cooling_mode"]
    assert q(dbs, "SELECT count(*) FROM telemetry_events WHERE facility_id=%s AND cooling_mode=%s", fid, mode)[0][0] == 120
    assert q(dbs, "SELECT count(*) FROM anomaly_scores WHERE facility_id=%s AND cooling_mode=%s", fid, mode)[0][0] == 120
    reasons = sorted(json.loads(m)["reason"] for m in read_topic(ks, ks.topic_dlq))
    assert reasons == ["invalid_timestamp", "malformed_json", "missing_required_measurement"]
    assert_same_scores(stored_scores(dbs, evs), reference_scores(evs))
    assert sum(o for o in committed(ks, group).values() if o >= 0) == 123                     # offsets committed after the DB writes
    # replay the same dataset again: no new logical records
    publish_events(ks, evs)
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
        assert c.metrics.duplicates == 120
    finally:
        c.close()
    assert q(dbs, "SELECT count(*) FROM telemetry_events WHERE facility_id=%s AND cooling_mode=%s", fid, mode)[0][0] == 120
    assert q(dbs, "SELECT count(*) FROM anomaly_scores WHERE facility_id=%s AND cooling_mode=%s", fid, mode)[0][0] == 120


@pytest.mark.parametrize("point,name", [("after_db_commit", "crash_after"), ("before_db_commit", "crash_before")])
def test_crash_and_restart_keeps_logical_result(dbs, ks, point, name):
    evs = stream_events(name, 200)
    publish_events(ks, evs)
    group = f"it-{uuid.uuid4().hex[:6]}"

    def crash(batch_no):
        if batch_no == 2:
            raise SystemExit(f"simulated crash at {point}")

    c = consumer(ks, dbs["app"], group, batch=50, hooks={point: crash})
    with pytest.raises(SystemExit):
        drain(c)
    c.consumer.close()          # process "dies": no offset commit for the in-flight batch
    c.consumer = None
    c.close()
    c2 = consumer(ks, dbs["app"], group, batch=50)
    try:
        drain(c2)
        dup = c2.metrics.duplicates
    finally:
        c2.close()
    fid, mode = evs[0]["facility_id"], evs[0]["cooling_mode"]
    assert q(dbs, "SELECT count(*) FROM telemetry_events WHERE facility_id=%s AND cooling_mode=%s", fid, mode)[0][0] == 200
    assert_same_scores(stored_scores(dbs, evs), reference_scores(evs))
    applied = q(dbs, "SELECT events_applied FROM pipeline_checkpoints WHERE pipeline=%s", group)[0][0]
    assert applied == 200                                         # every event applied to detector state exactly once
    assert dup == (50 if point == "after_db_commit" else 0)       # committed-but-unacknowledged batch is redelivered


def test_temporary_db_failure_is_retried(dbs, ks, owner_conn):
    evs = stream_events("db_blip", 150)
    publish_events(ks, evs)
    group = f"it-{uuid.uuid4().hex[:6]}"
    state = {"done": False}

    def kill_connection(batch_no):
        if batch_no == 2 and not state["done"]:
            state["done"] = True
            owner_conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s AND datname = %s "
                               "AND pid <> pg_backend_pid()", (dbs["app"].user, dbs["app"].dbname))

    c = consumer(ks, dbs["app"], group, batch=50, hooks={"before_db_commit": kill_connection})
    try:
        drain(c)
        failures = c.metrics.db_failures
    finally:
        c.close()
    assert failures >= 1
    assert_same_scores(stored_scores(dbs, evs), reference_scores(evs))


def test_database_unavailable_commits_no_offsets(dbs, ks, monkeypatch):
    from dataclasses import replace
    monkeypatch.setenv("AQUAOPS_DB_RETRIES", "2")
    evs = stream_events("db_down", 80)
    publish_events(ks, evs)
    group = f"it-{uuid.uuid4().hex[:6]}"
    broken = replace(dbs["app"], port=1)                      # nothing listens there: database unavailable
    c = consumer(ks, broken, group)
    try:
        with pytest.raises(DatabaseUnavailable):
            for _ in range(40):
                msgs = c.poll_batch(0.5)
                if msgs:
                    c.handle(msgs)
    finally:
        c.close()
    assert all(o < 0 for o in committed(ks, group).values())   # nothing acknowledged while the DB was down
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
    finally:
        c.close()
    assert_same_scores(stored_scores(dbs, evs), reference_scores(evs))


def test_out_of_order_and_late_events(dbs, ks):
    evs = stream_events("late", 20)
    order = evs[:10] + evs[12:15] + [evs[10]] + evs[15:]           # hours 10-11 missing, then hour 10 arrives late
    publish_events(ks, order)
    group = f"it-{uuid.uuid4().hex[:6]}"
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
    finally:
        c.close()
    rows = dict(q(dbs, "SELECT event_id, arrival_status FROM telemetry_events WHERE facility_id=%s AND cooling_mode=%s",
                  evs[0]["facility_id"], evs[0]["cooling_mode"]))
    assert rows[evs[10]["event_id"]] == "late" and rows[evs[12]["event_id"]] == "gap"
    scored = {r[0] for r in q(dbs, "SELECT event_id FROM anomaly_scores WHERE facility_id=%s AND cooling_mode=%s",
                              evs[0]["facility_id"], evs[0]["cooling_mode"])}
    assert evs[10]["event_id"] not in scored and evs[11]["event_id"] not in scored and len(scored) == 18
    cats = dict(q(dbs, "SELECT category, count(*) FROM data_quality_events WHERE facility_id=%s GROUP BY 1", evs[0]["facility_id"]))
    assert cats.get("late") == 1 and cats.get("gap") == 1


def test_graceful_consumer_restart_mid_stream(dbs, ks):
    evs = stream_events("restart", 300)
    publish_events(ks, evs[:150])
    group = f"it-{uuid.uuid4().hex[:6]}"
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
    finally:
        c.close()
    publish_events(ks, evs[150:])
    c = consumer(ks, dbs["app"], group)
    try:
        drain(c)
    finally:
        c.close()
    assert_same_scores(stored_scores(dbs, evs), reference_scores(evs))
