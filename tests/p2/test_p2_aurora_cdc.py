"""Aurora operational schema + DMS-format CDC processing + reconciliation, on local PostgreSQL 16.

PostgreSQL stands in for Aurora PostgreSQL (same engine family, not Aurora itself) and the
CDC files come from ``LocalDmsEmulator`` (logical decoding), NOT AWS DMS. Needs a server with
``wal_level=logical``: set AQUAOPS_TEST_PG_DSN (default postgresql://postgres@localhost:55433/postgres).
"""
from __future__ import annotations

import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")
pytest.importorskip("pyarrow")

from aquaops_aws import lake  # noqa: E402
from aquaops_aws.cdc import apply as ref  # noqa: E402
from aquaops_aws.cdc.emulator import LocalDmsEmulator  # noqa: E402
from aquaops_aws.cdc.lag import lag_summary  # noqa: E402
from aquaops_aws.cdc.reconcile import reconcile_table  # noqa: E402
from aquaops_aws.cdc.tables import PRIMARY_KEYS  # noqa: E402
from aquaops_aws.objectstore import LocalStore  # noqa: E402
from aquaops_aws.ops.incidents import PsycopgIncidentSink  # noqa: E402
from aquaops_aws.ops.migrate import migrate_psycopg, split_statements  # noqa: E402
from aquaops_stream.incidents import rules  # noqa: E402

DSN = os.environ.get("AQUAOPS_TEST_PG_DSN", "postgresql://postgres@localhost:55433/postgres")


def _server_ok() -> bool:
    try:
        with psycopg.connect(DSN, connect_timeout=3) as c:
            return c.execute("SHOW wal_level").fetchone()[0] == "logical"
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _server_ok(), reason="needs PostgreSQL with wal_level=logical (AQUAOPS_TEST_PG_DSN)")


@pytest.fixture()
def ops_db():
    name = f"aquaops_ops_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
    dsn = DSN.rsplit("/", 1)[0] + f"/{name}"
    conn = psycopg.connect(dsn)
    yield conn
    conn.close()
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE database = %s", (name,))
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


def incident(i: int, status: str = "open", hours: int = 1, last: str = "2024-01-05T10:00:00Z") -> dict:
    return {"incident_id": f"INC-test-{i}", "facility_id": "sim-dublin-fault_injected", "site": "dublin", "cooling_mode": "warm_water",
            "category": "water_balance_anomaly", "title": rules.CATEGORIES["water_balance_anomaly"], "severity": "medium",
            "status": status, "first_observed": "2024-01-05T09:00:00Z", "last_observed": last, "cleared_at": None,
            "hours_active": hours, "peak_score": 7.5, "detector_version": "physics_residual-v1+abc",
            "evidence": {"z_water": 7.5}, "recommendations": rules.recommendations("water_balance_anomaly")}


def test_split_statements_keeps_function_bodies():
    sql = Path("db/aurora/migrations/A002__audit_and_human_actions.sql").read_text()
    stmts = split_statements(sql)
    assert any(s.startswith("CREATE FUNCTION ops.audit()") and s.rstrip().endswith("$$;") for s in stmts)
    assert all(s.count("$$") % 2 == 0 for s in stmts)


def test_schema_enforces_advisory_only_and_human_acknowledgement(ops_db):
    migrate_psycopg(ops_db, seed=True)
    with ops_db.cursor() as cur:
        cur.execute("SELECT count(*) FROM ops.facilities"); assert cur.fetchone()[0] == 6
        cur.execute("SELECT count(*), bool_and(control_mode = 'advisory_only') FROM ops.cooling_systems"); assert cur.fetchone() == (12, True)
    ops_db.commit()
    PsycopgIncidentSink(ops_db).upsert([incident(1)])
    with pytest.raises(psycopg.errors.CheckViolation):
        with ops_db.transaction():
            ops_db.execute("UPDATE ops.incidents SET automated_action_taken = true WHERE incident_id = 'INC-test-1'")
    with pytest.raises(psycopg.errors.RaiseException):
        with ops_db.transaction():
            ops_db.execute("UPDATE ops.incidents SET status = 'acknowledged' WHERE incident_id = 'INC-test-1'")
    with pytest.raises(psycopg.errors.CheckViolation):
        bad = incident(2)
        bad["recommendations"] = {"approval_required": False, "automated_action": "open valve"}
        PsycopgIncidentSink(ops_db).upsert([bad])
    ops_db.rollback()
    with ops_db.transaction():
        ops_db.execute("SELECT ops.record_incident_action('INC-test-1', 'acknowledge', 'operator.a', 'checked meters')")
    # the processor may update evidence later, but never overrides the human status
    PsycopgIncidentSink(ops_db).upsert([incident(1, "cleared_pending_review", hours=5, last="2024-01-05T14:00:00Z")])
    row = ops_db.execute("SELECT status, hours_active, acknowledged_by FROM ops.incidents WHERE incident_id = 'INC-test-1'").fetchone()
    assert row == ("acknowledged", 5, "operator.a")
    # an older view of the incident cannot regress it
    PsycopgIncidentSink(ops_db).upsert([incident(1, hours=2, last="2024-01-05T11:00:00Z")])
    assert ops_db.execute("SELECT hours_active FROM ops.incidents WHERE incident_id = 'INC-test-1'").fetchone()[0] == 5
    audit = ops_db.execute("SELECT entity, action, actor FROM ops.audit_log WHERE entity IN ('incidents','incident_actions') "
                           "ORDER BY audit_id").fetchall()
    assert ("incident_actions", "INSERT", "postgres") in audit and ("incidents", "UPDATE", "operator.a") in audit
    ops_db.commit()


