from __future__ import annotations

import pytest

from aquaops_aws.lambdas.sqs_event import parse_event


def make_record():
    return {
        "messageId": "message-001",
        "body": "{\"event_id\":\"event-001\"}",
        "attributes": {
            "MessageGroupId": "sim-chennai-clean|chiller_tower",
            "SequenceNumber": "12345678901234567890",
            "SentTimestamp": "1796200000000",
            "ApproximateReceiveCount": "1",
        },
        "eventSourceARN": "arn:aws:sqs:ap-southeast-2:123456789012:aquaops-dev-telemetry.fifo",
        "awsRegion": "ap-southeast-2",
    }


def test_parse_fifo_record_preserves_metadata():
    records = parse_event({"Records": [make_record()]})

    assert len(records) == 1
    record = records[0]
    assert record.message_id == "message-001"
    assert record.message_group_id == "sim-chennai-clean|chiller_tower"
    assert record.sequence_number == "12345678901234567890"
    assert record.body == b'{"event_id":"event-001"}'
    assert record.sent_timestamp_ms == 1796200000000
    assert record.approximate_receive_count == 1
    assert record.aws_region == "ap-southeast-2"


def test_parse_empty_event():
    assert parse_event({"Records": []}) == []


def test_rejects_missing_fifo_group_id():
    event = make_record()
    del event["attributes"]["MessageGroupId"]

    with pytest.raises(ValueError):
        parse_event({"Records": [event]})


def test_rejects_invalid_sequence_number():
    event = make_record()
    event["attributes"]["SequenceNumber"] = "invalid"

    with pytest.raises(ValueError):
        parse_event({"Records": [event]})
