"""LOCAL EMULATOR of the AWS DMS PostgreSQL -> S3 (Parquet) output, for development and tests.

This is NOT AWS DMS. It reproduces the *file contract* the CDC processing depends on, using
PostgreSQL's own logical decoding (``test_decoding``) so that change order, commit timestamps
and LSNs are real values from the database's WAL:

* full load: ``<folder>/<schema>/<table>/LOAD00000001.parquet``, ``Op = 'I'``;
* CDC: ``<folder>/<schema>/<table>/<YYYYMMDD>/<YYYYMMDD-HHMMSSffffff>.parquet`` with ``Op`` in
  I/U/D, ``dms_commit_ts``, ``dms_change_seq`` (35 digits, monotonic: commit time + LSN + index,
  the emulator's encoding of DMS's ``AR_H_CHANGE_SEQ``) and ``dms_stream_position`` (LSN).

Like DMS, the slot is created before the full load starts, so changes made during the load
appear both in the load and in CDC; applying full row images in sequence order makes that safe.
Lag measured through this emulator is the emulator's polling delay, not DMS replication lag.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from aquaops_aws.cdc.tables import CHANGE_SEQ, COMMIT_TS, OP, PRIMARY_KEYS, SCHEMA, STREAM_POS
from aquaops_aws.objectstore import ObjectStore

INT = {"integer", "bigint", "smallint"}
FLOAT = {"double precision", "real", "numeric"}
TS = {"timestamp with time zone", "timestamp without time zone"}
JSON = {"jsonb", "json"}
TOKEN = re.compile(r"(\w+)\[([^\]]+)\]:('(?:[^']|'')*'|\S+)")


def arrow_type(pg: str) -> pa.DataType:
    if pg in INT:
        return pa.int64()
    if pg in FLOAT:
        return pa.float64()
    if pg == "boolean":
        return pa.bool_()
    if pg in TS:
        return pa.timestamp("us", tz="UTC")
    return pa.string()


def canonical_json(v: Any) -> str:
    return json.dumps(v if not isinstance(v, str) else json.loads(v), sort_keys=True, separators=(",", ":"))


def convert(pg: str, raw: str | None) -> Any:
    if raw is None or raw == "null":
        return None
    if raw.startswith("'"):
        raw = raw[1:-1].replace("''", "'")
    if pg in INT:
        return int(raw)
    if pg in FLOAT:
        return float(raw)
    if pg == "boolean":
        return raw == "true"
    if pg in TS:
        t = datetime.fromisoformat(raw.replace(" ", "T"))
        return t.astimezone(timezone.utc)
    if pg in JSON:
        return canonical_json(raw)
    return raw


def parse_change(data: str) -> tuple[str, str, str, dict[str, tuple[str, str | None]]] | None:
    """'table ops.t: INSERT: a[text]:'x' ...' -> (schema, table, op, {col: (type, raw)})."""
    m = re.match(r"table (\w+)\.(\w+): (INSERT|UPDATE|DELETE): (.*)$", data, re.S)
    if not m:
        return None
    schema, table, op, rest = m.groups()
    if "new-tuple:" in rest:
        rest = rest.split("new-tuple:", 1)[1]
    if rest.strip() == "(no-tuple-data)":
        return schema, table, op, {}
    cols = {name: (typ, None if val == "null" else ("\0toast" if val == "unchanged-toast-datum" else val))
            for name, typ, val in TOKEN.findall(rest)}
    return schema, table, op, cols


def lsn_int(lsn: str) -> int:
    hi, lo = lsn.split("/")
    return (int(hi, 16) << 32) + int(lo, 16)


class LocalDmsEmulator:
    def __init__(self, conn: Any, store: ObjectStore, folder: str = "cdc/aurora", slot: str | None = None,
                 tables: list[str] | None = None):
        # replication slots are cluster-wide but belong to one database: name them per database
        # so two source databases on one server (tests, local runs) never share a slot
        slot = slot or "aquaops_dms_" + re.sub(r"[^a-z0-9_]", "_", conn.info.dbname.lower())
        self.conn, self.store, self.folder, self.slot = conn, store, folder, slot
        self.tables = tables or list(PRIMARY_KEYS)
        self.types = self._column_types()

    def _column_types(self) -> dict[str, list[tuple[str, str]]]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = %s "
                        "ORDER BY table_name, ordinal_position", (SCHEMA,))
            out: dict[str, list[tuple[str, str]]] = {}
            for t, c, d in cur.fetchall():
                out.setdefault(t, []).append((c, d))
        self.conn.commit()
        return out

    def _schema(self, table: str) -> pa.Schema:
        return pa.schema([(OP, pa.string()), (COMMIT_TS, pa.timestamp("us", tz="UTC")), (CHANGE_SEQ, pa.string()),
                          (STREAM_POS, pa.string())] + [(c, arrow_type(d)) for c, d in self.types[table]])

    def _write(self, key: str, table: str, rows: list[dict[str, Any]]) -> None:
        sch = self._schema(table)
        tbl = pa.Table.from_pylist(rows, schema=sch)
        buf = io.BytesIO()
        pq.write_table(tbl, buf)
        self.store.put(key, buf.getvalue(), "application/vnd.apache.parquet")

    def create_slot(self) -> str:
        with self.conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_replication_slots WHERE slot_name = %s", (self.slot,))
            if cur.fetchone() is None:
                cur.execute("SELECT lsn FROM pg_create_logical_replication_slot(%s, 'test_decoding')", (self.slot,))
                lsn = cur.fetchone()[0]
            else:
                cur.execute("SELECT confirmed_flush_lsn FROM pg_replication_slots WHERE slot_name = %s", (self.slot,))
                lsn = cur.fetchone()[0]
        self.conn.commit()
        return str(lsn)

    def drop_slot(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = %s", (self.slot,))
        self.conn.commit()

    def full_load(self) -> dict[str, int]:
        start_lsn = self.create_slot()
        now = datetime.now(timezone.utc)
        counts = {}
        with self.conn.cursor() as cur:
            for t in self.tables:
                cols = [c for c, _ in self.types[t]]
                types = dict(self.types[t])
                cur.execute(f"SELECT {', '.join(cols)} FROM {SCHEMA}.{t} ORDER BY {', '.join(PRIMARY_KEYS[t])}")
                rows = []
                for r in cur.fetchall():
                    row = {OP: "I", COMMIT_TS: now, CHANGE_SEQ: None, STREAM_POS: None}
                    for c, v in zip(cols, r):
                        row[c] = canonical_json(v) if types[c] in JSON and v is not None else (
                            v.astimezone(timezone.utc) if isinstance(v, datetime) else v)
                    rows.append(row)
                self._write(f"{self.folder}/{SCHEMA}/{t}/LOAD00000001.parquet", t, rows)
                counts[t] = len(rows)
        self.conn.commit()
        counts["_slot_lsn"] = start_lsn  # type: ignore[assignment]
        return counts

    def poll(self, now: datetime | None = None) -> dict[str, Any]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT lsn::text, xid::text, data FROM pg_logical_slot_get_changes(%s, NULL, NULL, "
                        "'include-timestamp', '1', 'include-xids', '1', 'skip-empty-xacts', '1')", (self.slot,))
            msgs = cur.fetchall()
        self.conn.commit()
        now = now or datetime.now(timezone.utc)
        pending: list[tuple[str, str, str, dict]] = []
        by_table: dict[str, list[dict[str, Any]]] = {}
        stats = {"changes": 0, "transactions": 0}
        for lsn, _xid, data in msgs:
            if data.startswith("BEGIN"):
                pending = []
            elif data.startswith("COMMIT"):
                m = re.search(r"\(at (.+)\)", data)
                cts = datetime.fromisoformat(m.group(1).replace(" ", "T")).astimezone(timezone.utc) if m else now
                stats["transactions"] += 1
                for i, (clsn, table, op, cols) in enumerate(pending):
                    types = dict(self.types[table])
                    row: dict[str, Any] = {OP: op[0], COMMIT_TS: cts,
                                           CHANGE_SEQ: f"{cts:%Y%m%d%H%M%S}{lsn_int(clsn) % 10**16:016d}{i:05d}",
                                           STREAM_POS: clsn}
                    for c, _ in self.types[table]:
                        typ, raw = cols.get(c, (types[c], None))
                        row[c] = None if raw == "\0toast" else convert(types[c], raw)
                    by_table.setdefault(table, []).append(row)
                    stats["changes"] += 1
                pending = []
            else:
                p = parse_change(data)
                if p and p[0] == SCHEMA and p[1] in self.tables:
                    pending.append((lsn, p[1], p[2], p[3]))
        files = {}
        for table, rows in by_table.items():
            key = f"{self.folder}/{SCHEMA}/{table}/{now:%Y%m%d}/{now:%Y%m%d-%H%M%S%f}.parquet"
            self._write(key, table, rows)
            files[table] = {"key": key, "rows": len(rows)}
        stats["files"] = files
        return stats
