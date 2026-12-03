from __future__ import annotations

import hashlib
from collections.abc import Iterable

from aquaops_aws.lambdas.sqs_event import SQSRecord, parse_event
from aquaops_stream.processing.processor import Message


def _partition_for(queue_name: str, group_id: str) -> int:
    identity = f"{queue_name}\0{group_id}".encode("utf-8")
    digest = hashlib.sha256(identity).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def messages_by_group(
    records: Iterable[SQSRecord],
    queue_name: str,
) -> dict[str, list[Message]]:
    if not isinstance(queue_name, str) or not queue_name.strip():
        raise ValueError("queue_name must be a non-empty string")

    groups: dict[str, list[Message]] = {}

    for record in records:
        group_id = record.message_group_id

        if group_id not in groups:
            groups[group_id] = []

        if not record.sequence_number.isdigit():
            raise ValueError("Invalid SQS sequence number")

        groups[group_id].append(
            Message(
                topic=queue_name,
                partition=_partition_for(queue_name, group_id),
                offset=int(record.sequence_number),
                key=group_id.encode("utf-8"),
                value=record.body,
            )
        )

    return groups


def batch_failure_response(
    records: Iterable[SQSRecord],
    first_failed_message_id: str | None,
) -> dict[str, list[dict[str, str]]]:
    batch = list(records)

    if first_failed_message_id is None:
        return {"batchItemFailures": []}

    if not first_failed_message_id:
        raise ValueError("first_failed_message_id must be non-empty")

    first_index = next(
        (
            index
            for index, record in enumerate(batch)
            if record.message_id == first_failed_message_id
        ),
        None,
    )

    if first_index is None:
        raise ValueError("Failed message ID was not found in the batch")

    failures = [
        {"itemIdentifier": record.message_id}
        for record in batch[first_index:]
    ]

    return {"batchItemFailures": failures}

def ordered_group_runs(
    records: Iterable[SQSRecord],
    queue_name: str,
) -> list[tuple[str, list[Message]]]:
    if not isinstance(queue_name, str) or not queue_name.strip():
        raise ValueError("queue_name must be a non-empty string")

    runs: list[tuple[str, list[Message]]] = []

    for record in records:
        group_id = record.message_group_id

        if not record.sequence_number.isdigit():
            raise ValueError("Invalid SQS sequence number")

        message = Message(
            topic=queue_name,
            partition=_partition_for(queue_name, group_id),
            offset=int(record.sequence_number),
            key=group_id.encode("utf-8"),
            value=record.body,
        )

        if not runs or runs[-1][0] != group_id:
            runs.append((group_id, [message]))
        else:
            runs[-1][1].append(message)

    return runs

import base64
import json
import logging
import os
import time

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

from aquaops_aws import lake
from aquaops_aws.objectstore import jsonl_gz, store_for
from aquaops_aws.ops.incidents import DataApiIncidentSink, NullIncidentSink
from aquaops_aws.state.dynamo import DynamoStateStore
from aquaops_stream.contracts.telemetry import iso_us
from aquaops_stream.detection.model import load_all
from aquaops_stream.processing.processor import Processor

log = logging.getLogger("aquaops.sqs_processor")
log.setLevel(logging.INFO)


def _sqs_message_object_key(
    prefix: str,
    day: str,
    queue_name: str,
    group_id: str,
    message_id: str,
) -> str:
    if not message_id:
        raise ValueError("SQS message ID must be non-empty")

    queue_hash = hashlib.sha256(queue_name.encode()).hexdigest()[:12]
    group_hash = hashlib.sha256(group_id.encode()).hexdigest()[:20]
    message_hash = hashlib.sha256(message_id.encode()).hexdigest()

    return (
        f"{prefix}/ingest_date={day}/"
        f"queue={queue_hash}/group={group_hash}/"
        f"message={message_hash}.jsonl.gz"
    )


def _sqs_raw_line(record: SQSRecord) -> dict[str, Any]:
    body = record.body

    try:
        data = body.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        data = base64.b64encode(body).decode("ascii")
        encoding = "base64"

    return {
        "message_id": record.message_id,
        "message_group_id": record.message_group_id,
        "sequence_number": record.sequence_number,
        "sent_timestamp_ms": record.sent_timestamp_ms,
        "approximate_receive_count": record.approximate_receive_count,
        "event_source_arn": record.event_source_arn,
        "aws_region": record.aws_region,
        "data_encoding": encoding,
        "data": data,
    }


def _sqs_serialisable(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: iso_us(value) if isinstance(value, datetime) else value
        for key, value in row.items()
    }


def _sqs_metadata(record: SQSRecord, queue_name: str) -> dict[str, Any]:
    return {
        "source_transport": "sqs",
        "sqs_queue": queue_name,
        "message_id": record.message_id,
        "message_group_id": record.message_group_id,
        "sqs_sequence_number": record.sequence_number,
    }


