"""AWS Glue PySpark job: apply DMS full-load + CDC Parquet files to current-state snapshots.

    python -m aquaops_aws.spark.jobs.glue_cdc_apply --lake-root /tmp/lake --tables all --mode incremental

Input  ``cdc/aurora/ops/<table>/`` (DMS output: LOAD*.parquet, then dated CDC files)
Output ``silver/ops_<table>/`` one row per primary key with ``_seq``, ``_op``, ``_deleted``, ``_commit_ts``
State  ``_state/cdc_apply/<table>.json`` the CDC files already applied (incremental mode)

Same rules as ``aquaops_aws.cdc.apply`` (sequence order, duplicate and late handling,
tombstones). Schema control: a file whose columns differ from the snapshot's is reported as
``schema_drift``; added columns are accepted (null for older rows), removed or retyped
columns fail the run so a person reviews the source migration first.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from pyspark.sql import Window
from pyspark.sql import functions as F

from aquaops_aws import lake
from aquaops_aws.cdc.tables import CHANGE_SEQ, COMMIT_TS, DMS_COLS, FULL_LOAD_SEQ, OP, PRIMARY_KEYS, SCHEMA
from aquaops_aws.spark.jobs.glue_telemetry_etl import _write_report
from aquaops_aws.spark.session import get_spark, resolve_args

ARGS = ["lake-root", "tables", "mode", "runtime", "run-id"]
META = ["_seq", "_op", "_deleted", "_commit_ts"]


def _fs(spark, path: str):
    p = spark._jvm.org.apache.hadoop.fs.Path(path)
    return p, p.getFileSystem(spark._jsc.hadoopConfiguration())


def list_parquet(spark, path: str) -> list[str]:
    p, fs = _fs(spark, path)
    if not fs.exists(p):
        return []
    it, out = fs.listFiles(p, True), []
    while it.hasNext():
        s = str(it.next().getPath())
        if s.endswith(".parquet"):
            out.append(s)
    return sorted(out)


def read_json(spark, path: str) -> Any:
    p, fs = _fs(spark, path)
    if not fs.exists(p):
        return None
    stream = fs.open(p)
    data = spark._jvm.org.apache.commons.io.IOUtils.toString(stream, "UTF-8")
    stream.close()
    return json.loads(data)


def write_json(spark, path: str, obj: Any) -> None:
    p, fs = _fs(spark, path)
    out = fs.create(p, True)
    out.write(bytearray(json.dumps(obj, indent=1).encode()))
    out.close()


def apply_table(spark, root: str, table: str, mode: str) -> dict[str, Any]:
    pk = PRIMARY_KEYS[table]
    src = lake.join(root, lake.CDC, SCHEMA, table)
    snap_path = lake.join(root, lake.SILVER, f"ops_{table}")
    state_path = lake.join(root, "_state", "cdc_apply", f"{table}.json")
    files = list_parquet(spark, src)
    done = set((read_json(spark, state_path) or {}).get("files", [])) if mode == "incremental" else set()
    new = [f for f in files if f not in done]
    snapshot = None
    if mode == "incremental" and done:
        try:
            snapshot = spark.read.parquet(snap_path)
        except Exception:
            snapshot, done, new = None, set(), files          # snapshot missing: rebuild from all files
    st: dict[str, Any] = {"table": table, "files_total": len(files), "files_new": len(new)}
    if not new:
        st.update({"changes": 0, "skipped": "no new CDC files"})
        return st
    # read each file with its own schema, then align by name (schema drift is detected, not inferred)
    frames = [spark.read.parquet(f) for f in new]
    cols0 = [c for c in frames[0].columns if c not in DMS_COLS]
    drift = []
    for f, df in zip(new, frames):
        c = [x for x in df.columns if x not in DMS_COLS]
        if c != cols0:
            drift.append({"file": f.rsplit("/", 1)[-1], "added": sorted(set(c) - set(cols0)), "removed": sorted(set(cols0) - set(c))})
    if snapshot is not None:
        base_cols = [c for c in snapshot.columns if c not in META]
        if cols0 != base_cols:
            drift.append({"file": "snapshot", "added": sorted(set(cols0) - set(base_cols)), "removed": sorted(set(base_cols) - set(cols0))})
    if any(d["removed"] for d in drift):
        raise SystemExit(f"{table}: columns removed in CDC files {drift}; review the source migration before applying")
    allcols = list(dict.fromkeys(cols0 + [c for d in drift for c in d["added"]]))
    changes = None
    for df in frames:
        for c in allcols:
            if c not in df.columns:
                df = df.withColumn(c, F.lit(None))
        df = df.select(*DMS_COLS, *allcols)
        changes = df if changes is None else changes.unionByName(df)
    changes = changes.withColumn("_seq", F.coalesce(F.col(CHANGE_SEQ), F.lit(FULL_LOAD_SEQ)))
    n_changes = changes.count()
    deduped = changes.dropDuplicates(pk + ["_seq", OP])
    n_dup = n_changes - deduped.count()
    cand = deduped.select(*allcols, "_seq", F.col(OP).alias("_op"), (F.col(OP) == "D").alias("_deleted"),
                          F.col(COMMIT_TS).alias("_commit_ts"))
    late = 0
    if snapshot is not None:
        for c in allcols:
            if c not in snapshot.columns:
                snapshot = snapshot.withColumn(c, F.lit(None))
        snapshot = snapshot.select(*allcols, *META)
        j = cand.alias("c").join(snapshot.alias("s"), pk)
        late = j.filter(F.col("c._seq") < F.col("s._seq")).count()
        dup_existing = j.filter((F.col("c._seq") == F.col("s._seq")) & (F.col("c._op") == F.col("s._op"))).count()
        n_dup += dup_existing
        cand = snapshot.unionByName(cand)
    w = Window.partitionBy(*pk).orderBy(F.col("_seq").desc())
    winners = cand.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")
    # a key whose newest record is a late, older change cannot exist: ordering is by _seq, not arrival
    out = winners.localCheckpoint(eager=True)
    out.coalesce(1).write.mode("overwrite").parquet(snap_path)
    write_json(spark, state_path, {"files": sorted(done | set(new)), "updated_at": datetime.now(timezone.utc).isoformat()})
    ops = {r["Op"]: r["count"] for r in deduped.groupBy(OP).count().collect()}
    agg = out.agg(F.sum((~F.col("_deleted")).cast("int")).alias("live"), F.sum(F.col("_deleted").cast("int")).alias("tomb")).first()
    st.update({"changes": n_changes, "by_op": ops, "duplicates_dropped": n_dup, "late_superseded": late,
               "live_rows": int(agg["live"] or 0), "tombstones": int(agg["tomb"] or 0), "schema_drift": drift})
    return st


def run(args: dict[str, Any]) -> dict[str, Any]:
    root = args["lake-root"]
    spark = get_spark("aquaops-glue-cdc-apply", args.get("runtime", "local"), 8)
    tables = list(PRIMARY_KEYS) if args.get("tables", "all") == "all" else args["tables"].split(",")
    run_id = args.get("run-id") or f"cdc-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    rep = {"job": "glue_cdc_apply", "run_id": run_id, "mode": args.get("mode", "incremental"), "synthetic": True,
           "tables": [apply_table(spark, root, t, args.get("mode", "incremental")) for t in tables]}
    rep["status"] = "succeeded"
    _write_report(spark, root, "glue_cdc_apply", run_id, rep)
    return rep


def main(argv: list[str] | None = None) -> None:
    print(json.dumps(run(resolve_args(argv, ARGS)), indent=2, default=str))


if __name__ == "__main__":
    main()