def _snapshot_rows(path: Path) -> list[dict]:
    import pyarrow.parquet as pq
    return pq.read_table(str(path)).to_pylist()


def test_full_load_cdc_apply_and_reconciliation(ops_db, tmp_path):
    pytest.importorskip("pyspark")
    from aquaops_aws.spark.jobs import glue_cdc_apply
    migrate_psycopg(ops_db, seed=True)
    sink = PsycopgIncidentSink(ops_db)
    sink.upsert([incident(i) for i in range(1, 6)])
    root = tmp_path / "lake"
    store = LocalStore(root)
    emu = LocalDmsEmulator(ops_db, store)
    loaded = emu.full_load()
    assert loaded["incidents"] == 5 and loaded["facilities"] == 6
    # ongoing changes: processor updates, a person acknowledges and comments, a comment is deleted, heartbeats
    sink.upsert([incident(1, hours=3, last="2024-01-05T12:00:00Z"), incident(6)])
    with ops_db.transaction():
        ops_db.execute("SELECT ops.record_incident_action('INC-test-2', 'acknowledge', 'operator.b', 'valve inspected')")
        cid = ops_db.execute("SELECT ops.record_incident_action('INC-test-3', 'comment', 'operator.b', 'typo')").fetchone()[0]
        ops_db.execute("DELETE FROM ops.incident_actions WHERE action_id = %s", (cid,))
    for _ in range(3):
        with ops_db.transaction():
            ops_db.execute("SELECT ops.cdc_beat()")
    p1 = emu.poll()
    sink.upsert([incident(4, "cleared_pending_review", hours=8, last="2024-01-05T17:00:00Z")])
    with ops_db.transaction():
        ops_db.execute("SELECT ops.cdc_beat()")
    p2 = emu.poll()
    assert p1["changes"] > 0 and p2["changes"] > 0
    # redelivery: the first CDC file of incidents arrives again under another name (duplicate + late)
    first = root / p1["files"]["incidents"]["key"]
    dup = first.with_name("99991231-235959999999.parquet")
    shutil.copy(first, dup)
    args = {"lake-root": str(root), "tables": "all", "mode": "incremental", "run-id": "c1"}
    r1 = {t["table"]: t for t in glue_cdc_apply.run(args)["tables"]}
    assert r1["incidents"]["files_new"] == 4 and r1["incidents"]["duplicates_dropped"] > 0
    # incremental re-run with nothing new is a no-op; a new change is applied incrementally
    r2 = {t["table"]: t for t in glue_cdc_apply.run({**args, "run-id": "c2"})["tables"]}
    assert r2["incidents"]["files_new"] == 0
    sink.upsert([incident(5, hours=9, last="2024-01-05T19:00:00Z")])
    emu.poll()
    shutil.copy(first, first.with_name("99991231-235959999998.parquet"))     # a late, older file again
    r3 = {t["table"]: t for t in glue_cdc_apply.run({**args, "run-id": "c3"})["tables"]}
    assert r3["incidents"]["late_superseded"] + r3["incidents"]["duplicates_dropped"] > 0
    # reconciliation: every table, source (PostgreSQL) vs target (live rows of the lake snapshot)
    results = []
    for table, pk in PRIMARY_KEYS.items():
        with ops_db.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(f"SELECT * FROM ops.{table}")
            src = cur.fetchall()
        ops_db.commit()
        tgt = [r for r in _snapshot_rows(root / lake.SILVER / f"ops_{table}") if not r["_deleted"]]
        cols = [c for c in src[0].keys()] if src else []
        results.append(reconcile_table(table, src, tgt, pk, cols))
    assert all(r["passed"] for r in results), [r for r in results if not r["passed"]]
    assert {r["table"]: r["source_rows"] for r in results}["incident_actions"] == 1      # one ack; the comment was deleted
    tomb = [r for r in _snapshot_rows(root / lake.SILVER / "ops_incident_actions") if r["_deleted"]]
    assert len(tomb) == 1
    # the reference implementation gives the same live rows as the Spark job
    import pyarrow.parquet as pq
    files = sorted((root / lake.CDC / "ops" / "incidents").rglob("*.parquet"))
    snap: dict = {}
    ref.apply_changes(snap, [r for f in files for r in pq.read_table(f).to_pylist()], ["incident_id"])
    spark_rows = {r["incident_id"]: r for r in _snapshot_rows(root / lake.SILVER / "ops_incidents")}
    assert {k[0]: v["_seq"] for k, v in snap.items()} == {k: v["_seq"] for k, v in spark_rows.items()}
    # lag (EMULATOR polling delay, not DMS lag): heartbeat commit time vs file time
    samples = []
    for f in sorted((root / lake.CDC / "ops" / "cdc_heartbeat").rglob("2*.parquet")):
        delivered = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
        samples += [(r["dms_commit_ts"], delivered) for r in pq.read_table(f).to_pylist()]
    lag = lag_summary(samples)
    assert lag["samples"] == 4 and lag["min_s"] >= 0
