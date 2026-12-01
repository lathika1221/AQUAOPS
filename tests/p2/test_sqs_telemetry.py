from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone

import pytest

boto3 = pytest.importorskip("boto3")

from aquaops_aws.lambdas.sqs_telemetry import handler
from aquaops_aws.state.dynamo_telemetry import DynamoTelemetryStore, table_definition

TABLE = "aquaops-free-telemetry"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _store() -> DynamoTelemetryStore:
    resource = boto3.resource("dynamodb", region_name="us-east-1")
    resource.create_table(**table_definition(TABLE))
    return DynamoTelemetryStore(resource, TABLE)


def _sqs_record(message_id: str, body: str) -> dict:
    return {"messageId": message_id, "body": body}


def test_table_uses_bounded_provisioned_capacity():
    definition = table_definition(TABLE)
    capacity = definition["ProvisionedThroughput"]
    assert definition["BillingMode"] == "PROVISIONED"
    assert capacity["ReadCapacityUnits"] == 2
    assert capacity["WriteCapacityUnits"] == 5
    assert capacity["ReadCapacityUnits"] <= 25
    assert capacity["WriteCapacityUnits"] <= 25
    assert "GlobalSecondaryIndexes" not in definition


@pytest.mark.parametrize("read_capacity,write_capacity", [(0, 1), (1, 0), (26, 1), (1, 26)])
def test_table_definition_rejects_capacity_outside_free_allowance(read_capacity, write_capacity):
    with pytest.raises(ValueError):
        table_definition(TABLE, read_capacity, write_capacity)


def test_store_inserts_event_and_latest_state(moto_aws, fixture_events):
    store = _store()
    event = fixture_events[0]

    assert store.persist(event) == "inserted"
    assert store.get_event(event["event_id"])["payload_json"] == json.dumps(
        event, separators=(",", ":"), sort_keys=True
    )
    latest = store.get_latest(event["facility_id"], event["cooling_mode"])
    assert latest["event_id"] == event["event_id"]
    assert latest["event_time_utc"] == event["event_time_utc"]


def test_store_deduplicates_replayed_event(moto_aws, fixture_events):
    store = _store()
    event = fixture_events[0]

    assert store.persist(event) == "inserted"
    assert store.persist(event) == "duplicate"


def test_older_event_is_recorded_without_replacing_latest(moto_aws, fixture_events):
    grouped = defaultdict(list)
    for event in fixture_events:
        grouped[(event["facility_id"], event["cooling_mode"])].append(event)
    pair = next(events for events in grouped.values() if len(events) > 1)
    older, newer = sorted(pair, key=lambda row: row["event_time_utc"])[::len(pair) - 1]

    store = _store()
    assert store.persist(newer) == "inserted"
    assert store.persist(older) == "stale"
    latest = store.get_latest(newer["facility_id"], newer["cooling_mode"])
    assert latest["event_id"] == newer["event_id"]
    assert store.get_event(older["event_id"]) is not None


def test_handler_returns_only_invalid_message_for_partial_batch_retry(moto_aws, fixture_events):
    store = _store()
    valid = json.dumps(fixture_events[0])
    invalid = "{not-json"

    result = handler(
        {"Records": [_sqs_record("valid-1", valid), _sqs_record("invalid-1", invalid)]},
        store=store,
        clock=lambda: NOW,
    )

    assert result == {"batchItemFailures": [{"itemIdentifier": "invalid-1"}]}
    assert store.get_event(fixture_events[0]["event_id"]) is not None


def test_handler_rejects_non_synthetic_event_for_dlq(moto_aws, fixture_events):
    store = _store()
    invalid = dict(fixture_events[0])
    invalid["synthetic"] = False

    result = handler(
        {"Records": [_sqs_record("non-synthetic", json.dumps(invalid))]},
        store=store,
        clock=lambda: NOW,
    )

    assert result == {"batchItemFailures": [{"itemIdentifier": "non-synthetic"}]}
    assert store.get_event(invalid["event_id"]) is None


def test_handler_retries_message_after_storage_error(fixture_events):
    class BrokenStore:
        def persist(self, event):
            raise RuntimeError("temporary DynamoDB failure")

    result = handler(
        {"Records": [_sqs_record("retry-me", json.dumps(fixture_events[0]))]},
        store=BrokenStore(),
        clock=lambda: NOW,
    )

    assert result == {"batchItemFailures": [{"itemIdentifier": "retry-me"}]}
