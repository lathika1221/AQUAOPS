"""Write incident rows from the stream processor into the Aurora PostgreSQL operational database.

The upsert keeps human decisions: once a person has acknowledged or closed an incident, the
processor can update its evidence and timing but never its status (same rule as P1). Every
row is advisory: the table constraints reject ``automated_action_taken = true`` and any
recommendation without ``approval_required``. Two transports:

* ``DataApiIncidentSink``  RDS Data API (``rds-data``), used by the Lambda (no VPC, no pool);
* ``PsycopgIncidentSink``  a direct connection, used locally and by integration tests.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Protocol

COLS = ["incident_id", "facility_id", "site", "cooling_mode", "category", "title", "severity", "status", "first_observed",
        "last_observed", "cleared_at", "hours_active", "peak_score", "detector_version", "evidence", "recommendations"]
JSON_COLS = {"evidence", "recommendations"}
TS_COLS = {"first_observed", "last_observed", "cleared_at"}

UPSERT = (
    "INSERT INTO ops.incidents (" + ", ".join(COLS) + ") VALUES (" +
    ", ".join(f"CAST(:{c} AS jsonb)" if c in JSON_COLS else f"CAST(:{c} AS timestamptz)" if c in TS_COLS else f":{c}" for c in COLS) +
    ") ON CONFLICT (incident_id) DO UPDATE SET " +
    ", ".join(f"{c} = EXCLUDED.{c}" for c in COLS if c not in ("incident_id", "status", "first_observed")) +
    ", status = CASE WHEN ops.incidents.status IN ('acknowledged','closed') THEN ops.incidents.status ELSE EXCLUDED.status END"
    ", updated_at = now()"
    " WHERE ops.incidents.last_observed <= EXCLUDED.last_observed"      # never regress to an older view of the incident
)


def _params(row: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for c in COLS:
        v = row.get(c)
        out[c] = json.dumps(v, sort_keys=True) if c in JSON_COLS else v
    return out


class IncidentSink(Protocol):
    def upsert(self, rows: Iterable[dict[str, Any]]) -> int: ...


class NullIncidentSink:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def upsert(self, rows: Iterable[dict[str, Any]]) -> int:
        r = list(rows)
        self.rows += r
        return len(r)


class PsycopgIncidentSink:
    def __init__(self, conn: Any):
        self.conn = conn

    def upsert(self, rows: Iterable[dict[str, Any]]) -> int:
        import re
        sql = re.sub(r":(\w+)", r"%(\1)s", UPSERT.replace("::", "\0")).replace("\0", "::")
        rows = list(rows)
        with self.conn.transaction(), self.conn.cursor() as cur:
            for r in rows:
                cur.execute(sql, _params(r))
        return len(rows)


class DataApiIncidentSink:                                    # pragma: no cover - exercised only against AWS
    def __init__(self, client: Any, cluster_arn: str, secret_arn: str, database: str):
        self.c, self.arn, self.secret, self.db = client, cluster_arn, secret_arn, database

    @staticmethod
    def _field(v: Any) -> dict[str, Any]:
        if v is None:
            return {"isNull": True}
        if isinstance(v, bool):
            return {"booleanValue": v}
        if isinstance(v, int):
            return {"longValue": v}
        if isinstance(v, float):
            return {"doubleValue": v}
        return {"stringValue": str(v)}

    def upsert(self, rows: Iterable[dict[str, Any]]) -> int:
        rows = list(rows)
        if not rows:
            return 0
        sets = [[{"name": k, "value": self._field(v)} for k, v in _params(r).items()] for r in rows]
        tx = self.c.begin_transaction(resourceArn=self.arn, secretArn=self.secret, database=self.db)["transactionId"]
        try:
            for i in range(0, len(sets), 100):
                self.c.batch_execute_statement(resourceArn=self.arn, secretArn=self.secret, database=self.db, sql=UPSERT,
                                               parameterSets=sets[i:i + 100], transactionId=tx)
            self.c.commit_transaction(resourceArn=self.arn, secretArn=self.secret, transactionId=tx)
        except Exception:
            self.c.rollback_transaction(resourceArn=self.arn, secretArn=self.secret, transactionId=tx)
            raise
        return len(rows)
