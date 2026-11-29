"""Lambda: archive every Kinesis record, unmodified, into the S3 raw zone.

One object per (shard, batch), named by the batch's first and last sequence numbers
(``aquaops_aws.lake.batch_object_key``). A retried batch rewrites the same key with the
same bytes, so retries never create duplicate raw files. The payload is stored exactly as
received (UTF-8 text, or base64 when the bytes are not UTF-8), together with the Kinesis
metadata needed for replay and lineage. Nothing is validated here: raw is the evidence
zone; validation happens in the Glue bronze step and in the stream processor.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from collections import defaultdict
from typing import Any

from aquaops_aws import lake
from aquaops_aws.lambdas.kinesis_event import KinesisRecord, parse_event
from aquaops_aws.objectstore import ObjectStore, jsonl_gz, store_for

log = logging.getLogger("aquaops.raw_archiver")
log.setLevel(logging.INFO)


def raw_line(r: KinesisRecord) -> dict[str, Any]:
    try:
        data, enc = r.data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        data, enc = base64.b64encode(r.data).decode(), "base64"
    return {"shard_id": r.shard_id, "sequence_number": r.sequence_number, "partition_key": r.partition_key,
            "approximate_arrival_timestamp": r.approximate_arrival, "event_source_arn": r.event_source_arn,
            "data_encoding": enc, "data": data}


def archive(records: list[KinesisRecord], store: ObjectStore) -> list[dict[str, Any]]:
    by: dict[tuple[str, str], list[KinesisRecord]] = defaultdict(list)
    for r in records:
        by[(r.shard_id, lake.ingest_date(r.approximate_arrival))].append(r)
    written = []
    for (shard, day), recs in sorted(by.items()):
        recs.sort(key=lambda r: int(r.sequence_number))
        key = lake.batch_object_key(lake.RAW_TELEMETRY, day, shard, recs[0].sequence_number, recs[-1].sequence_number)
        body = jsonl_gz(raw_line(r) for r in recs)
        store.put(key, body, "application/x-ndjson")
        written.append({"key": key, "records": len(recs), "bytes": len(body)})
    return written


_STORE: ObjectStore | None = None


def handler(event: dict[str, Any], context: Any = None, store: ObjectStore | None = None) -> dict[str, Any]:
    global _STORE
    t0 = time.monotonic()
    if store is None:
        if _STORE is None:
            import boto3
            _STORE = store_for(os.environ["AQUAOPS_LAKE_ROOT"], lambda s: boto3.client(s))
        store = _STORE
    recs = parse_event(event)
    written = archive(recs, store)
    now = time.time()
    out = {"records": len(recs), "objects": written, "duration_ms": round((time.monotonic() - t0) * 1000, 2),
           "max_iterator_age_s": round(max((now - r.approximate_arrival for r in recs), default=0.0), 3)}
    # one structured log line per batch; CloudWatch metric filters turn these into metrics
    log.info(json.dumps({"metric": "raw_archiver_batch", **{k: v for k, v in out.items() if k != "objects"},
                         "bytes": sum(w["bytes"] for w in written)}))
    return out
