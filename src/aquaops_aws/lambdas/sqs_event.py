from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SQSRecord:
    message_id: str
    body: bytes
    message_group_id: str
    sequence_number: str
    sent_timestamp_ms: int
    approximate_receive_count: int
    aws_region: str
    event_source_arn: str


def _required_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid SQS field: {field}")
    return value


def parse_event(event: dict[str, Any]) -> list[SQSRecord]:
    if not isinstance(event, dict):
        raise ValueError("SQS event must be a dictionary")

    records = event.get("Records", [])

    if not isinstance(records, list):
        raise ValueError("SQS Records must be a list")

    parsed = []

    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"Invalid SQS record at index {index}")

        message_id = _required_string(record.get("messageId"), "messageId")
        body = _required_string(record.get("body"), "body")
        attributes = record.get("attributes")

        if not isinstance(attributes, dict):
            raise ValueError("Missing SQS attributes")

        group_id = _required_string(
            attributes.get("MessageGroupId"), "MessageGroupId"
        )
        sequence = _required_string(
            attributes.get("SequenceNumber"), "SequenceNumber"
        )

        if not sequence.isdigit():
            raise ValueError("Invalid SQS SequenceNumber")

        try:
            sent_timestamp = int(attributes["SentTimestamp"])
            receive_count = int(attributes["ApproximateReceiveCount"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid SQS timestamp or receive count") from exc

        if sent_timestamp < 0 or receive_count < 1:
            raise ValueError("Invalid SQS timestamp or receive count")

        region = _required_string(record.get("awsRegion"), "awsRegion")
        source_arn = _required_string(
            record.get("eventSourceARN"), "eventSourceARN"
        )

        if ":sqs:" not in source_arn:
            raise ValueError("Invalid SQS event source ARN")

        parsed.append(
            SQSRecord(
                message_id=message_id,
                body=body.encode("utf-8"),
                message_group_id=group_id,
                sequence_number=sequence,
                sent_timestamp_ms=sent_timestamp,
                approximate_receive_count=receive_count,
                aws_region=region,
                event_source_arn=source_arn,
            )
        )

    return parsed
