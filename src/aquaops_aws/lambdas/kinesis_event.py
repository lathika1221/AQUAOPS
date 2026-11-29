"""Kinesis -> Lambda event records (the event-source-mapping payload) and helpers."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class KinesisRecord:
    shard_id: str
    sequence_number: str
    partition_key: str
    data: bytes
    approximate_arrival: float          # epoch seconds
    event_source_arn: str

    @property
    def shard_index(self) -> int:
        return int(self.shard_id.rsplit("-", 1)[-1])

    @property
    def seq_padded(self) -> str:
        return f"{int(self.sequence_number):056d}"


def parse_event(event: dict[str, Any]) -> list[KinesisRecord]:
    out = []
    for r in event.get("Records", []):
        k = r["kinesis"]
        out.append(KinesisRecord(shard_id=r["eventID"].split(":", 1)[0], sequence_number=k["sequenceNumber"],
                                 partition_key=k["partitionKey"], data=base64.b64decode(k["data"]),
                                 approximate_arrival=float(k["approximateArrivalTimestamp"]),
                                 event_source_arn=r.get("eventSourceARN", "")))
    return out


def build_event(records: Iterable[dict[str, Any]], shard_id: str, stream_arn: str) -> dict[str, Any]:
    """Shape GetRecords output like the event a Lambda event-source mapping delivers (local driver, tests)."""
    recs = []
    for r in records:
        t = r["ApproximateArrivalTimestamp"]
        ts = t.timestamp() if hasattr(t, "timestamp") else float(t)
        recs.append({"kinesis": {"kinesisSchemaVersion": "1.0", "partitionKey": r["PartitionKey"],
                                 "sequenceNumber": r["SequenceNumber"], "data": base64.b64encode(r["Data"]).decode(),
                                 "approximateArrivalTimestamp": ts},
                     "eventSource": "aws:kinesis", "eventVersion": "1.0", "eventID": f"{shard_id}:{r['SequenceNumber']}",
                     "eventName": "aws:kinesis:record", "eventSourceARN": stream_arn, "awsRegion": "local"})
    return {"Records": recs}
