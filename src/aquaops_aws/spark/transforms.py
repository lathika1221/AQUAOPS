"""Lake transformations shared by the Glue ETL job, the EMR Serverless backfill and the tests.

Keeping one implementation means the Glue-versus-EMR comparison tests the *engines and
configuration*, not two versions of the logic. Validation reuses the P1 contract validator
itself (``decode_and_validate``) inside ``mapInPandas``, so the lake accepts and rejects
exactly what the P1 stream consumer does, with the same reason codes.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Iterator

import pandas as pd
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from aquaops_aws import lake
from aquaops_aws.spark import schemas
from aquaops_stream.contracts.telemetry import FIELDS, ValidationError, decode_and_validate, stream_key

CONTRACT_COLS = [f.name for f in FIELDS]
PART_BRONZE = ["ingest_date", "site", "cooling_mode"]
PART_SILVER = ["event_date", "site", "cooling_mode"]
SILVER_TEL_COLS = CONTRACT_COLS + ["event_time", "ingestion_time", "event_date", "arrival_time", "kinesis_shard_id",
                                   "kinesis_sequence_number", "raw_object", "source", "is_late"]
SCORE_COLS = [f.name for f in schemas.SCORE.fields]


# ---------------------------------------------------------------------------------------------- raw -> bronze
def read_raw(spark: SparkSession, lake_root: str, ingest_dates: list[str] | None) -> DataFrame:
    base = lake.join(lake_root, lake.RAW_TELEMETRY)
    paths = [f"{base}/ingest_date={d}" for d in ingest_dates] if ingest_dates else [base]
    df = (spark.read.schema(schemas.RAW_LINE).option("basePath", base).json(paths)
          .withColumn("raw_object", F.input_file_name()))
    if "ingest_date" not in df.columns:                      # partition column discovered from the path
        df = df.withColumn("ingest_date", F.regexp_extract("raw_object", r"ingest_date=([0-9-]+)", 1))
    return df.withColumn("ingest_date", F.col("ingest_date").cast("string"))


def _validate_batches(batches: Iterator[pd.DataFrame]) -> Iterator[pd.DataFrame]:
    cols = [f.name for f in schemas.VALIDATED.fields]
    for pdf in batches:
        out = []
        for r in pdf.itertuples(index=False):
            payload = base64.b64decode(r.data) if r.data_encoding == "base64" else (r.data or "").encode("utf-8")
            row = {c: None for c in cols}
            row.update({"kinesis_shard_id": r.shard_id, "kinesis_sequence_number": r.sequence_number,
                        "arrival_time": datetime.fromtimestamp(r.approximate_arrival_timestamp, tz=timezone.utc),
                        "raw_object": r.raw_object, "ingest_date": r.ingest_date})
            try:
                # "now" is the Kinesis arrival time, so validation is a pure function of the raw record
                ev = decode_and_validate(payload, now=row["arrival_time"])
                if r.partition_key != ev.key:
                    raise ValidationError("partition_key_mismatch", f"partition key {r.partition_key[:80]!r} != {ev.key}")
                row.update(ev.raw)
                row.update({"valid": True})
            except ValidationError as e:
                row.update({"valid": False, "reason": e.reason, "detail": e.detail[:500],
                            "raw_payload": payload.decode("utf-8", "replace")[:16384]})
            out.append(row)
        res = pd.DataFrame(out, columns=cols)
        res["arrival_time"] = pd.to_datetime(res["arrival_time"], utc=True)
        yield res


def validate(raw: DataFrame) -> DataFrame:
    return raw.select("shard_id", "sequence_number", "partition_key", "approximate_arrival_timestamp", "data_encoding", "data",
                      "raw_object", "ingest_date").mapInPandas(_validate_batches, schemas.VALIDATED)


def bronze_frames(validated: DataFrame) -> tuple[DataFrame, DataFrame]:
    good = (validated.filter("valid")
            .withColumn("event_time", F.to_timestamp("event_time_utc"))
            .withColumn("ingestion_time", F.to_timestamp("ingestion_time_utc"))
            .drop("valid", "reason", "detail", "raw_payload"))
    bad = validated.filter(~F.col("valid")).select("ingest_date", "reason", "detail", "raw_payload", "kinesis_shard_id",
                                                     "kinesis_sequence_number", "arrival_time", "raw_object")
    return good, bad


def write_parquet(df: DataFrame, path: str, partition_cols: list[str]) -> None:
    """Dynamic partition overwrite. Repartitioning by the partition columns sends each partition value to
    one task, so each run writes one file per partition instead of one per input split (no small files)."""
    df.repartition(*partition_cols).write.mode("overwrite").partitionBy(*partition_cols).parquet(path)


# ---------------------------------------------------------------------------------------------- bronze -> silver
def _seq_order() -> list:
    return [F.col("arrival_time").asc_nulls_last(), F.col("kinesis_shard_id").asc_nulls_last(),
            F.lpad("kinesis_sequence_number", 56, "0").asc_nulls_last()]


def dedupe_events(df: DataFrame) -> tuple[DataFrame, DataFrame]:
    """First-arrived copy of each event_id wins; returns (unique rows, dropped duplicate rows)."""
    w = Window.partitionBy("event_id").orderBy(*_seq_order())
    ranked = df.withColumn("_rn", F.row_number().over(w))
    return ranked.filter("_rn = 1").drop("_rn"), ranked.filter("_rn > 1").drop("_rn")


def mark_late(df: DataFrame) -> DataFrame:
    """Late = arrived after a LATER hour of the same stream had already arrived (null arrival = backfill, never late)."""
    w = (Window.partitionBy("facility_id", "cooling_mode").orderBy(*_seq_order())
         .rowsBetween(Window.unboundedPreceding, -1))
    prev_max = F.max(F.when(F.col("arrival_time").isNotNull(), F.col("event_time"))).over(w)
    computed = F.when(F.col("arrival_time").isNull(), F.lit(False)).otherwise(F.coalesce(prev_max > F.col("event_time"), F.lit(False)))
    return df.withColumn("is_late", F.coalesce(F.col("is_late"), computed) if "is_late" in df.columns else computed)


def to_silver_rows(bronze: DataFrame, source: str = "kinesis") -> DataFrame:
    df = bronze.withColumn("event_date", F.to_date("event_time")).withColumn("source", F.lit(source))
    if "is_late" not in df.columns:
        df = df.withColumn("is_late", F.lit(None).cast("boolean"))
    types = {"arrival_time": "timestamp", "is_late": "boolean"}
    for c in SILVER_TEL_COLS:
        if c not in df.columns:
            df = df.withColumn(c, F.lit(None).cast(types.get(c, "string")))
    return df.select(*SILVER_TEL_COLS)


def read_existing(spark: SparkSession, path: str, event_dates: list[str], schema_like: DataFrame | None = None) -> DataFrame | None:
    """Existing silver rows for the affected event dates only (partition pruning + pushdown)."""
    try:
        df = spark.read.parquet(path)
    except Exception:  # path does not exist yet
        return None
    return df.filter(F.col("event_date").isin([d for d in event_dates]))


def merge_silver_telemetry(spark: SparkSession, new_rows: DataFrame, silver_path: str) -> tuple[DataFrame, dict]:
    """Union new rows with the affected existing partitions, dedupe, flag late. Returns rows to (over)write."""
    new_rows = new_rows.cache()
    dates = sorted(str(r[0]) for r in new_rows.select("event_date").distinct().collect())
    existing = read_existing(spark, silver_path, dates)
    n_new = new_rows.count()
    union = new_rows if existing is None else existing.select(*SILVER_TEL_COLS).unionByName(new_rows)
    uniq, dups = dedupe_events(union)
    merged = mark_late(uniq)
    stats = {"affected_event_dates": dates, "new_rows": n_new, "duplicates_dropped": dups.count(),
             "existing_rows": 0 if existing is None else existing.count()}
    return merged, stats


def score_rows(scores_raw: DataFrame) -> DataFrame:
    df = scores_raw.select(*SCORE_COLS).withColumn("event_time_ts", F.to_timestamp("event_time"))
    w = Window.partitionBy("event_id", "detector_version").orderBy(F.col("score_time").asc())
    return (df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")
            .withColumn("event_date", F.to_date("event_time_ts")).drop("event_time_ts"))


def read_processed(spark: SparkSession, lake_root: str, kind: str, ingest_dates: list[str] | None, schema) -> DataFrame | None:
    base = lake.join(lake_root, lake.PROCESSED, kind)
    paths = [f"{base}/ingest_date={d}" for d in ingest_dates] if ingest_dates else [base]
    try:
        return spark.read.schema(schema).option("basePath", base).json(paths)
    except Exception:
        return None


# ---------------------------------------------------------------------------------------------- silver -> gold
def gold_facility_daily(tel: DataFrame, scores: DataFrame | None) -> DataFrame:
    t = tel.select("event_id", "facility_id", "site", "cooling_mode", "dataset_variant", "event_date", "makeup_kg_h",
                   "blowdown_kg_h", "conductivity_us_cm", "p_it_kw", "cooling_power_kw", "t_wb_c", "t_db_c", "is_late",
                   "weather_source")
    if scores is not None:
        s = scores.select("event_id", "event_date", "anomaly_score", "alarm")
        t = t.join(s, ["event_id", "event_date"], "left")     # equi-join on the partition column as well (co-partitioned)
    else:
        t = t.withColumn("anomaly_score", F.lit(None).cast("double")).withColumn("alarm", F.lit(None).cast("boolean"))
    g = t.groupBy("facility_id", "site", "cooling_mode", "dataset_variant", "event_date").agg(
        F.count("*").alias("hours_observed"),
        (F.sum("makeup_kg_h") / 1000.0).alias("makeup_m3"),
        (F.sum("blowdown_kg_h") / 1000.0).alias("blowdown_m3"),
        F.avg("conductivity_us_cm").alias("mean_conductivity_us_cm"),
        (F.sum("p_it_kw") / 1000.0).alias("it_energy_mwh"),
        (F.sum("cooling_power_kw") / 1000.0).alias("cooling_energy_mwh"),
        F.avg("t_wb_c").alias("mean_t_wb_c"), F.max("t_db_c").alias("max_t_db_c"),
        F.count("anomaly_score").alias("scored_hours"),
        F.sum(F.col("alarm").cast("int")).alias("alarm_hours"),
        F.max("anomaly_score").alias("max_anomaly_score"),
        F.sum(F.col("is_late").cast("int")).alias("late_events"),
        F.first("weather_source").alias("weather_source"))
    return (g.withColumn("completeness_ratio", F.col("hours_observed") / F.lit(24.0))
             .withColumn("consumption_m3_est", F.col("makeup_m3") - F.col("blowdown_m3"))
             .withColumn("water_intensity_l_per_kwh", F.when(F.col("it_energy_mwh") > 0,
                                                             F.col("makeup_m3") * 1000.0 / (F.col("it_energy_mwh") * 1000.0)))
             .withColumn("synthetic", F.lit(True)))


def stream_key_col() -> F.Column:
    return F.concat_ws("|", "facility_id", "cooling_mode")


assert stream_key("a", "b") == "a|b"         # the Spark expression above mirrors the P1 key
