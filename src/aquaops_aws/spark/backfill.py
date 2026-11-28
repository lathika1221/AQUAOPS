"""Historical backfill building blocks: P0 bulk exports -> contract rows -> batch detector scores.

``historical_rows`` maps the P0 processed CSV exports to the P1 contract in Spark SQL. The
mapping is the same as ``aquaops_stream.replay.datasets.row_events`` (tested field by field
against it), including the deterministic ``event_id``, so a backfilled hour and the same
hour delivered through Kinesis have the same identity and deduplicate.

``batch_scores`` runs P0's batch ``PhysicsResidual`` detector per stream inside
``applyInPandas``: one group = one facility cooling system, sorted by time. This is the
reference the P1 streaming detector was shown equivalent to (``reports/p1``), so the
backfill scores can be reconciled against the Lambda's streaming scores.
"""
from __future__ import annotations

from functools import reduce

import numpy as np
import pandas as pd
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

from aquaops_aws import lake
from aquaops_stream.replay.datasets import MEAS_MAP, OPER_MAP

FILE_RE = r"(clean|eval)_(phoenix|dublin|chennai)_(chiller_tower|warm_water)\.csv\.gz$"
POWER_PARTS = ("w_compressor_kw", "p_chw_pump_kw", "p_cw_pump_kw", "p_tower_fan_kw", "p_dry_fan_kw")

BACKFILL_SCORE = T.StructType([
    T.StructField("event_id", T.StringType()), T.StructField("event_time", T.TimestampType()),
    T.StructField("facility_id", T.StringType()), T.StructField("site", T.StringType()),
    T.StructField("cooling_mode", T.StringType()), T.StructField("detector_version", T.StringType()),
    T.StructField("anomaly_score", T.DoubleType()), T.StructField("alarm", T.BooleanType()),
    T.StructField("calibrated_threshold", T.DoubleType()), T.StructField("e_hat_kg_h", T.DoubleType()),
    T.StructField("d_hat_kg_h", T.DoubleType()), T.StructField("source", T.StringType()),
])


def facility_dimension(spark: SparkSession) -> DataFrame:
    """Small facility/location dimension (12 rows) from the P0 configuration: broadcast-join material."""
    from aquaops_stream import p0
    from aquaops_stream.contracts.telemetry import facility_id
    from aquaops_stream.settings import MODES, SITES
    cfg = p0.load_cfg()
    rows = []
    for s in SITES:
        meta = cfg["weather"]["sites"][s]
        for v in ("clean", "fault_injected"):
            for m in MODES:
                rows.append((facility_id(s, v), s, m, v, meta["name"], float(meta["latitude"]), float(meta["longitude"]),
                             meta["local_tz"], p0.supply_setpoint_c(cfg, m)))
    return spark.createDataFrame(rows, "facility_id string, site string, cooling_mode string, dataset_variant string, "
                                       "location_name string, latitude double, longitude double, local_tz string, "
                                       "supply_setpoint_c double")


