import pytest

# the processor imports the DynamoDB state store (botocore); the plain pytest job has no AWS SDK
pytest.importorskip("boto3")

from aquaops_aws.lambdas.sqs_event import SQSRecord  # noqa: E402
from aquaops_aws.lambdas.sqs_processor import (  # noqa: E402
    messages_by_group,
    batch_failure_response,
)


def make_record(message_id, group_id, sequence):
    return SQSRecord(
        message_id=message_id,
        body=b'{"event_id":"event-001"}',
        message_group_id=group_id,
        sequence_number=str(sequence),
        sent_timestamp_ms=1796200000000,
        approximate_receive_count=1,
        aws_region="ap-southeast-2",
        event_source_arn="arn:aws:sqs:ap-southeast-2:123456789012:aquaops-dev.fifo",
    )


def test_messages_are_grouped_without_reordering():
    group_a = "sim-chennai-clean|chiller_tower"
    group_b = "sim-dublin-clean|warm_water"

    records = [
        make_record("a1", group_a, 101),
        make_record("b1", group_b, 201),
        make_record("a2", group_a, 102),
    ]

    groups = messages_by_group(records, "aquaops-dev.fifo")

    assert list(groups) == [group_a, group_b]
    assert [m.offset for m in groups[group_a]] == [101, 102]
    assert [m.offset for m in groups[group_b]] == [201]
    assert all(m.key == group_a.encode() for m in groups[group_a])


def test_message_partition_is_deterministic():
    group = "sim-chennai-clean|chiller_tower"
    records = [make_record("a1", group, 101)]

    first = messages_by_group(records, "aquaops-dev.fifo")
    second = messages_by_group(records, "aquaops-dev.fifo")

    assert first[group][0].partition == second[group][0].partition


def test_failure_retries_failed_and_later_unprocessed_records():
    group_a = "sim-chennai-clean|chiller_tower"
    group_b = "sim-dublin-clean|warm_water"

    records = [
        make_record("a1", group_a, 101),
        make_record("b1", group_b, 201),
        make_record("a2", group_a, 102),
    ]

    response = batch_failure_response(records, "a1")

    assert response == {
        "batchItemFailures": [
            {"itemIdentifier": "a1"},
            {"itemIdentifier": "b1"},
            {"itemIdentifier": "a2"},
        ]
    }


def test_failure_mid_batch_retries_only_failed_and_later_records():
    records = [
        make_record("a1", "group-a", 101),
        make_record("b1", "group-b", 201),
        make_record("a2", "group-a", 102),
    ]

    response = batch_failure_response(records, "b1")

    assert response == {
        "batchItemFailures": [
            {"itemIdentifier": "b1"},
            {"itemIdentifier": "a2"},
        ]
    }


def test_no_failures_returns_empty_failure_list():
    records = [make_record("a1", "group-a", 101)]

    assert batch_failure_response(records, None) == {
        "batchItemFailures": []
    }


def test_unknown_failure_message_is_rejected():
    records = [make_record("a1", "group-a", 101)]

    import pytest

    with pytest.raises(ValueError):
        batch_failure_response(records, "unknown")

def test_interleaved_fifo_groups_preserve_original_batch_order():
    from aquaops_aws.lambdas.sqs_processor import ordered_group_runs

    group_a = "sim-chennai-clean|chiller_tower"
    group_b = "sim-dublin-clean|warm_water"

    records = [
        make_record("a1", group_a, 101),
        make_record("b1", group_b, 201),
        make_record("a2", group_a, 102),
    ]

    runs = ordered_group_runs(records, "aquaops-dev.fifo")

    assert [
        (group, [message.offset for message in messages])
        for group, messages in runs
    ] == [
        (group_a, [101]),
        (group_b, [201]),
        (group_a, [102]),
    ]

import boto3
import pytest

from datetime import datetime, timezone
from aquaops_aws.state.dynamo import (
    DynamoStateStore,
    StaleStateError,
    table_definitions,
)


def make_sqs_store():
    resource = boto3.resource("dynamodb", region_name="us-east-1")
    state_name = "aquaops-sqs-test-state"
    ledger_name = "aquaops-sqs-test-ledger"

    for definition in table_definitions(state_name, ledger_name):
        resource.create_table(**definition)

    return resource, DynamoStateStore(resource, state_name, ledger_name)


