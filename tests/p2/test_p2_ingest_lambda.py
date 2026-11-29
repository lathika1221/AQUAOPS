"""Kinesis producer, raw archiver and stream processor against Moto (Kinesis, S3, DynamoDB)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

boto3 = pytest.importorskip("boto3")
pytest.importorskip("moto")

from aquaops_aws import lake  # noqa: E402
from aquaops_aws.ingest.kinesis_producer import KinesisReplayProducer  # noqa: E402
from aquaops_aws.lambdas import raw_archiver  # noqa: E402
from aquaops_aws.lambdas.kinesis_event import build_event, parse_event  # noqa: E402
from aquaops_aws.lambdas.stream_processor import StreamProcessorApp  # noqa: E402
from aquaops_aws.objectstore import S3Store, read_jsonl_gz  # noqa: E402
from aquaops_aws.ops.incidents import NullIncidentSink  # noqa: E402
from aquaops_aws.state.dynamo import DynamoStateStore, StaleStateError, table_definitions  # noqa: E402
from aquaops_stream.contracts.telemetry import encode, stream_key  # noqa: E402
from aquaops_stream.detection.model import load_all  # noqa: E402

STREAM, BUCKET, STATE, LEDGER = "aquaops-test-telemetry", "aquaops-test-lake", "aquaops-test-state", "aquaops-test-ledger"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _setup(shards: int = 2):
    k = boto3.client("kinesis", region_name="us-east-1")
    k.create_stream(StreamName=STREAM, ShardCount=shards)
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    for t in table_definitions(STATE, LEDGER):
        ddb.create_table(**t)
    return k, s3, ddb


def _drain(k) -> dict[str, list[dict]]:
    """Read every shard from TRIM_HORIZON, like the event-source mapping does."""
    arn = k.describe_stream(StreamName=STREAM)["StreamDescription"]["StreamARN"]
    out = {}
    for sh in k.list_shards(StreamName=STREAM)["Shards"]:
        it = k.get_shard_iterator(StreamName=STREAM, ShardId=sh["ShardId"], ShardIteratorType="TRIM_HORIZON")["ShardIterator"]
        recs = []
        while True:
            r = k.get_records(ShardIterator=it, Limit=10000)
            recs += r["Records"]
            if not r["Records"] or r.get("MillisBehindLatest", 0) == 0 and not r["Records"]:
                break
            it = r["NextShardIterator"]
        out[sh["ShardId"]] = (recs, arn)
    return out


def _records(events):
    return [(stream_key(e["facility_id"], e["cooling_mode"]), encode(e)) for e in events]


def _app(ddb, s3, sink=None):
    return StreamProcessorApp(load_all(), DynamoStateStore(ddb, STATE, LEDGER), S3Store(s3, BUCKET), sink or NullIncidentSink(),
                              "test-pipeline", STREAM, clock=lambda: NOW)


def test_producer_preserves_partition_key_and_per_key_order(moto_aws, fixture_events):
    k, _, _ = _setup()
    prod = KinesisReplayProducer(k, STREAM)
    m = prod.publish(_records(fixture_events))
    assert m.records_delivered == len(fixture_events) and m.records_failed_permanently == 0
    # one record per key per call: the 12 streams of one hour fit one call
    assert m.put_calls == len(fixture_events) // 12
    seen = {}
    for shard, (recs, _) in _drain(k).items():
        for r in recs:
            ev = json.loads(r["Data"])
            assert r["PartitionKey"] == stream_key(ev["facility_id"], ev["cooling_mode"])
            seen.setdefault(r["PartitionKey"], set()).add(shard)
            prev = seen.get(("t", r["PartitionKey"]))
            assert prev is None or ev["event_time_utc"] > prev, "per-key order broken"
            seen[("t", r["PartitionKey"])] = ev["event_time_utc"]
    assert all(len(v) == 1 for kk, v in seen.items() if isinstance(kk, str)), "a key was spread across shards"


class FlakyKinesis:
    """Wraps a client and fails chosen records with retryable errors (partial PutRecords failure)."""

    def __init__(self, inner, fail_every: int):
        self.inner, self.n, self.fail_every = inner, 0, fail_every

    def put_records(self, StreamName, Records):
        keep, results = [], []
        for rec in Records:
            self.n += 1
            if self.n % self.fail_every == 0:
                results.append({"ErrorCode": "ProvisionedThroughputExceededException", "ErrorMessage": "slow down"})
            else:
                keep.append(rec)
                results.append(None)
        ok = iter(self.inner.put_records(StreamName=StreamName, Records=keep)["Records"]) if keep else iter(())
        return {"Records": [r if r else next(ok) for r in results]}


def test_producer_retries_partial_failures_without_reordering(moto_aws, fixture_events):
    k, _, _ = _setup(shards=1)
    prod = KinesisReplayProducer(FlakyKinesis(k, 7), STREAM, sleep=lambda s: None)
    m = prod.publish(_records(fixture_events))
    assert m.records_delivered == len(fixture_events) and m.retry_attempts > 0
    assert m.error_codes["ProvisionedThroughputExceededException"] == m.retry_attempts
    (recs, _), = _drain(k).values()
    last = {}
    for r in recs:
        ev = json.loads(r["Data"])
        assert last.get(r["PartitionKey"], "") < ev["event_time_utc"]
        last[r["PartitionKey"]] = ev["event_time_utc"]
    assert len(recs) == len(fixture_events)


def test_raw_archiver_is_replay_safe(moto_aws, fixture_events):
    k, s3, _ = _setup(shards=1)
    KinesisReplayProducer(k, STREAM).publish(_records(fixture_events[:100]))
    (recs, arn), = _drain(k).values()
    shard = k.list_shards(StreamName=STREAM)["Shards"][0]["ShardId"]
    event = build_event(recs, shard, arn)
    store = S3Store(s3, BUCKET)
    a = raw_archiver.handler(event, store=store)
    b = raw_archiver.handler(event, store=store)      # Lambda retry of the same batch
    keys = store.list(lake.RAW_TELEMETRY)
    assert len(keys) == 1 and a["objects"][0]["key"] == b["objects"][0]["key"]
    lines = list(read_jsonl_gz(store.get(keys[0])))
    assert len(lines) == 100 and [json.loads(x["data"]) for x in lines] == fixture_events[:100]
    assert keys[0].startswith("raw/telemetry/ingest_date=") and f"/shard={shard}/" in keys[0]


def test_stream_processor_end_to_end_idempotent(moto_aws, fixture_events):
    k, s3, ddb = _setup(shards=1)
    bad = dict(fixture_events[0])
    bad["synthetic"] = False
    records = _records(fixture_events) + [("x|y", b"{not json"), (stream_key(bad["facility_id"], bad["cooling_mode"]), encode(bad))]
    KinesisReplayProducer(k, STREAM).publish(records)
    (recs, arn), = _drain(k).values()
    shard = k.list_shards(StreamName=STREAM)["Shards"][0]["ShardId"]
    sink = NullIncidentSink()
    app = _app(ddb, s3, sink)
    half = len(recs) // 2
    r1 = app.handle(parse_event(build_event(recs[:half], shard, arn)))["shards"][shard]
    r2 = app.handle(parse_event(build_event(recs[half:], shard, arn)))["shards"][shard]
    assert r1["processed"] + r2["processed"] == len(fixture_events)
    assert r2["rejected"] == 2 and r2["reasons"] == {"malformed_json": 1, "synthetic_flag_required": 1}
    # Lambda redelivers the second batch: skipped by the shard watermark, nothing applied twice
    r3 = app.handle(parse_event(build_event(recs[half:], shard, arn)))["shards"][shard]
    assert r3 == {"received": len(recs) - half, "redelivered_skipped": len(recs) - half}
    # a full producer replay (new sequence numbers, same event ids) is recognised as duplicates
    KinesisReplayProducer(k, STREAM).publish(_records(fixture_events[:24]))
    (recs2, _), = _drain(k).values()
    r4 = app.handle(parse_event(build_event(recs2[len(recs):], shard, arn)))["shards"][shard]
    assert r4["duplicates"] == 24 and r4["scored"] == 0
    store = DynamoStateStore(ddb, STATE, LEDGER)
    latest = store.latest_for_site("chennai")
    assert len(latest) == 4                                           # 2 variants x 2 cooling modes
    assert all(x["event_time"] == "2024-01-02T23:00:00Z" and x["synthetic"] and x["advisory_only"] for x in latest)
    assert {x["anomaly_status"] for x in latest} <= {"warming_up", "normal", "elevated", "alarm"}
    health = store.health("stream_processor")
    assert health and health[0]["last_batch"]["duplicates"] == 24
    kinds = {key.split("/")[2] for key in S3Store(s3, BUCKET).list(lake.PROCESSED)}
    assert kinds == {"scores", "dq", "dlq"}


def test_stale_latest_state_is_rejected(moto_aws):
    _, _, ddb = _setup()
    st = DynamoStateStore(ddb, STATE, LEDGER)
    base = {"facility_id": "sim-dublin-clean", "cooling_mode": "warm_water", "site": "dublin", "anomaly_status": "normal"}
    assert st.put_latest({**base, "event_time": "2024-01-02T05:00:00Z"})
    assert not st.put_latest({**base, "event_time": "2024-01-02T04:00:00Z", "anomaly_status": "alarm"})
    assert not st.put_latest({**base, "event_time": "2024-01-02T05:00:00Z", "anomaly_status": "alarm"})
    assert st.latest_for_facility("sim-dublin-clean")[0]["anomaly_status"] == "normal"
    assert st.stats["stale_latest_rejected"] == 2


def test_checkpoint_revision_conflict_raises(moto_aws, fixture_events):
    k, s3, ddb = _setup(shards=1)
    KinesisReplayProducer(k, STREAM).publish(_records(fixture_events[:48]))
    (recs, arn), = _drain(k).values()
    shard = k.list_shards(StreamName=STREAM)["Shards"][0]["ShardId"]
    st = DynamoStateStore(ddb, STATE, LEDGER)
    app = _app(ddb, s3)
    app.handle(parse_event(build_event(recs[:24], shard, arn)))
    cps = [{"pipeline": "test-pipeline", "stream_key": stream_key(fixture_events[0]["facility_id"], fixture_events[0]["cooling_mode"]),
            "detector_version": "x", "model_sha256": "y", "last_event_time": None, "last_event_id": None, "events_applied": 0,
            "detector_state": {}, "incident_state": {}, "expected_revision": 0, "exists": True}]
    wm = st.shard_watermark("test-pipeline", shard)
    with pytest.raises(StaleStateError):
        st.commit("test-pipeline", cps, shard, "9" * 56, wm, "now")     # revision 0 is stale (stored revision is 1)
    with pytest.raises(StaleStateError):
        st.commit("test-pipeline", [], shard, "9" * 56, "0" * 56, "now")  # wrong previous watermark