def historical_rows(spark: SparkSession, lake_root: str, start: str, end: str, ingested_at: str) -> DataFrame:
    from aquaops_stream import p0
    cfg = p0.load_cfg()
    src, model = cfg["weather"]["source"], cfg["weather"]["model"]
    path = lake.join(lake_root, lake.LANDING_HISTORICAL)
    raw = spark.read.option("header", True).option("inferSchema", False).csv(f"{path}/*.csv.gz")
    cols = ["time_utc", *MEAS_MAP.values(), *OPER_MAP.values(), "thermal_feasible"]
    df = raw.select(*[F.col(c) for c in dict.fromkeys(cols)]).withColumn("_file", F.input_file_name())
    df = (df.withColumn("_var", F.regexp_extract("_file", FILE_RE, 1))
            .withColumn("site", F.regexp_extract("_file", FILE_RE, 2))
            .withColumn("cooling_mode", F.regexp_extract("_file", FILE_RE, 3))
            .withColumn("dataset_variant", F.when(F.col("_var") == "eval", "fault_injected").otherwise("clean"))
            .withColumn("event_time", F.to_timestamp("time_utc", "yyyy-MM-dd HH:mm:ss")))
    # sequence_no is the row index in the whole source file, as in the P1 replay
    df = df.withColumn("sequence_no", (F.row_number().over(Window.partitionBy("_file").orderBy("event_time")) - 1).cast("long"))
    df = df.filter((F.col("event_time") >= F.to_timestamp(F.lit(start))) &
                   (F.col("event_time") <= F.to_timestamp(F.lit(end))))
    out = df.withColumn("facility_id", F.concat(F.lit("sim-"), "site", F.lit("-"), "dataset_variant")) \
            .withColumn("event_time_utc", F.date_format("event_time", "yyyy-MM-dd'T'HH:mm:ss'Z'"))
    out = out.withColumn("event_id", F.substring(F.sha2(F.concat_ws("|", F.lit("1"), "facility_id", "cooling_mode",
                                                                     "event_time_utc"), 256), 1, 32))
    for k, v in {**MEAS_MAP, **OPER_MAP}.items():
        out = out.withColumn(k, F.col(v).cast("double"))
    setpoints = {m: p0.supply_setpoint_c(cfg, m) for m in ("chiller_tower", "warm_water")}
    out = (out.withColumn("supply_setpoint_c", F.when(F.col("cooling_mode") == "chiller_tower", F.lit(setpoints["chiller_tower"]))
                          .otherwise(F.lit(setpoints["warm_water"])))
              .withColumn("thermal_feasible", F.lower("thermal_feasible") == "true")
              # derived convenience field: P1 uses Python's sum(), which is compensated (Neumaier) from
              # Python 3.12 and plain left-to-right before, so the last bit can differ; reconciled with a
              # 1e-12 relative tolerance, while every metered field is reconciled exactly
              .withColumn("cooling_power_kw", reduce(lambda a, b: a + b, [F.coalesce(F.col(p), F.lit(0.0)) for p in POWER_PARTS])))
    return (out.withColumn("schema_version", F.lit("1.0")).withColumn("replay_id", F.lit("historical-backfill"))
               .withColumn("synthetic", F.lit(True)).withColumn("weather_source", F.lit(src))
               .withColumn("weather_model", F.lit(model)).withColumn("ingestion_time_utc", F.lit(ingested_at))
               .withColumn("ingestion_time", F.to_timestamp(F.lit(ingested_at))))


def _score_group(pdf: pd.DataFrame) -> pd.DataFrame:
    from aquaops_stream import p0
    from aquaops_stream.detection.equivalence import batch_scores
    from aquaops_stream.detection.model import load_model
    from aquaops_stream.processing.features import EVENT_TO_P0, features_from_columns
    pdf = pdf.sort_values("event_time").reset_index(drop=True)
    site, mode = pdf.site.iloc[0], pdf.cooling_mode.iloc[0]
    t = pd.to_datetime(pdf.event_time, utc=True)
    if len(t) > 1 and not (t.diff().dropna() == pd.Timedelta(hours=1)).all():
        raise ValueError(f"backfill series for {pdf.facility_id.iloc[0]}/{mode} is not contiguous hourly data")
    model = load_model(site, mode)
    feats = features_from_columns({k: pdf[k].to_numpy(float) for k in EVENT_TO_P0}, mode, p0.facility())
    score, alarm, _ = batch_scores(model, feats)
    return pd.DataFrame({"event_id": pdf.event_id, "event_time": pdf.event_time, "facility_id": pdf.facility_id,
                         "site": site, "cooling_mode": mode, "detector_version": model.detector_version,
                         "anomaly_score": np.where(np.isfinite(score), score, np.nan), "alarm": alarm.astype(bool),
                         "calibrated_threshold": model.threshold, "e_hat_kg_h": feats["e_hat_kg_h"],
                         "d_hat_kg_h": feats["d_hat_kg_h"], "source": "emr_backfill_batch"})


def batch_scores(rows: DataFrame) -> DataFrame:
    from aquaops_stream.processing.features import EVENT_TO_P0
    need = ["event_id", "event_time", "facility_id", "site", "cooling_mode", *EVENT_TO_P0]
    # one shuffle: hash-partition by stream so each task holds whole streams, then score each group
    return (rows.select(*need).repartition("facility_id", "cooling_mode")
                .groupBy("facility_id", "cooling_mode").applyInPandas(_score_group, BACKFILL_SCORE)
                .withColumn("anomaly_score", F.when(F.isnan("anomaly_score"), None).otherwise(F.col("anomaly_score")))
                .withColumn("event_date", F.to_date("event_time")))