def make_checkpoint(stream_key="sim-chennai-clean|chiller_tower"):
    return {
        "stream_key": stream_key,
        "detector_version": "test-detector-v1",
        "model_sha256": "test-model-sha256",
        "last_event_time": datetime(2024, 1, 2, tzinfo=timezone.utc),
        "last_event_id": "event-001",
        "events_applied": 1,
        "detector_state": {"events_applied": 1},
        "incident_state": {},
        "expected_revision": 0,
        "exists": False,
        "sqs_sequence_number": "12345678901234567890",
    }


def test_sqs_checkpoint_and_ledger_commit_atomically(moto_aws):
    resource, store = make_sqs_store()

    store.commit_sqs(
        pipeline="test-sqs",
        checkpoints=[make_checkpoint()],
        event_replay_ids={"event-001": "replay-001"},
        queue_name="aquaops-dev-telemetry.fifo",
        now_iso="2026-12-02T06:00:00.000000Z",
        now_epoch=1796191200,
    )

    checkpoint = store.load_checkpoint(
        "test-sqs",
        "sim-chennai-clean|chiller_tower",
    )

    assert checkpoint is not None
    assert checkpoint["revision"] == 1
    assert checkpoint["events_applied"] == 1
    assert store.existing_event_ids(["event-001"]) == {"event-001"}

    item = resource.Table(store.state_name).get_item(
        Key={
            "pk": "PIPELINE#test-sqs",
            "sk": "CHECKPOINT#sim-chennai-clean|chiller_tower",
        },
        ConsistentRead=True,
    )["Item"]

    assert item["source_transport"] == "sqs"
    assert item["sqs_queue"] == "aquaops-dev-telemetry.fifo"
    assert item["sqs_sequence_number"] == "12345678901234567890"
    assert "kinesis_shard" not in item
    assert "kinesis_sequence" not in item


def test_sqs_checkpoint_rejects_kafka_only_sequence(moto_aws):
    _, store = make_sqs_store()

    checkpoint = make_checkpoint()
    checkpoint.pop("sqs_sequence_number")
    checkpoint["kafka_offset"] = 12345678901234567890

    with pytest.raises(
        ValueError,
        match="SQS checkpoint requires a valid sequence number",
    ):
        store.commit_sqs(
            pipeline="test-sqs",
            checkpoints=[checkpoint],
            event_replay_ids={},
            queue_name="aquaops-dev-telemetry.fifo",
            now_iso="2026-12-02T06:00:00.000000Z",
            now_epoch=1796191200,
        )

    assert store.load_checkpoint(
        "test-sqs",
        "sim-chennai-clean|chiller_tower",
    ) is None


def test_sqs_transaction_failure_does_not_save_checkpoint(moto_aws):
    _, store = make_sqs_store()

    store.record_ledger(
        ["event-existing"],
        {"event-existing": "replay-existing"},
        1796191200,
    )

    with pytest.raises(StaleStateError):
        store.commit_sqs(
            pipeline="test-sqs",
            checkpoints=[make_checkpoint()],
            event_replay_ids={"event-existing": "replay-existing"},
            queue_name="aquaops-dev-telemetry.fifo",
            now_iso="2026-12-02T06:00:00.000000Z",
            now_epoch=1796191200,
        )

    checkpoint = store.load_checkpoint(
        "test-sqs",
        "sim-chennai-clean|chiller_tower",
    )

    assert checkpoint is None
    assert store.existing_event_ids(["event-existing"]) == {"event-existing"}

import boto3
from datetime import datetime, timezone

from aquaops_aws.lambdas.sqs_event import parse_event
from aquaops_aws.lambdas.sqs_processor import SQSStreamProcessorApp
from aquaops_aws.objectstore import S3Store
from aquaops_aws.ops.incidents import NullIncidentSink
from aquaops_aws.state.dynamo import DynamoStateStore, table_definitions
from aquaops_stream.contracts.telemetry import encode, stream_key
from aquaops_stream.detection.model import load_all


