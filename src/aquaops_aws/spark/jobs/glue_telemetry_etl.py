"""AWS Glue PySpark job: raw -> bronze (+quarantine) -> silver -> gold for the given ingest dates.

    # local
    python -m aquaops_aws.spark.jobs.glue_telemetry_etl --lake-root /tmp/lake --ingest-dates all
    # Glue (job arguments set by Terraform / Airflow)
    --lake-root s3://aquaops-dev-lake-xxxx --ingest-dates 2026-11-28 --runtime glue --table-format iceberg

Incremental and reproducible: a run processes exactly the ingest dates it is given (Airflow
passes the logical date), and every write replaces only the partitions derived from them.
Re-running a date gives the same output; replayed duplicates are removed in silver.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from pyspark.sql import Window
from pyspark.sql import functions as F

from aquaops_aws import lake
from aquaops_aws.spark import quality, schemas, transforms as tr
from aquaops_aws.spark.session import get_spark, resolve_args

ARGS = ["lake-root", "ingest-dates", "runtime", "table-format", "run-id", "glue-db-silver", "JOB_NAME"]


class Timer:
    def __init__(self) -> None:
        self.t: dict[str, float] = {}

    def __call__(self, name: str):
        timer = self

        class _C:
            def __enter__(self):
                self.t0 = time.monotonic()

            def __exit__(self, *a):
                timer.t[name] = round(time.monotonic() - self.t0, 3)
        return _C()


def _ingest_dates(spark, lake_root: str, arg: str | None) -> list[str] | None:
    if not arg or arg == "all":
        return None
    return [d.strip() for d in arg.split(",") if d.strip()]


def write_silver(spark, df, path: str, fmt: str, table: str | None, part: list[str], key: list[str]) -> None:
    if fmt == "parquet":
        tr.write_parquet(df.localCheckpoint(eager=True), path, part)   # materialise: the output overwrites its own input
    elif fmt == "iceberg":                                           # pragma: no cover - needs the Iceberg runtime
        df.createOrReplaceTempView("_merge_src")
        on = " AND ".join(f"t.{k} = s.{k}" for k in key + ["event_date"])
        spark.sql(f"MERGE INTO {table} t USING _merge_src s ON {on} WHEN NOT MATCHED THEN INSERT *")
    else:
        raise ValueError(fmt)


def run(args: dict[str, Any]) -> dict[str, Any]:
    root = args["lake-root"]
    runtime = args.get("runtime", "local")
    fmt = args.get("table-format", "parquet")
    run_id = args.get("run-id") or f"glue-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    sdb = args.get("glue-db-silver", "aquaops_dev_silver")
    spark = get_spark("aquaops-glue-telemetry-etl", runtime)
    T = Timer()
    report: dict[str, Any] = {"job": "glue_telemetry_etl", "run_id": run_id, "runtime": runtime, "table_format": fmt,
                              "started_at": datetime.now(timezone.utc).isoformat(), "synthetic": True}
    dates = _ingest_dates(spark, root, args.get("ingest-dates"))
    report["ingest_dates"] = dates or "all"
    with T("raw_to_bronze"):
        raw = tr.read_raw(spark, root, dates)
        validated = tr.validate(raw).cache()
        good, bad = tr.bronze_frames(validated)
        raw_lines = validated.count()
        n_bad = bad.count()
        tr.write_parquet(good, lake.join(root, lake.BRONZE_TELEMETRY), tr.PART_BRONZE)
        if n_bad:
            tr.write_parquet(bad, lake.join(root, lake.QUARANTINE_TELEMETRY), ["ingest_date", "reason"])
        report["raw"] = {"lines": raw_lines, "objects": raw.select("raw_object").distinct().count()}
        report["quarantine"] = {"rows": n_bad, "by_reason": {r["reason"]: r["count"] for r in bad.groupBy("reason").count().collect()}}
    with T("bronze_to_silver_telemetry"):
        bronze_path = lake.join(root, lake.BRONZE_TELEMETRY)
        bronze = spark.read.parquet(bronze_path)
        if dates:
            bronze = bronze.filter(F.col("ingest_date").isin(dates))
        merged, mstats = tr.merge_silver_telemetry(spark, tr.to_silver_rows(bronze), lake.join(root, lake.SILVER_TELEMETRY))
        write_silver(spark, merged, lake.join(root, lake.SILVER_TELEMETRY), fmt, f"lake.{sdb}.telemetry", tr.PART_SILVER, ["event_id"])
        report["silver_telemetry"] = mstats
    with T("processed_to_silver_scores"):
        sc = tr.read_processed(spark, root, "scores", dates, schemas.SCORE)
        n_scores = 0
        if sc is not None:
            scores = tr.score_rows(sc)
            existing = tr.read_existing(spark, lake.join(root, lake.SILVER_SCORES), mstats["affected_event_dates"])
            if existing is not None:
                scores = existing.select(*scores.columns).unionByName(scores)
                w = F.row_number().over(Window.partitionBy("event_id", "detector_version").orderBy("score_time"))
                scores = scores.withColumn("_rn", w).filter("_rn = 1").drop("_rn")
            n_scores = scores.count()
            write_silver(spark, scores, lake.join(root, lake.SILVER_SCORES), fmt, f"lake.{sdb}.anomaly_scores", tr.PART_SILVER,
                         ["event_id", "detector_version"])
        report["silver_scores"] = {"rows_in_affected_dates": n_scores}
    with T("silver_to_gold"):
        aff = mstats["affected_event_dates"]
        tel = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY)).filter(F.col("event_date").isin(aff))
        try:
            scs = spark.read.parquet(lake.join(root, lake.SILVER_SCORES)).filter(F.col("event_date").isin(aff))
        except Exception:
            scs = None
        gold = tr.gold_facility_daily(tel, scs)
        tr.write_parquet(gold, lake.join(root, lake.GOLD_FACILITY_DAILY), ["event_date"])
        report["gold_facility_daily"] = {"rows": gold.count()}
    with T("quality"):
        silver_aff = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY)).filter(F.col("event_date").isin(mstats["affected_event_dates"]))
        rules = quality.telemetry_rules(silver_aff, n_bad, raw_lines)
        report["quality"] = rules
        report["partitions"] = {"silver_event_dates": len(mstats["affected_event_dates"]),
                                "silver_rows_affected": silver_aff.count()}
    report["zones"] = {z: quality.zone_stats(spark, lake.join(root, z)) for z in
                       (lake.RAW_TELEMETRY, lake.BRONZE_TELEMETRY, lake.QUARANTINE_TELEMETRY, lake.SILVER_TELEMETRY,
                        lake.SILVER_SCORES, lake.GOLD_FACILITY_DAILY)}
    report["stage_seconds"] = T.t
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    failed = quality.failed_hard(rules)
    report["status"] = "failed_quality" if failed else "succeeded"
    _write_report(spark, root, "glue_telemetry_etl", run_id, report)
    if failed:
        raise SystemExit(f"hard data-quality rules failed: {failed}")
    return report


def _write_report(spark, root: str, job: str, run_id: str, report: dict[str, Any]) -> None:
    path = lake.join(root, lake.REPORTS, job, f"run_id={run_id}", "report.json")
    jvm = spark._jvm
    p = jvm.org.apache.hadoop.fs.Path(path)
    fs = p.getFileSystem(spark._jsc.hadoopConfiguration())
    out = fs.create(p, True)
    out.write(bytearray(json.dumps(report, indent=2, default=str).encode()))
    out.close()


def main(argv: list[str] | None = None) -> None:
    rep = run(resolve_args(argv, ARGS))
    print(json.dumps({k: rep[k] for k in ("run_id", "status", "stage_seconds", "raw", "quarantine")}, indent=2, default=str))


if __name__ == "__main__":
    main()
