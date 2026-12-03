"""DynamoDB operational state for the stream processor and the low-latency read API.

Table ``aquaops-<env>-state`` (on-demand, single-table design):

====================================  ============================  =================================================
pk                                    sk                            item
====================================  ============================  =================================================
``FACILITY#<facility_id>``            ``STREAM#<cooling_mode>``     latest telemetry + latest anomaly status (read API)
``PIPELINE#<pipeline>``               ``CHECKPOINT#<stream_key>``   detector + incident state, ``revision`` token
``PIPELINE#<pipeline>``               ``SHARD#<shard_id>``          highest Kinesis sequence number fully applied
``HEALTH#<component>``                ``SHARD#<shard_id>``          last batch counters and lag (pipeline health)
====================================  ============================  =================================================

GSI ``by_site`` (``site`` / ``sk``) lists the latest state of every facility at a site.

Table ``aquaops-<env>-event-ledger`` (pk ``event_id``, TTL ``expires_at``): ids of events
already applied, used to recognise replayed duplicates (P1 ``existing_event_ids``).

Stale-write protection:

* checkpoints: ``revision = :expected`` (the P1 optimistic-concurrency token), written in
  ONE ``TransactWriteItems`` with the shard watermark, so state and position move together;
* shard watermark: only moves forward (``attribute_not_exists OR seq < :new``);
* latest facility state: ``attribute_not_exists OR event_time < :t``, so an older event
  (late, or a slower writer) can never overwrite a newer state. A rejected stale write is
  counted, not raised.
"""
from __future__ import annotations

import gzip
import json
import time
from decimal import Decimal
from typing import Any, Iterable

from botocore.exceptions import ClientError

LEDGER_TTL_DAYS = 35            # > Kinesis max retention (365 d is possible; dev uses 24 h) + replay window
BATCH_GET = 100
BATCH_WRITE = 25


