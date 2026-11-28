"""Build a small local lake from fixture events through the real Lambda handlers."""
from __future__ import annotations

from datetime import datetime, timezone

import boto3

from aquaops_aws.lambdas import raw_archiver
from aquaops_aws.lambdas.kinesis_event import parse_event
from aquaops_aws.lambdas.local_driver import synthetic_event
from aquaops_aws.lambdas.stream_processor import StreamProcessorApp
from aquaops_aws.objectstore import LocalStore
from aquaops_aws.ops.incidents import NullIncidentSink
from aquaops_aws.state.dynamo import DynamoStateStore, table_definitions
from aquaops_stream.contracts.telemetry import encode, stream_key
from aquaops_stream.detection.model import load_all

ARRIVAL = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc).timestamp()


def payloads(events):
    return [(stream_key(e["facility_id"], e["cooling_mode"]), encode(e)) for e in events]


def build_lake(root, events, extra_payloads=(), shard="shardId-000000000000", seq0=1, arrival=ARRIVAL, create_tables=True):
    """Archive + process ``events`` (in order) as one shard's batches; returns (store, processor stats)."""
    store = LocalStore(root)
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    if create_tables:
        for t in table_definitions("st", "ld"):
            ddb.create_table(**t)
    app = StreamProcessorApp(load_all(), DynamoStateStore(ddb, "st", "ld"), store, NullIncidentSink(), "p", "s",
                             clock=lambda: datetime.fromtimestamp(arrival + 3600, tz=timezone.utc))
    pl = payloads(events) + list(extra_payloads)
    stats = []
    for i in range(0, len(pl), 200):
        ev = synthetic_event(pl[i:i + 200], shard, seq0 + i, arrival + i * 0.01)
        raw_archiver.handler(ev, store=store)
        stats.append(app.handle(parse_event(ev)))
    return store, stats