class SQSStreamProcessorApp:
    def __init__(
        self,
        models: dict,
        state: DynamoStateStore,
        store: Any,
        incidents: Any,
        pipeline: str,
        queue_name: str,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        if not queue_name.strip():
            raise ValueError("queue_name must be non-empty")

        self.models = models
        self.state = state
        self.store = store
        self.incidents = incidents
        self.pipeline = pipeline
        self.queue_name = queue_name
        self.clock = clock

    def _record_lookup(
        self,
        records: list[SQSRecord],
    ) -> dict[tuple[int, int], SQSRecord]:
        return {
            (
                _partition_for(self.queue_name, record.message_group_id),
                int(record.sequence_number),
            ): record
            for record in records
        }

    def _transport_scores(
        self,
        result: Any,
        lookup: dict[tuple[int, int], SQSRecord],
    ) -> list[dict[str, Any]]:
        telemetry = {row["event_id"]: row for row in result.telemetry}
        rows = []

        for score in result.scores:
            row = dict(score)
            source = telemetry[score["event_id"]]

            record = lookup[
                (
                    int(source["kafka_partition"]),
                    int(source["kafka_offset"]),
                )
            ]

            row.update(_sqs_metadata(record, self.queue_name))
            rows.append(_sqs_serialisable(row))

        return rows

    def _transport_dq(
        self,
        result: Any,
        lookup: dict[tuple[int, int], SQSRecord],
    ) -> list[dict[str, Any]]:
        rows = []

        for item in result.dq:
            row = dict(item)

            partition = int(row.pop("kafka_partition"))
            sequence = int(row.pop("kafka_offset"))
            row.pop("kafka_topic", None)

            record = lookup[(partition, sequence)]
            row.update(_sqs_metadata(record, self.queue_name))

            rows.append(_sqs_serialisable(row))

        return rows

    def _transport_dlq(
        self,
        result: Any,
        lookup: dict[tuple[int, int], SQSRecord],
    ) -> list[dict[str, Any]]:
        rows = []

        for _, body in result.dlq:
            row = json.loads(body)

            partition = int(row.pop("source_partition"))
            sequence = int(row.pop("source_offset"))
            row.pop("source_topic", None)

            record = lookup[(partition, sequence)]
            row.update(_sqs_metadata(record, self.queue_name))

            rows.append(row)

        return rows

    def _process_run(
        self,
        group_id: str,
        messages: list[Message],
        run_records: list[SQSRecord],
        lookup: dict[tuple[int, int], SQSRecord],
        now: datetime,
    ) -> dict[str, Any]:

        if not run_records:
            raise ValueError("SQS processing run must contain records")

        if any(
            int(a.sequence_number) >= int(b.sequence_number)
            for a, b in zip(run_records, run_records[1:])
        ):
            raise ValueError("SQS FIFO sequence order is invalid")

        raw_objects = []
        days_by_message = {}
        records_by_message = {}

        for record in run_records:
            message_id = record.message_id

            if message_id in records_by_message:
                raise ValueError("Duplicate SQS message ID in processing run")

            day = datetime.fromtimestamp(
                record.sent_timestamp_ms / 1000,
                tz=timezone.utc,
            ).strftime("%Y-%m-%d")

            raw_key = _sqs_message_object_key(
                lake.RAW_TELEMETRY,
                day,
                self.queue_name,
                group_id,
                message_id,
            )

            self.store.put(
                raw_key,
                jsonl_gz([_sqs_raw_line(record)]),
                "application/x-ndjson",
            )

            raw_objects.append(raw_key)
            days_by_message[message_id] = day
            records_by_message[message_id] = record

        processor = Processor(
            self.models,
            self.state,
            self.pipeline,
            consumer_id=f"lambda:sqs:{self.queue_name}:{group_id}",
            clock=lambda: now,
        )

        result = processor.process(messages)

        payloads = {
            "scores": self._transport_scores(result, lookup),
            "dq": self._transport_dq(result, lookup),
            "dlq": self._transport_dlq(result, lookup),
        }

        written = []

        for kind, rows in payloads.items():
            if not rows:
                continue

            rows_by_message = {}

            for row in rows:
                message_id = row.get("message_id")

                if message_id not in records_by_message:
                    raise ValueError(
                        f"{kind} output has no matching SQS message ID"
                    )

                rows_by_message.setdefault(message_id, []).append(row)

            for message_id, message_rows in sorted(rows_by_message.items()):
                key = _sqs_message_object_key(
                    f"{lake.PROCESSED}/{kind}",
                    days_by_message[message_id],
                    self.queue_name,
                    group_id,
                    message_id,
                )

                message_rows = sorted(
                    message_rows,
                    key=lambda row: json.dumps(
                        row,
                        sort_keys=True,
                        default=str,
                    ),
                )

                self.store.put(
                    key,
                    jsonl_gz(message_rows),
                    "application/x-ndjson",
                )

                written.append({
                    "key": key,
                    "records": len(message_rows),
                })

        incident_count = self.incidents.upsert(
            result.incidents.values()
        )

        from aquaops_aws.lambdas.stream_processor import StreamProcessorApp

        for checkpoint in result.checkpoints:
            checkpoint["sqs_sequence_number"] = run_records[-1].sequence_number

        replay_ids = {
            row["event_id"]: str(row.get("replay_id") or "")
            for row in result.telemetry
        }

        if result.checkpoints or replay_ids:
            self.state.commit_sqs(
                pipeline=self.pipeline,
                checkpoints=result.checkpoints,
                event_replay_ids=replay_ids,
                queue_name=self.queue_name,
                now_iso=iso_us(now),
                now_epoch=int(now.timestamp()),
            )

        processor.commit_state(result)

        latest_rows = StreamProcessorApp._latest_rows(result, now)
        latest_written = 0
        latest_errors = 0

        for row in latest_rows:
            try:
                latest_written += int(self.state.put_latest(row))
            except Exception:
                latest_errors += 1
                log.exception("SQS latest-state projection failed")

        counters = result.counters

        return {
            "group_id": group_id,
            "received": len(run_records),
            "consumed": counters.consumed,
            "processed": counters.processed,
            "scored": counters.scored,
            "rejected": counters.rejected,
            "duplicates": counters.duplicates,
            "late": counters.late,
            "gaps": counters.gaps,
            "dlq": counters.dlq,
            "incidents_upserted": incident_count,
            "latest_written": latest_written,
            "latest_errors": latest_errors,
            "reasons": dict(
                Counter(row["reason"] for row in result.dq)
            ),
            "objects": written,
            "raw_objects": raw_objects,
            "raw_object": raw_objects[0] if len(raw_objects) == 1 else None,
        }

    def handle(self, records: list[SQSRecord]) -> dict[str, Any]:
        started = time.monotonic()
        now = self.clock()

        output = {
            "records": len(records),
            "runs": [],
            "batchItemFailures": [],
        }

        if not records:
            return output

        lookup = self._record_lookup(records)
        runs = ordered_group_runs(records, self.queue_name)

        for group_id, messages in runs:
            run_records = [
                lookup[(message.partition, message.offset)]
                for message in messages
            ]

            try:
                stats = self._process_run(
                    group_id,
                    messages,
                    run_records,
                    lookup,
                    now,
                )

                output["runs"].append(stats)

            except Exception:
                log.exception(
                    "SQS FIFO group processing failed: %s",
                    group_id,
                )

                output["batchItemFailures"] = batch_failure_response(
                    records,
                    run_records[0].message_id,
                )["batchItemFailures"]

                break

        output["duration_ms"] = round(
            (time.monotonic() - started) * 1000,
            2,
        )

        log.info(json.dumps({
            "metric": "sqs_stream_processor_batch",
            "records": output["records"],
            "successful_runs": len(output["runs"]),
            "failed_records": len(output["batchItemFailures"]),
            "duration_ms": output["duration_ms"],
        }))

        return output


_SQS_APP: SQSStreamProcessorApp | None = None


def _build_sqs_app() -> SQSStreamProcessorApp:
    import boto3

    env = os.environ

    state = DynamoStateStore(
        boto3.resource("dynamodb"),
        env["AQUAOPS_STATE_TABLE"],
        env["AQUAOPS_LEDGER_TABLE"],
    )

    incidents = (
        DataApiIncidentSink(
            boto3.client("rds-data"),
            env["AQUAOPS_AURORA_CLUSTER_ARN"],
            env["AQUAOPS_AURORA_SECRET_ARN"],
            env.get("AQUAOPS_AURORA_DATABASE", "aquaops"),
        )
        if env.get("AQUAOPS_AURORA_CLUSTER_ARN")
        else NullIncidentSink()
    )

    return SQSStreamProcessorApp(
        models=load_all(),
        state=state,
        store=store_for(
            env["AQUAOPS_LAKE_ROOT"],
            lambda service: boto3.client(service),
        ),
        incidents=incidents,
        pipeline=env.get(
            "AQUAOPS_PIPELINE",
            "aws-sqs-stream-processor-v1",
        ),
        queue_name=env["AQUAOPS_SQS_QUEUE_NAME"],
    )


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    global _SQS_APP

    if _SQS_APP is None:
        _SQS_APP = _build_sqs_app()

    records = parse_event(event)
    output = _SQS_APP.handle(records)

    return {
        "batchItemFailures": output["batchItemFailures"]
    }