SQS_NOW = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)
SQS_QUEUE = "aquaops-test-telemetry.fifo"
SQS_PIPELINE = "test-sqs-app"
SQS_STATE = "aquaops-sqs-app-state"
SQS_LEDGER = "aquaops-sqs-app-ledger"
SQS_BUCKET = "aquaops-sqs-app-lake"


def make_sqs_app():
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=SQS_BUCKET)

    ddb = boto3.resource("dynamodb", region_name="us-east-1")

    for definition in table_definitions(SQS_STATE, SQS_LEDGER):
        ddb.create_table(**definition)

    state = DynamoStateStore(ddb, SQS_STATE, SQS_LEDGER)
    store = S3Store(s3, SQS_BUCKET)

    app = SQSStreamProcessorApp(
        models=load_all(),
        state=state,
        store=store,
        incidents=NullIncidentSink(),
        pipeline=SQS_PIPELINE,
        queue_name=SQS_QUEUE,
        clock=lambda: SQS_NOW,
    )

    return app, state, store, ddb


def make_sqs_app_event(event, message_id="message-001", sequence="12345678901234567890"):
    group_id = stream_key(event["facility_id"], event["cooling_mode"])

    return parse_event({
        "Records": [{
            "messageId": message_id,
            "body": encode(event).decode("utf-8"),
            "attributes": {
                "MessageGroupId": group_id,
                "SequenceNumber": sequence,
                "SentTimestamp": "1796200000000",
                "ApproximateReceiveCount": "1",
            },
            "eventSourceARN": (
                "arn:aws:sqs:ap-southeast-2:123456789012:"
                + SQS_QUEUE
            ),
            "awsRegion": "ap-southeast-2",
        }]
    })


def test_sqs_app_processes_and_persists_event(moto_aws, fixture_events):
    app, state, store, ddb = make_sqs_app()

    event = fixture_events[0]
    group_id = stream_key(event["facility_id"], event["cooling_mode"])

    records = make_sqs_app_event(event)

    result = app.handle(records)

    assert result["batchItemFailures"] == []

    checkpoint = ddb.Table(SQS_STATE).get_item(
        Key={
            "pk": f"PIPELINE#{SQS_PIPELINE}",
            "sk": f"CHECKPOINT#{group_id}",
        },
        ConsistentRead=True,
    )["Item"]

    assert checkpoint["source_transport"] == "sqs"
    assert checkpoint["sqs_queue"] == SQS_QUEUE
    assert checkpoint["sqs_sequence_number"] == "12345678901234567890"

    assert state.existing_event_ids([event["event_id"]]) == {
        event["event_id"]
    }

    assert store.list("raw/telemetry")
    assert store.list("processed/stream")


def test_sqs_app_redelivery_with_different_batch_boundaries(moto_aws, fixture_events):
    from aquaops_stream.contracts.telemetry import make_event_id

    app, state, store, ddb = make_sqs_app()

    event_a = dict(fixture_events[0])
    event_a["event_time_utc"] = "2024-01-02T00:00:00Z"
    event_a["ingestion_time_utc"] = "2024-01-02T00:05:00Z"
    event_a["event_id"] = make_event_id(
        event_a["facility_id"],
        event_a["cooling_mode"],
        event_a["event_time_utc"],
    )

    event_b = dict(event_a)
    event_b["event_time_utc"] = "2024-01-02T01:00:00Z"
    event_b["ingestion_time_utc"] = "2024-01-02T01:05:00Z"
    event_b["sequence_no"] = int(event_a["sequence_no"]) + 1
    event_b["event_id"] = make_event_id(
        event_b["facility_id"],
        event_b["cooling_mode"],
        event_b["event_time_utc"],
    )

    records_a = make_sqs_app_event(
        event_a,
        message_id="message-batch-a",
        sequence="101",
    )
    records_b = make_sqs_app_event(
        event_b,
        message_id="message-batch-b",
        sequence="102",
    )

    initial = app.handle(records_a + records_b)

    assert initial["batchItemFailures"] == []
    assert initial["runs"][0]["scored"] == 2
    assert initial["runs"][0]["rejected"] == 0
    assert initial["runs"][0]["dlq"] == 0

    raw_before = set(store.list("raw/telemetry"))
    processed_before = set(store.list("processed/stream"))

    scores_before = {key for key in processed_before if "/scores/" in key}
    dq_before = {key for key in processed_before if "/dq/" in key}
    dlq_before = {key for key in processed_before if "/dlq/" in key}

    assert len(raw_before) == 2
    assert len(scores_before) == 2

    replay_a = app.handle(records_a)
    replay_b = app.handle(records_b)

    assert replay_a["batchItemFailures"] == []
    assert replay_b["batchItemFailures"] == []

    assert replay_a["runs"][0]["duplicates"] == 1
    assert replay_b["runs"][0]["duplicates"] == 1

    assert replay_a["runs"][0]["scored"] == 0
    assert replay_b["runs"][0]["scored"] == 0

    raw_after = set(store.list("raw/telemetry"))
    processed_after = set(store.list("processed/stream"))

    scores_after = {key for key in processed_after if "/scores/" in key}
    dq_after = {key for key in processed_after if "/dq/" in key}
    dlq_after = {key for key in processed_after if "/dlq/" in key}

    assert raw_after == raw_before
    assert scores_after == scores_before
    assert dlq_after == dlq_before
    assert len(dq_after - dq_before) == 2

    keys_after_first_replay = processed_after

    app.handle(records_a)
    app.handle(records_b)

    assert set(store.list("processed/stream")) == keys_after_first_replay


