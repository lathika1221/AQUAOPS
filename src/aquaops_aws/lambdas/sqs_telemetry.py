from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Callable

from aquaops_stream.contracts.telemetry import ValidationError, decode_and_validate

from aquaops_aws.state.dynamo_telemetry import DynamoTelemetryStore

log = logging.getLogger("aquaops.sqs_telemetry")
log.setLevel(logging.INFO)

_STORE: DynamoTelemetryStore | None = None


def _build_store() -> DynamoTelemetryStore:
    import boto3

    table_name = os.environ["AQUAOPS_TELEMETRY_TABLE"]
    region = os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "ap-southeast-2"))
    return DynamoTelemetryStore(boto3.resource("dynamodb", region_name=region), table_name)


def handler(
    event: dict[str, Any],
    context: Any = None,
    store: DynamoTelemetryStore | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, list[dict[str, str]]]:
    global _STORE
    if store is None:
        if _STORE is None:
            _STORE = _build_store()
        store = _STORE

    now_fn = clock or (lambda: datetime.now(timezone.utc))
    failures: list[dict[str, str]] = []
    records = event.get("Records", [])

    for record in records:
        message_id = record.get("messageId")
        if not isinstance(message_id, str) or not message_id:
            raise ValueError("SQS event record is missing messageId")

        try:
            body = record.get("body")
            payload = body if isinstance(body, bytes) else body.encode("utf-8") if isinstance(body, str) else body
            validated = decode_and_validate(payload, now=now_fn())
            store.persist(validated.raw)
        except ValidationError as error:
            log.warning(json.dumps({
                "event": "telemetry_rejected",
                "message_id": message_id,
                "reason": error.reason,
            }))
            failures.append({"itemIdentifier": message_id})
        except Exception:
            log.exception("SQS telemetry processing failed for message %s", message_id)
            failures.append({"itemIdentifier": message_id})

    log.info(json.dumps({
        "event": "sqs_batch_complete",
        "received": len(records),
        "failed": len(failures),
    }))
    return {"batchItemFailures": failures}
