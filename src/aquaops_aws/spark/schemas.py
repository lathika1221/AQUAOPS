"""Spark schemas derived from the P1 contract (single source of truth: contracts/telemetry.py)."""
from __future__ import annotations

from pyspark.sql import types as T

from aquaops_stream.contracts.telemetry import FIELDS

_KIND = {"str": T.StringType(), "float": T.DoubleType(), "bool": T.BooleanType(), "int": T.LongType(),
         "time": T.StringType()}

RAW_LINE = T.StructType([
    T.StructField("shard_id", T.StringType()), T.StructField("sequence_number", T.StringType()),
    T.StructField("partition_key", T.StringType()), T.StructField("approximate_arrival_timestamp", T.DoubleType()),
    T.StructField("event_source_arn", T.StringType()), T.StructField("data_encoding", T.StringType()),
    T.StructField("data", T.StringType()),
])

# nullable everywhere: rejected rows carry nulls; "required" is enforced by the validator and the DQ rules
CONTRACT = T.StructType([T.StructField(f.name, _KIND[f.kind], True) for f in FIELDS])

KINESIS_META = [T.StructField("kinesis_shard_id", T.StringType()), T.StructField("kinesis_sequence_number", T.StringType()),
                T.StructField("arrival_time", T.TimestampType()), T.StructField("raw_object", T.StringType()), T.StructField("ingest_date", T.StringType())]

VALIDATED = T.StructType([
    T.StructField("valid", T.BooleanType(), False), T.StructField("reason", T.StringType()),
    T.StructField("detail", T.StringType()), T.StructField("raw_payload", T.StringType()),
    *CONTRACT.fields, *KINESIS_META,
])

SCORE = T.StructType([
    T.StructField("event_id", T.StringType(), False), T.StructField("event_time", T.StringType()),
    T.StructField("detector_version", T.StringType()), T.StructField("facility_id", T.StringType()),
    T.StructField("site", T.StringType()), T.StructField("cooling_mode", T.StringType()),
    T.StructField("anomaly_score", T.DoubleType()), T.StructField("calibrated_threshold", T.DoubleType()),
    T.StructField("anomaly_status", T.StringType()), T.StructField("alarm", T.BooleanType()),
    T.StructField("warmup_complete", T.BooleanType()), T.StructField("dominant_residual", T.StringType()),
    T.StructField("e_hat_kg_h", T.DoubleType()), T.StructField("d_hat_kg_h", T.DoubleType()),
    T.StructField("data_quality_status", T.StringType()), T.StructField("score_time", T.StringType()),
    T.StructField("synthetic", T.BooleanType()),
])
