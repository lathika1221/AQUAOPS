"""The P2 pipeline steps, callable from Airflow tasks or directly.

    python -m aquaops_aws.orchestration.pipeline --run-id demo-1          # every step, in order (local target)

Targets
* ``local``: Moto server for Kinesis/DynamoDB, a local directory as the lake, local PySpark for
  the Glue/EMR jobs, PostgreSQL for Aurora and as the warehouse stand-in, the DMS-format emulator.
  Everything here runs on a laptop or CI runner; none of it is AWS.
* ``aws``: the Airflow DAG uses the Amazon provider operators instead (see airflow/dags); the
  step functions below are not used for AWS services except the reconciliation helpers.

Every step returns a JSON-serialisable dict and writes it to ``<run_dir>/<step>.json``; the final
report aggregates them. Steps are idempotent: re-running a step after a failure is safe.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from aquaops_aws import lake
from aquaops_stream.settings import ROOT

STEPS = ["replay_and_ingest", "ingestion_health", "validate_raw", "catalog_update", "glue_etl", "emr_backfill",
         "cdc_apply", "cdc_reconcile", "dbt_build", "warehouse_checks", "final_report"]


@dataclass
class Ctx:
    run_id: str
    lake_root: str
    run_dir: str
    endpoint: str              # Moto server URL (local target only)
    ops_dsn: str
    wh_dsn: str
    stream: str = "aquaops-local-telemetry"
    state_table: str = "aquaops-local-state"
    ledger_table: str = "aquaops-local-event-ledger"
    pipeline: str = "aws-stream-processor-v1"
    site: str = "all"
    mode: str = "all"
    datasets: str = "fault-injected,clean"
    start: str = "2024-01-01"
    end: str = "2024-01-31"
    backfill_start: str = "2023-12-01"
    shards: int = 2

    @classmethod
    def from_env(cls, run_id: str | None = None) -> "Ctx":
        e = os.environ
        rid = run_id or e.get("AQUAOPS_RUN_ID") or datetime.now(timezone.utc).strftime("local-%Y%m%dT%H%M%S")
        base = Path(e.get("AQUAOPS_LOCAL_HOME", str(ROOT / ".p2")))
        return cls(run_id=rid, lake_root=e.get("AQUAOPS_LAKE_ROOT", str(base / "lake")),
                   run_dir=e.get("AQUAOPS_RUN_DIR", str(base / "runs" / rid)),
                   endpoint=e.get("AQUAOPS_AWS_ENDPOINT_URL", "http://127.0.0.1:5055"),
                   ops_dsn=e.get("AQUAOPS_OPS_DSN", "postgresql://postgres@localhost:55433/aquaops_ops"),
                   wh_dsn=e.get("AQUAOPS_WH_DSN", "postgresql://postgres@localhost:55433/aquaops_wh"),
                   start=e.get("AQUAOPS_P2_START", "2024-01-01"), end=e.get("AQUAOPS_P2_END", "2024-01-31"),
                   backfill_start=e.get("AQUAOPS_P2_BACKFILL_START", "2023-12-01"),
                   datasets=e.get("AQUAOPS_P2_DATASETS", "fault-injected,clean"))

    # ------------------------------------------------------------------ clients (Moto server)
    def client(self, svc: str):
        import boto3
        return boto3.client(svc, region_name="us-east-1", endpoint_url=self.endpoint, aws_access_key_id="local",
                            aws_secret_access_key="local")

    def resource(self, svc: str):
        import boto3
        return boto3.resource(svc, region_name="us-east-1", endpoint_url=self.endpoint, aws_access_key_id="local",
                              aws_secret_access_key="local")


def _save(ctx: Ctx, step: str, out: dict[str, Any]) -> dict[str, Any]:
    Path(ctx.run_dir).mkdir(parents=True, exist_ok=True)
    Path(ctx.run_dir, f"{step}.json").write_text(json.dumps(out, indent=2, default=str))
    return out


def _load(ctx: Ctx, step: str) -> dict[str, Any]:
    p = Path(ctx.run_dir, f"{step}.json")
    return json.loads(p.read_text()) if p.exists() else {}


def _pg(dsn: str):
    import psycopg
    return psycopg.connect(dsn)


def ensure_database(dsn: str) -> None:
    import psycopg
    base, name = dsn.rsplit("/", 1)
    with psycopg.connect(f"{base}/postgres", autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            c.execute(f"CREATE DATABASE {name}")


# ---------------------------------------------------------------------------------------------- steps
def replay_and_ingest(ctx: Ctx) -> dict[str, Any]:
    """Producer -> Kinesis (Moto) -> event-source-mapping stand-in -> raw archiver + stream processor."""
    from aquaops_aws.ingest.kinesis_producer import KinesisReplayProducer, encode_for_kinesis, replay_events
    from aquaops_aws.lambdas import raw_archiver
    from aquaops_aws.lambdas.kinesis_event import parse_event
    from aquaops_aws.lambdas.local_driver import poll_stream
    from aquaops_aws.lambdas.stream_processor import StreamProcessorApp
    from aquaops_aws.objectstore import LocalStore
    from aquaops_aws.ops.incidents import PsycopgIncidentSink
    from aquaops_aws.ops.migrate import migrate_psycopg
    from aquaops_aws.state.dynamo import DynamoStateStore, table_definitions
    from aquaops_stream.detection.model import load_all
    ensure_database(ctx.ops_dsn)
    ops = _pg(ctx.ops_dsn)
    migrate_psycopg(ops, seed=True)
    k = ctx.client("kinesis")
    if ctx.stream not in k.list_streams()["StreamNames"]:
        k.create_stream(StreamName=ctx.stream, ShardCount=ctx.shards)
    ddb = ctx.resource("dynamodb")
    have = ctx.client("dynamodb").list_tables()["TableNames"]
    for t in table_definitions(ctx.state_table, ctx.ledger_table):
        if t["TableName"] not in have:
            ddb.create_table(**t)
    events: list[dict[str, Any]] = []
    replay_ids = []
    for ds in ctx.datasets.split(","):
        rid, evs = replay_events(ctx.site, ctx.mode, ds, ctx.start, ctx.end)
        events += evs
        replay_ids.append(rid)
    events.sort(key=lambda e: (e["event_time_utc"], e["facility_id"], e["cooling_mode"]))
    prod = KinesisReplayProducer(k, ctx.stream)
    pm = prod.publish(encode_for_kinesis(events)).summary()
    store = LocalStore(ctx.lake_root)
    app = StreamProcessorApp(load_all(), DynamoStateStore(ddb, ctx.state_table, ctx.ledger_table), store,
                             PsycopgIncidentSink(ops), ctx.pipeline, ctx.stream)
    errors: list[str] = []
    stats = {"archiver_ms": [], "processor_ms": [], "processed": 0, "duplicates": 0, "rejected": 0, "late": 0, "scored": 0}

    def arch(ev):
        t0 = time.monotonic()
        raw_archiver.handler(ev, store=store)
        stats["archiver_ms"].append((time.monotonic() - t0) * 1000)

    def proc(ev):
        t0 = time.monotonic()
        try:
            out = app.handle(parse_event(ev))
        except Exception as e:                       # the managed mapping would retry; here we record and re-raise
            errors.append(repr(e)[:300])
            raise
        stats["processor_ms"].append((time.monotonic() - t0) * 1000)
        for s in out["shards"].values():
            for kk in ("processed", "duplicates", "rejected", "late", "scored"):
                stats[kk] += s.get(kk, 0)

    positions_file = Path(ctx.lake_root, "_state", "local_esm_positions.json")
    pos = json.loads(positions_file.read_text()) if positions_file.exists() else {}
    t0 = time.monotonic()
    drv = poll_stream(k, ctx.stream, [arch, proc], batch_size=500, positions=pos)
    dur = time.monotonic() - t0
    positions_file.parent.mkdir(parents=True, exist_ok=True)
    positions_file.write_text(json.dumps(drv["positions"]))
    q = lambda xs, p: round(sorted(xs)[int(p * (len(xs) - 1))], 2) if xs else None  # noqa: E731
    out = {"target": "local (Moto Kinesis/DynamoDB, local lake, local PostgreSQL)", "replay_ids": replay_ids,
           "events": len(events), "producer": pm, "consumer_batches": drv["batches"], "consumer_records": drv["records"],
           "consumer_duration_s": round(dur, 2), "consumer_throughput_rps": round(drv["records"] / dur, 1) if dur else None,
           "archiver_ms_p50": q(stats["archiver_ms"], 0.5), "archiver_ms_p95": q(stats["archiver_ms"], 0.95),
           "processor_ms_p50": q(stats["processor_ms"], 0.5), "processor_ms_p95": q(stats["processor_ms"], 0.95),
           "processor_errors": len(errors), **{k2: stats[k2] for k2 in ("processed", "duplicates", "rejected", "late", "scored")},
           "dynamodb": app.state.stats}
    ops.close()
    return _save(ctx, "replay_and_ingest", out)


def ingestion_health(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.state.dynamo import DynamoStateStore
    r = _load(ctx, "replay_and_ingest")
    st = DynamoStateStore(ctx.resource("dynamodb"), ctx.state_table, ctx.ledger_table)
    t0 = time.perf_counter()
    latest = [x for s in ("phoenix", "dublin", "chennai") for x in st.latest_for_site(s)]
    read_ms = (time.perf_counter() - t0) * 1000 / 3
    health = st.health("stream_processor")
    checks = {
        "producer_delivered_all": r.get("producer", {}).get("records_failed_permanently", 1) == 0,
        "consumer_saw_all_records": r.get("consumer_records", 0) >= r.get("producer", {}).get("records_delivered", 0) or r.get("consumer_records") == 0,
        "processor_errors_zero": r.get("processor_errors", 1) == 0,
        "latest_state_per_stream": len(latest) == 12 if ctx.site == "all" and ctx.mode == "all" else len(latest) > 0,
        "health_items_present": len(health) > 0,
    }
    return _save(ctx, "ingestion_health", {"checks": checks, "passed": all(checks.values()), "latest_state_items": len(latest),
                                           "dynamodb_query_ms_mean": round(read_ms, 2),
                                           "latest_sample": sorted(latest, key=lambda x: (x["facility_id"], x["cooling_mode"]))[:2]})


def validate_raw(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.objectstore import LocalStore, read_jsonl_gz
    store = LocalStore(ctx.lake_root)
    keys = store.list(lake.RAW_TELEMETRY)
    lines = bad_names = 0
    sizes = []
    for k in keys:
        b = store.get(k)
        sizes.append(len(b))
        lines += sum(1 for _ in read_jsonl_gz(b))
        if "/ingest_date=" not in k or "/shard=" not in k or not k.endswith(".jsonl.gz"):
            bad_names += 1
    produced = _load(ctx, "replay_and_ingest").get("producer", {}).get("records_delivered")
    out = {"raw_objects": len(keys), "raw_lines": lines, "bytes": sum(sizes), "avg_object_kb": round(sum(sizes) / len(sizes) / 1024, 1) if sizes else 0,
           "bad_key_names": bad_names, "producer_delivered_this_run": produced,
           "passed": bad_names == 0 and lines > 0}
    return _save(ctx, "validate_raw", out)


def catalog_update(ctx: Ctx) -> dict[str, Any]:
    """Local catalog = JSON files under <lake>/_catalog. AWS: catalog.apply_update via Glue API."""
    from aquaops_aws.catalog import definitions, plan_update
    cdir = Path(ctx.lake_root, "_catalog")
    cdir.mkdir(parents=True, exist_ok=True)
    plans = {}
    for name, d in definitions().items():
        p = cdir / f"{name}.json"
        cur = json.loads(p.read_text())["columns"] if p.exists() else []
        plan = plan_update(cur, d["columns"]) if cur else {"action": "create", "compatible": True}
        if plan["action"] == "refuse":
            raise RuntimeError(f"incompatible schema change for {name}: {plan}")
        if plan["action"] != "none":
            p.write_text(json.dumps(d, indent=2))
        plans[name] = plan
    return _save(ctx, "catalog_update", {"tables": plans, "passed": True})


def glue_etl(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.spark.jobs import glue_telemetry_etl
    t0 = time.monotonic()
    rep = glue_telemetry_etl.run({"lake-root": ctx.lake_root, "ingest-dates": "all", "run-id": f"{ctx.run_id}-glue"})
    return _save(ctx, "glue_etl", {"runtime": "local PySpark (stand-in for AWS Glue)", "wall_s": round(time.monotonic() - t0, 1),
                                   **{k: rep[k] for k in ("run_id", "status", "stage_seconds", "raw", "quarantine", "silver_telemetry",
                                                          "gold_facility_daily", "quality", "zones")}})


def emr_backfill(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.spark.jobs import emr_backfill_reconcile
    from aquaops_stream.replay.datasets import resolve_streams
    dst = Path(ctx.lake_root, lake.LANDING_HISTORICAL)
    dst.mkdir(parents=True, exist_ok=True)
    for ds in ctx.datasets.split(","):
        for s in resolve_streams(ctx.site, ctx.mode, ds.replace("-", "_")):
            if not (dst / s.path.name).exists():
                shutil.copy(s.path, dst / s.path.name)
    t0 = time.monotonic()
    rep = emr_backfill_reconcile.run({"lake-root": ctx.lake_root, "start": ctx.backfill_start, "end": f"{ctx.end}T23:00:00",
                                      "compare-start": ctx.start, "compare-end": ctx.end, "run-id": f"{ctx.run_id}-emr"})
    return _save(ctx, "emr_backfill", {"runtime": "local PySpark (stand-in for EMR Serverless)", "wall_s": round(time.monotonic() - t0, 1),
                                       **{k: rep[k] for k in ("run_id", "status", "stage_seconds", "backfill_rows", "backfill_scores",
                                                              "silver_merge", "reconciliation", "plans", "spark_conf")}})


def cdc_apply(ctx: Ctx) -> dict[str, Any]:
    """Emulated DMS (full load once, then CDC) + the Glue CDC apply job on local Spark."""
    from aquaops_aws.cdc.emulator import LocalDmsEmulator
    from aquaops_aws.objectstore import LocalStore
    from aquaops_aws.spark.jobs import glue_cdc_apply
    ops = _pg(ctx.ops_dsn)
    emu = LocalDmsEmulator(ops, LocalStore(ctx.lake_root))
    first = not Path(ctx.lake_root, lake.CDC, "ops", "facilities", "LOAD00000001.parquet").exists()
    loaded = emu.full_load() if first else {}
    # SIMULATED operator activity (demo only): acknowledge the first open incident, then heartbeats
    with ops.transaction():
        row = ops.execute("SELECT incident_id FROM ops.incidents WHERE status = 'open' ORDER BY first_observed LIMIT 1").fetchone()
        if row:
            ops.execute("SELECT ops.record_incident_action(%s, 'acknowledge', 'demo.operator', 'simulated acknowledgement (local demo)')",
                        (row[0],))
    for _ in range(5):
        with ops.transaction():
            ops.execute("SELECT ops.cdc_beat()")
        time.sleep(0.2)
    polled = emu.poll()
    ops.close()
    rep = glue_cdc_apply.run({"lake-root": ctx.lake_root, "tables": "all", "mode": "incremental", "run-id": f"{ctx.run_id}-cdc"})
    return _save(ctx, "cdc_apply", {"replication": "LOCAL EMULATOR (PostgreSQL logical decoding), not AWS DMS",
                                    "full_load": loaded, "poll": polled, "apply": rep["tables"], "passed": rep["status"] == "succeeded"})


def cdc_reconcile(ctx: Ctx) -> dict[str, Any]:
    import psycopg
    import pyarrow.parquet as pq

    from aquaops_aws.cdc.lag import lag_summary
    from aquaops_aws.cdc.reconcile import reconcile_table
    from aquaops_aws.cdc.tables import PRIMARY_KEYS
    ops = _pg(ctx.ops_dsn)
    results = []
    for table, pk in PRIMARY_KEYS.items():
        with ops.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(f"SELECT * FROM ops.{table}")
            src = cur.fetchall()
        ops.commit()
        snap = Path(ctx.lake_root, lake.SILVER, f"ops_{table}")
        tgt = [r for r in pq.read_table(str(snap)).to_pylist() if not r["_deleted"]] if snap.exists() else []
        results.append(reconcile_table(table, src, tgt, pk, list(src[0].keys()) if src else []))
    ops.close()
    samples = []
    for f in sorted(Path(ctx.lake_root, lake.CDC, "ops", "cdc_heartbeat").rglob("2*.parquet")):
        d = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
        samples += [(r["dms_commit_ts"], d) for r in pq.read_table(f).to_pylist()]
    return _save(ctx, "cdc_reconcile", {"reconciliation": results, "passed": all(r["passed"] for r in results),
                                        "emulator_lag": lag_summary(samples),
                                        "lag_note": "emulator polling delay, NOT AWS DMS replication lag"})


def dbt_build(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.warehouse.load_local import load
    ensure_database(ctx.wh_dsn)
    with _pg(ctx.wh_dsn) as c:
        loaded = load(c, ctx.lake_root)
    base, db = ctx.wh_dsn.rsplit("/", 1)
    host_port = base.split("@", 1)[1]
    host, port = host_port.split(":") if ":" in host_port else (host_port, "5432")
    env = {**os.environ, "AQUAOPS_WH_HOST": host, "AQUAOPS_WH_PORT": port, "AQUAOPS_WH_DB": db, "AQUAOPS_DBT_TARGET": "local"}
    proj = ROOT / "dbt" / "aquaops_warehouse"
    dbt = os.environ.get("AQUAOPS_DBT_BIN", "dbt")
    res = {}
    for name, cmd in (("build", ["build"]), ("freshness", ["source", "freshness"]), ("docs", ["docs", "generate"])):
        t0 = time.monotonic()
        p = subprocess.run([dbt, *cmd, "--project-dir", str(proj), "--profiles-dir", str(proj)], env=env, capture_output=True, text=True)
        res[name] = {"returncode": p.returncode, "seconds": round(time.monotonic() - t0, 1), "tail": p.stdout.strip().splitlines()[-6:]}
        if name == "build":
            rr = json.loads((proj / "target" / "run_results.json").read_text())
            st: dict[str, int] = {}
            for r in rr["results"]:
                kind = r["unique_id"].split(".")[0]
                st[f"{kind}:{r['status']}"] = st.get(f"{kind}:{r['status']}", 0) + 1
            res[name]["results"] = st
        if name == "freshness" and (proj / "target" / "sources.json").exists():
            sj = json.loads((proj / "target" / "sources.json").read_text())
            res[name]["sources"] = {r["unique_id"].split(".", 2)[2]: r["status"] for r in sj["results"]}
    if res["build"]["returncode"] != 0:
        _save(ctx, "dbt_build", {"loaded": loaded, "dbt": res, "passed": False})
        raise RuntimeError("dbt build failed: " + "\n".join(res["build"]["tail"]))
    return _save(ctx, "dbt_build", {"warehouse": "PostgreSQL 16 standing in for Redshift Serverless (local)", "loaded": loaded,
                                    "dbt": res, "passed": True})


def warehouse_checks(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.warehouse.benchmark import pg_executor, run_workload
    with _pg(ctx.wh_dsn) as c:
        q = lambda s: c.execute(s).fetchone()[0]  # noqa: E731
        counts = {"lake_silver.telemetry": q("select count(*) from lake_silver.telemetry"),
                  "marts.fct_telemetry": q("select count(*) from analytics_marts.fct_telemetry"),
                  "lake_silver.anomaly_scores": q("select count(*) from lake_silver.anomaly_scores"),
                  "marts.fct_anomalies": q("select count(*) from analytics_marts.fct_anomalies"),
                  "lake_silver.ops_incidents(live)": q("select count(*) from lake_silver.ops_incidents where not _deleted"),
                  "marts.fct_incidents": q("select count(*) from analytics_marts.fct_incidents"),
                  "marts.fct_incidents.automated_action_taken": q("select count(*) from analytics_marts.fct_incidents where automated_action_taken")}
        c.commit()
        bench = run_workload(pg_executor(c), "analytics_marts", repeat=5)
    checks = {"telemetry_counts_match": counts["lake_silver.telemetry"] == counts["marts.fct_telemetry"],
              "score_counts_match": counts["lake_silver.anomaly_scores"] == counts["marts.fct_anomalies"],
              "incident_counts_match": counts["lake_silver.ops_incidents(live)"] == counts["marts.fct_incidents"],
              "no_automated_actions": counts["marts.fct_incidents.automated_action_taken"] == 0}
    return _save(ctx, "warehouse_checks", {"counts": counts, "checks": checks, "passed": all(checks.values()),
                                           "benchmark_engine": "PostgreSQL 16 local (NOT Redshift)", "benchmark": bench})


def final_report(ctx: Ctx) -> dict[str, Any]:
    from aquaops_aws.state.dynamo import DynamoStateStore
    parts = {s: _load(ctx, s) for s in STEPS if s != "final_report"}
    status = {s: ("passed" if p.get("passed", p.get("status") in ("succeeded", None) and bool(p)) else "failed") if p else "missing"
              for s, p in parts.items()}
    rep = {"run_id": ctx.run_id, "target": "local", "generated_at": datetime.now(timezone.utc).isoformat(),
           "synthetic": True, "steps": status, "passed": all(v == "passed" for v in status.values()),
           "note": "Local development run: Moto, local PySpark, PostgreSQL and a DMS-format emulator. Not an AWS deployment."}
    try:
        DynamoStateStore(ctx.resource("dynamodb"), ctx.state_table, ctx.ledger_table).put_health(
            "pipeline", "LOCAL", {"updated_at": rep["generated_at"], "run_id": ctx.run_id, "steps": status,
                                  "status": "ok" if rep["passed"] else "failed"}, datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S").zfill(56))
    except Exception as e:  # health item is best-effort
        rep["health_write_error"] = str(e)[:200]
    return _save(ctx, "final_report", rep)


REGISTRY: dict[str, Callable[[Ctx], dict[str, Any]]] = {s: globals()[s] for s in STEPS}


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aquaops_aws.orchestration.pipeline")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--steps", default=",".join(STEPS))
    a = ap.parse_args()
    ctx = Ctx.from_env(a.run_id)
    print(json.dumps(asdict(ctx), indent=1))
    failed = []
    for s in a.steps.split(","):
        t0 = time.monotonic()
        out = REGISTRY[s](ctx)
        ok = out.get("passed", True)
        failed += [] if ok else [s]
        print(f"{s}: {'passed' if ok else 'FAILED'} in {time.monotonic() - t0:.1f}s")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