def _dec(v: Any) -> Any:
    if isinstance(v, float):
        return None if v != v else Decimal(repr(v))
    if isinstance(v, dict):
        return {k: _dec(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def _undec(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() and "." not in str(v) and "E" not in str(v) else float(v)
    if isinstance(v, dict):
        return {k: _undec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_undec(x) for x in v]
    return v


def pack(obj: Any) -> bytes:
    return gzip.compress(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode(), mtime=0)


def unpack(b: Any) -> Any:
    return json.loads(gzip.decompress(bytes(b.value if hasattr(b, "value") else b)))


class StaleStateError(RuntimeError):
    """A checkpoint or watermark moved on since this invocation read it (concurrent or duplicate writer)."""


class DynamoStateStore:
    """Implements the P1 ``StateStore`` protocol (``load_checkpoint``/``existing_event_ids``) on DynamoDB."""

    def __init__(self, resource: Any, state_table: str, ledger_table: str):
        self.ddb = resource
        self.client = resource.meta.client
        self.state_name, self.ledger_name = state_table, ledger_table
        self.state = resource.Table(state_table)
        self.ledger = resource.Table(ledger_table)
        self.stats = {"stale_latest_rejected": 0, "ledger_unprocessed_retries": 0}

    # ------------------------------------------------------------------ P1 StateStore protocol
    def load_checkpoint(self, pipeline: str, key: str) -> dict[str, Any] | None:
        it = self.state.get_item(Key={"pk": f"PIPELINE#{pipeline}", "sk": f"CHECKPOINT#{key}"}, ConsistentRead=True).get("Item")
        if it is None:
            return None
        return {"model_sha256": it["model_sha256"], "events_applied": int(it["events_applied"]),
                "detector_state": unpack(it["detector_state"]), "incident_state": unpack(it["incident_state"]),
                "revision": int(it["revision"])}

    def existing_event_ids(self, ids: list[str]) -> set[str]:
        found: set[str] = set()
        uniq = sorted(set(ids))
        for i in range(0, len(uniq), BATCH_GET):
            req: dict[str, Any] = {self.ledger_name: {"Keys": [{"event_id": e} for e in uniq[i:i + BATCH_GET]],
                                                      "ProjectionExpression": "event_id", "ConsistentRead": True}}
            for attempt in range(8):
                r = self.client.batch_get_item(RequestItems=req)
                found |= {it["event_id"] for it in r["Responses"].get(self.ledger_name, [])}
                req = r.get("UnprocessedKeys") or {}
                if not req:
                    break
                self.stats["ledger_unprocessed_retries"] += 1
                time.sleep(min(1.0, 0.05 * 2 ** attempt))
            else:
                raise RuntimeError("ledger reads still unprocessed after retries")
        return found

    # ------------------------------------------------------------------ shard position
    def shard_watermark(self, pipeline: str, shard_id: str) -> str | None:
        it = self.state.get_item(Key={"pk": f"PIPELINE#{pipeline}", "sk": f"SHARD#{shard_id}"}, ConsistentRead=True).get("Item")
        return it["seq"] if it else None

    # ------------------------------------------------------------------ commit
    def commit(self, pipeline: str, checkpoints: list[dict[str, Any]], shard_id: str, last_seq_padded: str,
               prev_seq_padded: str | None, now_iso: str) -> None:
        """Checkpoints + shard watermark in one transaction (max 100 items; a batch touches <= 13)."""
        tbl = self.state_name
        items: list[dict[str, Any]] = []
        for cp in checkpoints:
            exp = int(cp["expected_revision"])
            item = {"pk": f"PIPELINE#{pipeline}", "sk": f"CHECKPOINT#{cp['stream_key']}", "stream_key": cp["stream_key"],
                    "detector_version": cp["detector_version"], "model_sha256": cp["model_sha256"],
                    "last_event_time": cp["last_event_time"].strftime("%Y-%m-%dT%H:%M:%SZ") if cp["last_event_time"] else None,
                    "last_event_id": cp["last_event_id"], "events_applied": int(cp["events_applied"]),
                    "kinesis_shard": cp.get("kafka_partition"), "kinesis_sequence": str(cp["kafka_offset"]) if cp.get("kafka_offset") is not None else None,
                    "detector_state": pack(cp["detector_state"]), "incident_state": pack(cp["incident_state"]),
                    "revision": exp + 1, "updated_at": now_iso}
            item = {k: v for k, v in item.items() if v is not None}
            cond = ("attribute_not_exists(pk)" if not cp["exists"] else "revision = :exp")
            put: dict[str, Any] = {"TableName": tbl, "Item": item, "ConditionExpression": cond}
            if cp["exists"]:
                put["ExpressionAttributeValues"] = {":exp": exp}
            items.append({"Put": put})
        items.append({"Put": {"TableName": tbl, "Item": {"pk": f"PIPELINE#{pipeline}", "sk": f"SHARD#{shard_id}",
                                                           "seq": last_seq_padded, "updated_at": now_iso},
                              "ConditionExpression": "attribute_not_exists(pk) OR seq = :prev" if prev_seq_padded
                              else "attribute_not_exists(pk)",
                              **({"ExpressionAttributeValues": {":prev": prev_seq_padded}} if prev_seq_padded else {})}})
        try:
            self.client.transact_write_items(TransactItems=_dec(items))   # resource client serialises Python types
        except ClientError as e:
            if e.response["Error"]["Code"] == "TransactionCanceledException":
                raise StaleStateError(f"checkpoint/watermark changed concurrently: {e.response.get('CancellationReasons')}") from e
            raise

    def record_ledger(self, event_ids: Iterable[str], replay_ids: dict[str, str], now_epoch: int) -> None:
        exp = now_epoch + LEDGER_TTL_DAYS * 86400
        with self.ledger.batch_writer(overwrite_by_pkeys=["event_id"]) as bw:   # retries unprocessed items itself
            for e in event_ids:
                bw.put_item(Item={"event_id": e, "replay_id": replay_ids.get(e, ""), "applied_at": now_epoch, "expires_at": exp})

    def put_latest(self, row: dict[str, Any]) -> bool:
        """Conditional write of one facility stream's latest state. False = rejected as stale."""
        item = _dec({**row, "pk": f"FACILITY#{row['facility_id']}", "sk": f"STREAM#{row['cooling_mode']}"})
        try:
            self.state.put_item(Item=item, ConditionExpression="attribute_not_exists(pk) OR event_time < :t",
                                ExpressionAttributeValues={":t": row["event_time"]})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                self.stats["stale_latest_rejected"] += 1
                return False
            raise

    def put_health(self, component: str, shard_id: str, row: dict[str, Any], seq_padded: str) -> bool:
        item = _dec({**row, "pk": f"HEALTH#{component}", "sk": f"SHARD#{shard_id}", "seq": seq_padded})
        try:
            self.state.put_item(Item=item, ConditionExpression="attribute_not_exists(pk) OR seq <= :s",
                                ExpressionAttributeValues={":s": seq_padded})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    # ------------------------------------------------------------------ read API (dashboards, ops tools)
    def latest_for_facility(self, facility_id: str) -> list[dict[str, Any]]:
        r = self.state.query(KeyConditionExpression="pk = :p AND begins_with(sk, :s)",
                             ExpressionAttributeValues={":p": f"FACILITY#{facility_id}", ":s": "STREAM#"})
        return [_undec(i) for i in r["Items"]]

    def latest_for_site(self, site: str) -> list[dict[str, Any]]:
        r = self.state.query(IndexName="by_site", KeyConditionExpression="site = :s",
                             ExpressionAttributeValues={":s": site})
        return [_undec(i) for i in r["Items"]]

    def health(self, component: str) -> list[dict[str, Any]]:
        r = self.state.query(KeyConditionExpression="pk = :p", ExpressionAttributeValues={":p": f"HEALTH#{component}"})
        return [_undec(i) for i in r["Items"]]


    def commit_sqs(
        self,
        pipeline: str,
        checkpoints: list[dict[str, Any]],
        event_replay_ids: dict[str, str],
        queue_name: str,
        now_iso: str,
        now_epoch: int,
    ) -> None:
        """Atomically persist SQS detector checkpoints and event-ledger entries."""
        if not queue_name.strip():
            raise ValueError("queue_name must be non-empty")

        if len(checkpoints) + len(event_replay_ids) > 100:
            raise ValueError("DynamoDB transaction exceeds 100 operations")

        if len({cp["stream_key"] for cp in checkpoints}) != len(checkpoints):
            raise ValueError("Duplicate checkpoint stream_key")

        items: list[dict[str, Any]] = []
        for cp in checkpoints:
            expected = int(cp["expected_revision"])
            last_time = cp.get("last_event_time")
            if hasattr(last_time, "strftime"):
                last_time = last_time.strftime("%Y-%m-%dT%H:%M:%SZ")

            sequence = cp.get("sqs_sequence_number")

            if sequence is None or not str(sequence).isdigit():
                raise ValueError("SQS checkpoint requires a valid sequence number")

            item = {
                "pk": f"PIPELINE#{pipeline}",
                "sk": f"CHECKPOINT#{cp['stream_key']}",
                "stream_key": cp["stream_key"],
                "source_transport": "sqs",
                "sqs_queue": queue_name,
                "sqs_sequence_number": str(sequence),
                "detector_version": cp["detector_version"],
                "model_sha256": cp["model_sha256"],
                "last_event_time": last_time,
                "last_event_id": cp["last_event_id"],
                "events_applied": int(cp["events_applied"]),
                "detector_state": pack(cp["detector_state"]),
                "incident_state": pack(cp["incident_state"]),
                "revision": expected + 1,
                "updated_at": now_iso,
            }
            item = {k: v for k, v in item.items() if v is not None}

            put = {
                "TableName": self.state_name,
                "Item": item,
                "ConditionExpression": (
                    "revision = :exp" if cp["exists"] else "attribute_not_exists(pk)"
                ),
            }
            if cp["exists"]:
                put["ExpressionAttributeValues"] = {":exp": expected}

            items.append({"Put": put})

        expires_at = now_epoch + LEDGER_TTL_DAYS * 86400

        for event_id, replay_id in sorted(event_replay_ids.items()):
            if not event_id:
                raise ValueError("event_id must be non-empty")

            items.append({
                "Put": {
                    "TableName": self.ledger_name,
                    "Item": {
                        "event_id": event_id,
                        "replay_id": replay_id,
                        "applied_at": now_epoch,
                        "expires_at": expires_at,
                    },
                    "ConditionExpression": "attribute_not_exists(event_id)",
                }
            })

        if not items:
            return

        try:
            self.client.transact_write_items(TransactItems=_dec(items))
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "TransactionCanceledException":
                raise StaleStateError(
                    f"SQS checkpoint or event ledger transaction conflict: "
                    f"{exc.response.get('CancellationReasons')}"
                ) from exc
            raise

def table_definitions(state_table: str, ledger_table: str) -> list[dict[str, Any]]:
    """CreateTable arguments (used by the emulator tests; Terraform declares the same keys)."""
    return [
        {"TableName": state_table, "BillingMode": "PAY_PER_REQUEST",
         "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
         "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"},
                                  {"AttributeName": "site", "AttributeType": "S"}],
         "GlobalSecondaryIndexes": [{"IndexName": "by_site", "KeySchema": [{"AttributeName": "site", "KeyType": "HASH"},
                                                                           {"AttributeName": "sk", "KeyType": "RANGE"}],
                                     "Projection": {"ProjectionType": "ALL"}}]},
        {"TableName": ledger_table, "BillingMode": "PAY_PER_REQUEST",
         "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"}],
         "AttributeDefinitions": [{"AttributeName": "event_id", "AttributeType": "S"}]},
    ]
