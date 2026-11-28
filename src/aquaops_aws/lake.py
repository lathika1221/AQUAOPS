"""S3 data-lake layout: zones, partitioning and deterministic, replay-safe object keys.

Zones and their single owners (no two writers share a prefix):

=========================  =================================  ===========================================
prefix                     written by                         layout / format
=========================  =================================  ===========================================
raw/telemetry/             Lambda ``raw_archiver``            ingest_date=/shard=/<firstseq>_<lastseq>.jsonl.gz
processed/stream/<kind>/   Lambda ``stream_processor``        ingest_date=/shard=/<firstseq>_<lastseq>.jsonl.gz
                           (kind = scores | dq | dlq)
landing/historical/        operator upload (backfill input)   P0 processed CSV.gz exports, unchanged
cdc/aurora/<schema>/<tbl>/ AWS DMS                            full load LOAD*.parquet, then CDC files
bronze/telemetry/          Glue ETL                           Parquet, ingest_date=/site=/cooling_mode=
quarantine/telemetry/      Glue ETL                           Parquet, ingest_date=/reason=
silver/<table>/            Glue ETL, Glue CDC, EMR backfill   Iceberg (AWS) or Parquet (local), event_date=/site=/cooling_mode=
gold/<table>/              Glue ETL                           Parquet, event_date= ...
reports/<job>/             every job                          run_id=<id>/report.json
=========================  =================================  ===========================================

Raw objects are named by the Kinesis sequence-number range they contain, so a retried
Lambda batch overwrites the same object instead of adding a duplicate file. Bronze is
partitioned by *ingest* date, so reprocessing one ingest day replaces exactly the
partitions it produced (dynamic partition overwrite). Silver is partitioned by *event*
date and deduplicated on the deterministic ``event_id``.
"""
from __future__ import annotations

from datetime import datetime, timezone

RAW_TELEMETRY = "raw/telemetry"
PROCESSED = "processed/stream"
LANDING_HISTORICAL = "landing/historical"
CDC = "cdc/aurora"
BRONZE_TELEMETRY = "bronze/telemetry"
QUARANTINE_TELEMETRY = "quarantine/telemetry"
SILVER = "silver"
GOLD = "gold"
REPORTS = "reports"

SILVER_TELEMETRY = f"{SILVER}/telemetry"
SILVER_SCORES = f"{SILVER}/anomaly_scores"
SILVER_BACKFILL_SCORES = f"{SILVER}/anomaly_scores_backfill"
GOLD_FACILITY_DAILY = f"{GOLD}/facility_daily"
GOLD_ANOMALY_HOURLY = f"{GOLD}/anomaly_hourly"

PROCESSED_KINDS = ("scores", "dq", "dlq")

# lifecycle (days); enforced by S3 lifecycle rules in infra/terraform/modules/lake
RETENTION_DAYS = {RAW_TELEMETRY: 90, PROCESSED: 90, QUARANTINE_TELEMETRY: 180, CDC: 90, BRONZE_TELEMETRY: 180,
                  REPORTS: 365}


def join(root: str, *parts: str) -> str:
    return "/".join([root.rstrip("/"), *[p.strip("/") for p in parts if p]])


def ingest_date(ts_epoch_s: float) -> str:
    return datetime.fromtimestamp(ts_epoch_s, tz=timezone.utc).strftime("%Y-%m-%d")


def batch_object_key(prefix: str, ingest_day: str, shard_id: str, first_seq: str, last_seq: str) -> str:
    """Deterministic key for one Lambda batch (same records -> same key -> idempotent overwrite)."""
    if not (first_seq.isdigit() and last_seq.isdigit()):
        raise ValueError("Kinesis sequence numbers are decimal strings")
    return f"{prefix}/ingest_date={ingest_day}/shard={shard_id}/{int(first_seq):056d}_{int(last_seq):056d}.jsonl.gz"


def split_s3(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError(f"not an s3 uri: {uri}")
    bucket, _, key = uri[5:].partition("/")
    return bucket, key
