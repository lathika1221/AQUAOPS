"""Local stand-in for the Lambda event-source mapping (development and tests only).

Reads every shard of a Kinesis stream (real or Moto) with GetRecords and invokes the
handlers with the same event shape the managed event-source mapping delivers. It does not
reproduce the managed service's batching window, parallelisation factor, bisect-on-error
or retry budget; those are configured in Terraform and only observable on AWS.
"""
from __future__ import annotations

import base64
import time
from typing import Any, Callable, Iterable

from aquaops_aws.lambdas.kinesis_event import build_event


def poll_stream(kinesis: Any, stream: str, handlers: Iterable[Callable[[dict[str, Any]], Any]], batch_size: int = 500,
                positions: dict[str, str] | None = None) -> dict[str, Any]:
    """Deliver all records after ``positions`` (shard -> last seq) to every handler; returns new positions."""
    positions = dict(positions or {})
    desc = kinesis.describe_stream(StreamName=stream)["StreamDescription"]
    arn = desc["StreamARN"]
    stats = {"batches": 0, "records": 0}
    for sh in kinesis.list_shards(StreamName=stream)["Shards"]:
        sid = sh["ShardId"]
        if sid in positions:
            it = kinesis.get_shard_iterator(StreamName=stream, ShardId=sid, ShardIteratorType="AFTER_SEQUENCE_NUMBER",
                                            StartingSequenceNumber=positions[sid])["ShardIterator"]
        else:
            it = kinesis.get_shard_iterator(StreamName=stream, ShardId=sid, ShardIteratorType="TRIM_HORIZON")["ShardIterator"]
        while it:
            r = kinesis.get_records(ShardIterator=it, Limit=batch_size)
            recs = r["Records"]
            if not recs:
                break
            ev = build_event(recs, sid, arn)
            for h in handlers:
                h(ev)
            positions[sid] = recs[-1]["SequenceNumber"]
            stats["batches"] += 1
            stats["records"] += len(recs)
            it = r.get("NextShardIterator")
    stats["positions"] = positions
    return stats


def synthetic_event(payloads: list[tuple[str, bytes]], shard_id: str = "shardId-000000000000", first_seq: int = 1,
                    arrival_epoch: float | None = None) -> dict[str, Any]:
    """A Lambda Kinesis event built directly from payloads (no stream at all), for pure unit tests."""
    t = arrival_epoch if arrival_epoch is not None else time.time()
    recs = [{"PartitionKey": k, "SequenceNumber": str(first_seq + i), "Data": d, "ApproximateArrivalTimestamp": t + i * 0.001}
            for i, (k, d) in enumerate(payloads)]
    return build_event(recs, shard_id, "arn:aws:kinesis:local:000000000000:stream/local")


__all__ = ["poll_stream", "synthetic_event", "base64"]
