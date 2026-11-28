"""Repository idempotency, least-privilege roles and dashboard data access against TimescaleDB."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from aquaops_stream.app import queries as Q
from aquaops_stream.detection.model import load_model
from aquaops_stream.processing.processor import Message, Processor
from aquaops_stream.storage.db import connect
from aquaops_stream.storage.repository import Repository, StaleStateError
from p1_helpers import key_of, make_event, payload

T0 = datetime(2018, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def loaded(dbs):
    """Process 400 simulated events with one thermal violation and one injected step directly through the repository."""
    repo = Repository(connect(dbs["app"]))
    p = Processor({("phoenix", "warm_water"): load_model("phoenix", "warm_water")}, repo, "it-storage", "it")
    evs = []
    for i in range(400):
        over = {"supply_setpoint_c": 32.0, "t_supply_c": 32.0}
        if 300 <= i < 306:
            over.update(thermal_feasible=False, supply_shortfall_c=1.2, t_supply_c=33.2)
        if 340 <= i < 380:
            over.update(makeup_kg_h=30000.0)
        evs.append(make_event(i, site="phoenix", mode="warm_water", variant="clean", t0=T0, **over))
    for k in range(0, 400, 100):
        res = p.process([Message("raw", 0, i, key_of(e), payload(e)) for i, e in enumerate(evs[k:k + 100], start=k)])
        repo.write_batch(res.telemetry, res.scores, res.incidents.values(), res.dq, res.checkpoints)
        p.commit_state(res)
    yield {"repo": repo, "processor": p, "events": evs}
    repo.conn.close()


def count(dbs, table):
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
        return c.execute(f"SELECT count(*) FROM {table} WHERE facility_id = 'sim-phoenix-clean'").fetchone()[0]


def test_write_batch_is_idempotent(dbs, loaded):
    p, repo, evs = loaded["processor"], loaded["repo"], loaded["events"]
    before = (count(dbs, "telemetry_events"), count(dbs, "anomaly_scores"), count(dbs, "anomaly_incidents"))
    res = p.process([Message("raw", 0, i, key_of(e), payload(e)) for i, e in enumerate(evs[:50])])
    assert res.counters.duplicates == 50
    repo.write_batch(res.telemetry, res.scores, res.incidents.values(), res.dq, res.checkpoints)
    assert (count(dbs, "telemetry_events"), count(dbs, "anomaly_scores"), count(dbs, "anomaly_incidents")) == before == (400, 400, before[2])


def test_stale_checkpoint_is_detected(dbs, loaded):
    p, repo = loaded["processor"], loaded["repo"]
    e = make_event(400, site="phoenix", mode="warm_water", variant="clean", t0=T0)
    res = p.process([Message("raw", 0, 400, key_of(e), payload(e))])
    res.checkpoints[0]["expected_revision"] -= 1                 # pretend another consumer wrote the checkpoint
    with pytest.raises(StaleStateError):
        repo.write_batch(res.telemetry, res.scores, res.incidents.values(), res.dq, res.checkpoints)
    assert count(dbs, "telemetry_events") == 400                  # the whole transaction rolled back


def test_least_privilege_roles(dbs, loaded):
    with psycopg.connect(**dbs["reader"].connect_kwargs()) as c:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO replay_runs (replay_id, started_at, status, parameters, streams) VALUES ('x', now(), 'r', '{}', '[]')")
    with psycopg.connect(**dbs["app"].connect_kwargs()) as c:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM telemetry_events")
    with psycopg.connect(**dbs["app"].connect_kwargs()) as c:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DROP TABLE anomaly_scores")


def test_dashboard_queries(dbs, loaded):
    c = connect(dbs["reader"])
    ov = Q.overview(c, 30)
    row = ov[ov.facility_id == "sim-phoenix-clean"].iloc[0]
    assert row.hours == 400
    assert row.thermal_violation_hours == 6
    ts = Q.site_timeseries(c, "sim-phoenix-clean", "warm_water", T0, T0 + timedelta(hours=399))
    assert len(ts) == 400 and ts.anomaly_score.notna().sum() > 0 and ts.evaporation_model_kg_h.notna().all()
    inc = Q.incidents(c, facility_id="sim-phoenix-clean")
    cats = set(inc.category)
    assert "thermal_supply_violation" in cats
    assert any(x in cats for x in ("potential_cooling_water_leak", "makeup_meter_drift", "water_balance_anomaly"))
    assert inc.synthetic.all()
    d = Q.incident(c, inc.incident_id.iloc[0])
    assert d["recommendations"]["approval_required"] is True and d["automated_action_taken"] is False
    assert Q.acknowledge_incident(c, d["incident_id"], "operator-a", "checked on site")
    assert Q.incident(c, d["incident_id"])["status"] == "acknowledged"
    with pytest.raises(ValueError):
        Q.acknowledge_incident(c, d["incident_id"], "  ", "")
    ps = Q.pipeline_summary(c)
    assert ps["telemetry_rows"] >= 400 and ps["scores"] >= 400
    assert len(Q.scores(c, "sim-phoenix-clean", "warm_water", T0, T0 + timedelta(days=30))) == 400
    assert Q.bucket_for(T0, T0 + timedelta(days=200)) == "1 day"
    c.close()


def test_acknowledged_status_survives_reprocessing(dbs, loaded):
    """A redelivered batch updates evidence but never overwrites a human review."""
    c = connect(dbs["reader"])
    inc = Q.incidents(c, ["acknowledged"], facility_id="sim-phoenix-clean")
    c.close()
    assert len(inc)
    p, repo, evs = loaded["processor"], loaded["repo"], loaded["events"]
    rows = list(p.cache["sim-phoenix-clean|warm_water"].incidents.open.values())
    for r in rows:
        r = {k: v for k, v in r.items() if k not in ("slot", "quiet_h")}
        r["incident_id"] = inc.incident_id.iloc[0]
        repo.write_batch([], [], [r], [], [])
    c = connect(dbs["reader"])
    assert Q.incident(c, inc.incident_id.iloc[0])["status"] == "acknowledged"
    c.close()


def test_concurrent_late_only_batches_cannot_overwrite_each_other(dbs, loaded):
    """Regression: late-only batches do not advance events_applied but do change incident state and the Kafka
    position, so two consumers holding the same checkpoint must not both succeed (revision check)."""
    models = {("phoenix", "warm_water"): load_model("phoenix", "warm_water")}
    repo_a, repo_b = Repository(connect(dbs["app"])), Repository(connect(dbs["app"]))
    pa, pb = Processor(models, repo_a, "it-storage", "it-a"), Processor(models, repo_b, "it-storage", "it-b")
    early = T0 - timedelta(hours=100)                                # hours before anything stored: late arrivals
    late_a = make_event(90, site="phoenix", mode="warm_water", variant="clean", t0=early)
    late_b = make_event(80, site="phoenix", mode="warm_water", variant="clean", t0=early)
    msg_a, msg_b = Message("raw", 0, 5000, key_of(late_a), payload(late_a)), Message("raw", 0, 5001, key_of(late_b), payload(late_b))

    def checkpoint():
        with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
            return c.execute("SELECT revision, events_applied, incident_state FROM pipeline_checkpoints "
                             "WHERE pipeline='it-storage'").fetchone()

    rev0, applied0, _ = checkpoint()
    try:
        ra, rb = pa.process([msg_a]), pb.process([msg_b])           # both start from the same stored checkpoint
        assert ra.counters.late == 1 and rb.counters.late == 1
        assert ra.checkpoints[0]["events_applied"] == rb.checkpoints[0]["events_applied"] == applied0
        repo_a.write_batch(ra.telemetry, ra.scores, ra.incidents.values(), ra.dq, ra.checkpoints)
        pa.commit_state(ra)
        with pytest.raises(StaleStateError):                         # stale writer rejected, whole batch rolled back
            repo_b.write_batch(rb.telemetry, rb.scores, rb.incidents.values(), rb.dq, rb.checkpoints)
        pb.drop_state()                                              # what the consumer does on StaleStateError
        rb2 = pb.process([msg_b])
        repo_b.write_batch(rb2.telemetry, rb2.scores, rb2.incidents.values(), rb2.dq, rb2.checkpoints)
        pb.commit_state(rb2)
    finally:
        repo_a.conn.close()
        repo_b.conn.close()

    rev, applied, state = checkpoint()
    assert rev == rev0 + 2 and applied == applied0                   # two writes, no detector updates for late events
    dq_inc = state["open"]["data_quality"]
    assert dq_inc["evidence"]["signals"]["late:out_of_order_or_late"] == 2   # neither late event's update was lost
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
        n = c.execute("SELECT count(*) FROM data_quality_events WHERE category='late' AND event_id = ANY(%s)",
                      ([late_a["event_id"], late_b["event_id"]],)).fetchone()[0]
    assert n == 2


def test_recommendations_must_stay_advisory(dbs, loaded):
    """The database refuses a recommendation that does not require approval or names an automated action."""
    with psycopg.connect(**dbs["owner"].connect_kwargs()) as c:  # type: ignore[arg-type]
        iid = c.execute("SELECT incident_id FROM anomaly_incidents LIMIT 1").fetchone()[0]
        for bad in ('{"steps": [], "approval_required": false, "automated_action": "none"}',
                    '{"steps": [], "approval_required": true, "automated_action": "close blowdown valve"}',
                    '{"steps": []}', '[]'):
            with pytest.raises(psycopg.errors.CheckViolation):
                with c.transaction():
                    c.execute("UPDATE anomaly_incidents SET recommendations = %s::jsonb WHERE incident_id = %s", (bad, iid))
