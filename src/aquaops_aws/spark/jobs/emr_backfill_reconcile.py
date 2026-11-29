"""EMR Serverless PySpark job: historical backfill + reconciliation against the streaming path.

    python -m aquaops_aws.spark.jobs.emr_backfill_reconcile --lake-root /tmp/lake \
        --start 2022-01-01 --end 2024-01-31T23:00:00 --compare-start 2024-01-01 --compare-end 2024-01-31

Stages
1. **backfill**: P0 bulk exports in ``landing/historical/`` -> contract rows (Spark SQL), merged into
   ``silver/telemetry`` with the same dedupe rule as Glue (a Kinesis copy of an hour wins).
2. **score**: batch P0 detector per stream (``applyInPandas``), written to ``silver/anomaly_scores_backfill``.
3. **reconcile** (compare window): backfill vs streaming telemetry (exact), backfill vs streaming
   scores (P1 tolerance, after streaming warm-up), and gold recomputed here vs gold written by Glue.

Spark techniques, each visible in the report's ``plans``: partition pruning and Parquet predicate
pushdown on the silver reads, a broadcast hash join of the 12-row facility dimension, a single
hash repartition by stream before the grouped scoring, and AQE (coalescing post-shuffle partitions).
Re-running after a failure is safe: every write is a dynamic overwrite of the partitions the run
owns; ``--fail-after`` injects a failure to test exactly that.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from aquaops_aws import lake
from aquaops_aws.spark import backfill as bf, transforms as tr
from aquaops_aws.spark.jobs.glue_telemetry_etl import Timer, _write_report, write_silver
from aquaops_aws.spark.session import get_spark, resolve_args

ARGS = ["lake-root", "start", "end", "compare-start", "compare-end", "runtime", "table-format", "run-id", "shuffle-partitions",
        "fail-after", "glue-db-silver"]
ABS_TOL = REL_TOL = 1e-9
MEAS = ["p_it_kw", "makeup_kg_h", "blowdown_kg_h", "blowdown_cmd_kg_h", "conductivity_us_cm", "t_db_c", "t_wb_c", "rh_pct",
        "t_supply_c", "supply_shortfall_c", "q_cooling_kw", "cop"]
DERIVED = ["cooling_power_kw"]          # computed field: last-bit rounding may differ (see backfill.py)
GOLD_NUM = ["hours_observed", "makeup_m3", "blowdown_m3", "mean_conductivity_us_cm", "it_energy_mwh", "cooling_energy_mwh",
            "mean_t_wb_c", "max_t_db_c"]


def _plan(df: DataFrame) -> str:
    return df._jdf.queryExecution().executedPlan().toString()


def _markers(plan: str) -> dict[str, bool]:
    return {"partition_filters": "PartitionFilters: [" in plan and "PartitionFilters: []" not in plan,
            "pushed_filters": "PushedFilters: [" in plan and "PushedFilters: []" not in plan,
            "broadcast_hash_join": "BroadcastHashJoin" in plan, "adaptive": "AdaptiveSparkPlan" in plan}


def reconcile_telemetry(backfill: DataFrame, streaming: DataFrame) -> dict[str, Any]:
    b = backfill.select("event_id", *[F.col(c).alias(f"b_{c}") for c in MEAS + DERIVED])
    s = streaming.select("event_id", *[F.col(c).alias(f"s_{c}") for c in MEAS + DERIVED])
    j = b.join(s, "event_id", "full_outer")
    diff = None
    for c in MEAS:
        d = ~F.col(f"b_{c}").eqNullSafe(F.col(f"s_{c}"))
        diff = d if diff is None else (diff | d)
    for c in DERIVED:
        d = F.coalesce(F.abs(F.col(f"b_{c}") - F.col(f"s_{c}")) > F.lit(1e-12) * F.greatest(F.abs(F.col(f"s_{c}")), F.lit(1.0)),
                       ~F.col(f"b_{c}").eqNullSafe(F.col(f"s_{c}")))
        diff = diff | d
    r = j.agg(F.sum((F.col("b_p_it_kw").isNotNull() & F.col("s_p_it_kw").isNotNull()).cast("int")).alias("both"),
              F.sum((F.col("s_p_it_kw").isNull()).cast("int")).alias("backfill_only"),
              F.sum((F.col("b_p_it_kw").isNull()).cast("int")).alias("streaming_only"),
              F.sum((F.col("b_p_it_kw").isNotNull() & F.col("s_p_it_kw").isNotNull() & diff).cast("int")).alias("value_mismatch")
              ).first().asDict()
    r = {k: int(v or 0) for k, v in r.items()}
    r["passed"] = r["value_mismatch"] == 0 and r["backfill_only"] == 0 and r["streaming_only"] == 0
    return r


def full_history_hours() -> dict[tuple[str, str], int]:
    """Hours of streaming history after which every detector window holds only streamed samples.

    Before that point the streaming detector (cold start at the first streamed event) and the batch
    reference (which has the backfilled history) legitimately differ: the baseline median window
    (``baseline_lag + baseline_window``) still reaches back before the stream began.
    """
    from aquaops_stream.detection.model import load_all
    return {k: m.baseline_lag + m.baseline_window + m.persistence for k, m in load_all().items()}


def reconcile_scores(backfill: DataFrame, streaming: DataFrame) -> dict[str, Any]:
    spark = streaming.sparkSession
    hist = spark.createDataFrame([(s, m, h) for (s, m), h in full_history_hours().items()], "site string, cooling_mode string, h int")
    first = streaming.groupBy("facility_id", "cooling_mode", "site").agg(F.min(F.to_timestamp("event_time")).alias("t0"))
    first = first.join(F.broadcast(hist), ["site", "cooling_mode"]).withColumn(
        "from_t", F.col("t0") + F.make_interval(hours=F.col("h")))
    st = streaming.join(F.broadcast(first.select("facility_id", "cooling_mode", "from_t")), ["facility_id", "cooling_mode"])
    eligible = st.filter(F.to_timestamp("event_time") >= F.col("from_t"))
    s = eligible.select("event_id", "detector_version", F.col("anomaly_score").alias("s"), F.col("alarm").alias("sa"))
    b = backfill.select("event_id", "detector_version", F.col("anomaly_score").alias("b"), F.col("alarm").alias("ba"))
    j = s.join(b, ["event_id", "detector_version"], "left")
    d = F.abs(F.col("b") - F.col("s"))
    r = j.agg(F.count("*").alias("compared"), F.sum((F.col("b").isNull() & F.col("s").isNotNull()).cast("int")).alias("missing"),
              F.max(d).alias("max_abs_diff"),
              F.sum((d > F.lit(ABS_TOL) + F.lit(REL_TOL) * F.abs("b")).cast("int")).alias("outside_tolerance"),
              F.sum((F.col("ba") != F.col("sa")).cast("int")).alias("alarm_mismatches")).first().asDict()
    r = {k: (float(v) if k == "max_abs_diff" and v is not None else int(v or 0)) for k, v in r.items()}
    r["excluded_before_full_history"] = streaming.count() - r["compared"]
    r["passed"] = r["compared"] > 0 and r["outside_tolerance"] == 0 and r["alarm_mismatches"] == 0 and r["missing"] == 0
    r["note"] = ("compared only after baseline_lag + baseline_window + persistence hours of streaming history; "
                 "before that the cold-started streaming detector and the batch reference with history legitimately differ")
    return r


def reconcile_gold(recomputed: DataFrame, glue_gold: DataFrame) -> dict[str, Any]:
    keys = ["facility_id", "cooling_mode", "event_date"]
    a = recomputed.select(*keys, *[F.col(c).alias(f"e_{c}") for c in GOLD_NUM])
    g = glue_gold.select(*keys, *[F.col(c).alias(f"g_{c}") for c in GOLD_NUM])
    j = a.join(g, keys, "full_outer")
    bad = None
    for c in GOLD_NUM:
        x = F.abs(F.col(f"e_{c}") - F.col(f"g_{c}")) > (F.lit(1e-9) * F.greatest(F.abs(F.col(f"g_{c}")), F.lit(1.0)))
        x = F.coalesce(x, F.lit(True))
        bad = x if bad is None else (bad | x)
    r = j.agg(F.count("*").alias("rows"), F.sum(bad.cast("int")).alias("mismatched_rows")).first().asDict()
    r = {k: int(v or 0) for k, v in r.items()}
    r["passed"] = r["rows"] > 0 and r["mismatched_rows"] == 0
    return r


def run(args: dict[str, Any]) -> dict[str, Any]:
    root = args["lake-root"]
    runtime = args.get("runtime", "local")
    fmt = args.get("table-format", "parquet")
    sdb = args.get("glue-db-silver", "aquaops_dev_silver")
    run_id = args.get("run-id") or f"emr-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    start, end = args["start"], args["end"]
    cs, ce = args.get("compare-start"), args.get("compare-end")
    fail_after = args.get("fail-after")
    spark = get_spark("aquaops-emr-backfill-reconcile", runtime, int(args.get("shuffle-partitions") or 24))
    T = Timer()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rep: dict[str, Any] = {"job": "emr_backfill_reconcile", "run_id": run_id, "runtime": runtime, "range": [start, end],
                           "compare": [cs, ce], "synthetic": True, "started_at": now,
                           "spark_conf": {k: spark.conf.get(k) for k in ("spark.sql.adaptive.enabled",
                                                                          "spark.sql.shuffle.partitions",
                                                                          "spark.sql.autoBroadcastJoinThreshold")},
                           "plans": {}}
    with T("backfill_rows"):
        hist = bf.historical_rows(spark, root, start, end, now)
        rows = tr.to_silver_rows(hist, source="historical_backfill").cache()
        rep["backfill_rows"] = rows.count()
    with T("merge_silver_telemetry"):
        merged, ms = tr.merge_silver_telemetry(spark, rows, lake.join(root, lake.SILVER_TELEMETRY))
        write_silver(spark, merged, lake.join(root, lake.SILVER_TELEMETRY), fmt, f"lake.{sdb}.telemetry", tr.PART_SILVER, ["event_id"])
        rep["silver_merge"] = {k: v for k, v in ms.items() if k != "affected_event_dates"} | {"event_dates": len(ms["affected_event_dates"])}
    if fail_after == "merge":
        raise RuntimeError("injected failure after the silver merge (retry test)")
    with T("score"):
        scores = bf.batch_scores(rows).cache()
        rep["backfill_scores"] = scores.count()
        rep["plans"]["score"] = _markers(_plan(scores))
        tr.write_parquet(scores, lake.join(root, lake.SILVER_BACKFILL_SCORES), tr.PART_SILVER)
    if fail_after == "score":
        raise RuntimeError("injected failure after scoring (retry test)")
    rec: dict[str, Any] = {}
    if cs and ce:
        with T("reconcile"):
            dcol = F.col("event_date")
            win = (dcol >= F.to_date(F.lit(cs))) & (dcol <= F.to_date(F.lit(ce)))
            silver = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY)).filter(win)
            stream_tel = silver.filter(F.col("source") == "kinesis")
            bf_tel = rows.filter(win)
            rec["telemetry"] = reconcile_telemetry(bf_tel, stream_tel)
            rep["plans"]["silver_read"] = _markers(_plan(stream_tel.filter(F.col("site") == "dublin")))
            try:
                ss = spark.read.parquet(lake.join(root, lake.SILVER_SCORES)).filter(win)
                rec["scores"] = reconcile_scores(scores.filter(win), ss)
            except Exception as e:  # no streaming scores in the lake
                rec["scores"] = {"passed": False, "error": str(e)[:200]}
            dim = bf.facility_dimension(spark)
            enriched = silver.join(F.broadcast(dim.select("facility_id", "cooling_mode", "location_name", "local_tz")),
                                   ["facility_id", "cooling_mode"], "left")
            rep["plans"]["dimension_join"] = _markers(_plan(enriched))
            rec["dimension_join_unmatched"] = enriched.filter(F.col("location_name").isNull()).count()
            try:
                glue_gold = spark.read.parquet(lake.join(root, lake.GOLD_FACILITY_DAILY)).filter(win)
                emr_gold = tr.gold_facility_daily(silver, spark.read.parquet(lake.join(root, lake.SILVER_SCORES)).filter(win))
                rec["gold_glue_vs_emr"] = reconcile_gold(emr_gold, glue_gold)
            except Exception as e:
                rec["gold_glue_vs_emr"] = {"passed": False, "error": str(e)[:200]}
    rep["reconciliation"] = rec
    rep["stage_seconds"] = T.t
    rep["finished_at"] = datetime.now(timezone.utc).isoformat()
    rep["status"] = "succeeded" if all(v.get("passed", True) for v in rec.values() if isinstance(v, dict)) else "reconciliation_failed"
    _write_report(spark, root, "emr_backfill_reconcile", run_id, rep)
    return rep


def main(argv: list[str] | None = None) -> None:
    t0 = time.monotonic()
    rep = run(resolve_args(argv, ARGS))
    print(json.dumps({k: rep[k] for k in ("run_id", "status", "stage_seconds", "reconciliation", "plans")}, indent=2, default=str))
    print(f"total {time.monotonic() - t0:.1f}s")
    if rep["status"] != "succeeded":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
