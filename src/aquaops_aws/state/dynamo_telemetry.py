from __future__ import annotations

import json
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

DEFAULT_READ_CAPACITY = 2
DEFAULT_WRITE_CAPACITY = 5
MAX_FREE_TIER_CAPACITY = 25


def table_definition(
    table_name: str,
    read_capacity: int = DEFAULT_READ_CAPACITY,
    write_capacity: int = DEFAULT_WRITE_CAPACITY,
) -> dict[str, Any]:
    if not 1 <= read_capacity <= MAX_FREE_TIER_CAPACITY:
        raise ValueError(f"read_capacity must be between 1 and {MAX_FREE_TIER_CAPACITY}")
    if not 1 <= write_capacity <= MAX_FREE_TIER_CAPACITY:
        raise ValueError(f"write_capacity must be between 1 and {MAX_FREE_TIER_CAPACITY}")
    return {
        "TableName": table_name,
        "AttributeDefinitions": [
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
        ],
        "KeySchema": [
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        "BillingMode": "PROVISIONED",
        "ProvisionedThroughput": {
            "ReadCapacityUnits": read_capacity,
            "WriteCapacityUnits": write_capacity,
        },
    }


class DynamoTelemetryStore:
    def __init__(self, resource: Any, table_name: str):
        self.client = resource.meta.client
        self.table_name = table_name
        self.serializer = TypeSerializer()
        self.deserializer = TypeDeserializer()

    def _encode(self, item: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {key: self.serializer.serialize(value) for key, value in item.items()}

    def _decode(self, item: dict[str, dict[str, Any]] | None) -> dict[str, Any] | None:
        if not item:
            return None
        return {key: self.deserializer.deserialize(value) for key, value in item.items()}

    def _read(self, pk: str, sk: str) -> dict[str, Any] | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key=self._encode({"pk": pk, "sk": sk}),
            ConsistentRead=True,
        )
        return self._decode(response.get("Item"))

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        return self._read(f"EVENT#{event_id}", "TELEMETRY")

    def get_latest(self, facility_id: str, cooling_mode: str) -> dict[str, Any] | None:
        return self._read(f"FACILITY#{facility_id}", f"LATEST#{cooling_mode}")

    def _event_item(self, event: dict[str, Any], payload: str) -> dict[str, Any]:
        return {
            "pk": f"EVENT#{event['event_id']}",
            "sk": "TELEMETRY",
            "entity": "event",
            "event_id": event["event_id"],
            "facility_id": event["facility_id"],
            "site": event["site"],
            "cooling_mode": event["cooling_mode"],
            "event_time_utc": event["event_time_utc"],
            "payload_json": payload,
        }

    def _latest_item(self, event: dict[str, Any], payload: str) -> dict[str, Any]:
        return {
            "pk": f"FACILITY#{event['facility_id']}",
            "sk": f"LATEST#{event['cooling_mode']}",
            "entity": "latest",
            "facility_id": event["facility_id"],
            "site": event["site"],
            "cooling_mode": event["cooling_mode"],
            "event_id": event["event_id"],
            "event_time_utc": event["event_time_utc"],
            "payload_json": payload,
        }

    def _put_event_only(self, item: dict[str, Any]) -> None:
        self.client.put_item(
            TableName=self.table_name,
            Item=self._encode(item),
            ConditionExpression="attribute_not_exists(pk)",
        )

    def persist(self, event: dict[str, Any]) -> str:
        event_id = event["event_id"]
        event_time = event["event_time_utc"]
        payload = json.dumps(event, separators=(",", ":"), sort_keys=True, allow_nan=False)
        event_item = self._event_item(event, payload)
        latest_item = self._latest_item(event, payload)

        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": self._encode(event_item),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": self._encode(latest_item),
                            "ConditionExpression": "attribute_not_exists(event_time_utc) OR event_time_utc < :incoming",
                            "ExpressionAttributeValues": {":incoming": {"S": event_time}},
                        }
                    },
                ]
            )
            return "inserted"
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code not in {"TransactionCanceledException", "ConditionalCheckFailedException"}:
                raise

            if self.get_event(event_id) is not None:
                return "duplicate"

            latest = self.get_latest(event["facility_id"], event["cooling_mode"])
            if latest is None or latest["event_time_utc"] < event_time:
                raise

            try:
                self._put_event_only(event_item)
            except ClientError as put_error:
                if put_error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    return "duplicate"
                raise
            return "stale"