def test_sqs_app_redelivery_does_not_score_twice(moto_aws, fixture_events):
    app, state, store, ddb = make_sqs_app()

    event = fixture_events[0]
    group_id = stream_key(event["facility_id"], event["cooling_mode"])
    records = make_sqs_app_event(event)

    first = app.handle(records)
    second = app.handle(records)

    assert first["batchItemFailures"] == []
    assert second["batchItemFailures"] == []
    assert second["runs"][0]["duplicates"] == 1
    assert second["runs"][0]["scored"] == 0

    checkpoint = ddb.Table(SQS_STATE).get_item(
        Key={
            "pk": f"PIPELINE#{SQS_PIPELINE}",
            "sk": f"CHECKPOINT#{group_id}",
        },
        ConsistentRead=True,
    )["Item"]

    assert checkpoint["revision"] == 1

def test_sqs_app_stops_after_first_failed_run_and_retries_remaining_records(
    monkeypatch,
):
    group_a = "sim-chennai-clean|chiller_tower"
    group_b = "sim-dublin-clean|warm_water"

    records = [
        make_record("a1", group_a, 101),
        make_record("b1", group_b, 201),
        make_record("a2", group_a, 102),
    ]

    app = SQSStreamProcessorApp(
        models={},
        state=object(),
        store=object(),
        incidents=object(),
        pipeline="test-sqs",
        queue_name="aquaops-dev.fifo",
    )

    calls = []

    def fake_process_run(group_id, messages, run_records, lookup, now):
        calls.append(group_id)

        if group_id == group_b:
            raise RuntimeError("Simulated processing failure")

        return {"group_id": group_id, "scored": 1}

    monkeypatch.setattr(app, "_process_run", fake_process_run)

    output = app.handle(records)

    assert calls == [group_a, group_b]
    assert output["runs"] == [
        {"group_id": group_a, "scored": 1}
    ]

    assert output["batchItemFailures"] == [
        {"itemIdentifier": "b1"},
        {"itemIdentifier": "a2"},
    ]


def test_sqs_app_retries_entire_batch_when_first_run_fails(monkeypatch):
    group_a = "sim-chennai-clean|chiller_tower"
    group_b = "sim-dublin-clean|warm_water"

    records = [
        make_record("a1", group_a, 101),
        make_record("b1", group_b, 201),
        make_record("a2", group_a, 102),
    ]

    app = SQSStreamProcessorApp(
        models={},
        state=object(),
        store=object(),
        incidents=object(),
        pipeline="test-sqs",
        queue_name="aquaops-dev.fifo",
    )

    calls = []

    def fail_run(group_id, messages, run_records, lookup, now):
        calls.append(group_id)
        raise RuntimeError("Simulated first-run failure")

    monkeypatch.setattr(app, "_process_run", fail_run)

    output = app.handle(records)

    assert calls == [group_a]

    assert output["batchItemFailures"] == [
        {"itemIdentifier": "a1"},
        {"itemIdentifier": "b1"},
        {"itemIdentifier": "a2"},
    ]
