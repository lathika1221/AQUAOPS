"""Data-quality rules for the lake tables, evaluated in Spark.

The same rules are declared in DQDL (``infra/glue/dq/*.dqdl``) for AWS Glue Data Quality;
this module is what runs locally and inside the jobs, so a run's report always contains them.
``hard`` rules fail the job; ``warn`` rules are reported only.
"""
from __future__ import annotations

from typing import Any

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from aquaops_stream.contracts.telemetry import FIELDS, MEASUREMENTS


def telemetry_rules(silver: DataFrame, rejected: int, raw_lines: int, min_completeness: float = 0.95) -> list[dict[str, Any]]:
    n = silver.count()
    req = [f.name for f in FIELDS if f.required]
    agg = silver.agg(
        *[F.sum(F.col(c).isNull().cast("int")).alias(f"null_{c}") for c in req],
        F.countDistinct("event_id").alias("distinct_ids"),
        F.sum((~F.col("synthetic")).cast("int")).alias("not_synthetic"),
        *[F.sum(((F.col(m.name) < m.lo) | (F.col(m.name) > m.hi)).cast("int")).alias(f"range_{m.name}") for m in MEASUREMENTS],
        F.sum(F.col("is_late").cast("int")).alias("late"),
    ).first().asDict()
    per_day = silver.groupBy("facility_id", "cooling_mode", "event_date").count()
    # first and last day of each stream can be partial (replay windows), so only interior days are judged
    bounds = per_day.groupBy("facility_id", "cooling_mode").agg(F.min("event_date").alias("d0"), F.max("event_date").alias("d1"))
    interior = per_day.join(bounds, ["facility_id", "cooling_mode"]).filter("event_date > d0 AND event_date < d1")
    comp = interior.agg(F.min(F.col("count") / 24.0).alias("min_c"), F.count("*").alias("days"),
                        F.sum((F.col("count") < 24 * min_completeness).cast("int")).alias("incomplete")).first()
    rules = [
        {"rule": "required_fields_complete", "level": "hard", "passed": all((agg[f"null_{c}"] or 0) == 0 for c in req),
         "detail": {c: agg[f"null_{c}"] for c in req if agg[f"null_{c}"]}},
        {"rule": "event_id_unique", "level": "hard", "passed": agg["distinct_ids"] == n, "detail": {"rows": n, "distinct": agg["distinct_ids"]}},
        {"rule": "synthetic_flag_true", "level": "hard", "passed": (agg["not_synthetic"] or 0) == 0, "detail": agg["not_synthetic"]},
        {"rule": "measurements_in_contract_range", "level": "hard",
         "passed": all((agg[f"range_{m.name}"] or 0) == 0 for m in MEASUREMENTS), "detail": None},
        {"rule": f"partition_completeness>={min_completeness}", "level": "warn",
         "passed": (comp["incomplete"] or 0) == 0,
         "detail": {"interior_days": comp["days"], "incomplete": comp["incomplete"], "min_ratio": comp["min_c"]}},
        {"rule": "rejected_ratio<=0.05", "level": "warn", "passed": raw_lines == 0 or rejected / raw_lines <= 0.05,
         "detail": {"rejected": rejected, "raw_lines": raw_lines}},
        {"rule": "late_events_reported", "level": "info", "passed": True, "detail": {"late": agg["late"] or 0}},
    ]
    return rules


def failed_hard(rules: list[dict[str, Any]]) -> list[str]:
    return [r["rule"] for r in rules if r["level"] == "hard" and not r["passed"]]


def zone_stats(spark: Any, path: str) -> dict[str, Any]:
    """Object count and bytes under a lake prefix (Hadoop FS API: works for file:// and s3://)."""
    jvm = spark._jvm
    p = jvm.org.apache.hadoop.fs.Path(path)
    fs = p.getFileSystem(spark._jsc.hadoopConfiguration())
    if not fs.exists(p):
        return {"objects": 0, "bytes": 0}
    it = fs.listFiles(p, True)
    n = b = 0
    while it.hasNext():
        st = it.next()
        name = st.getPath().getName()
        if name.startswith(("_", ".")):
            continue
        n += 1
        b += st.getLen()
    return {"objects": n, "bytes": b, "avg_object_bytes": round(b / n) if n else 0}
