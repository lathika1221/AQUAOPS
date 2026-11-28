"""PostgreSQL / TimescaleDB repository for the streaming pipeline.

``write_batch`` is the transaction boundary: telemetry, scores, incidents,
data-quality rows and detector checkpoints commit together or not at all.
All inserts are idempotent (``ON CONFLICT DO NOTHING`` on deterministic keys),
so a redelivered batch cannot create duplicate logical records.
"""
from __future__ import annotations

import time
from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

from aquaops_stream.contracts.telemetry import FIELDS

TELEMETRY_COLS = [f.name for f in FIELDS if f.name not in ("event_time_utc", "ingestion_time_utc")] + [
    "event_time", "ingestion_time", "arrival_status", "kafka_partition", "kafka_offset"]
SCORE_COLS = ["event_id", "event_time", "detector_version", "facility_id", "site", "cooling_mode", "anomaly_score",
              "calibrated_threshold", "anomaly_status", "alarm", "warmup_complete", "dominant_residual", "residuals",
              "e_hat_kg_h", "d_hat_kg_h", "data_quality_status", "score_time", "synthetic"]
DQ_COLS = ["dq_id", "observed_at", "event_time", "facility_id", "cooling_mode", "event_id", "category", "reason", "detail",
           "kafka_topic", "kafka_partition", "kafka_offset", "sent_to_dlq"]
INCIDENT_COLS = ["incident_id", "facility_id", "site", "cooling_mode", "category", "title", "severity", "status", "first_observed",
                 "last_observed", "cleared_at", "hours_active", "peak_score", "detector_version", "evidence", "recommendations"]


class StaleStateError(RuntimeError):
    """The stored checkpoint moved on since this consumer loaded it (e.g. a partition was reassigned)."""


def _ins(table: str, cols: list[str], conflict: str = "DO NOTHING") -> str:
    return (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
            f"ON CONFLICT {conflict}")


def _json(v: Any) -> Any:
    return Jsonb(v) if isinstance(v, (dict, list)) else v


class Repository:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    # ------------------------------------------------------------------ reads used by the processor
    def load_checkpoint(self, pipeline: str, key: str) -> dict[str, Any] | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT model_sha256, events_applied, detector_state, incident_state, revision FROM pipeline_checkpoints "
                        "WHERE pipeline = %s AND stream_key = %s", (pipeline, key))
            row = cur.fetchone()
        self.conn.commit()
        if row is None:
            return None
        return {"model_sha256": row[0], "events_applied": row[1], "detector_state": row[2], "incident_state": row[3],
                "revision": int(row[4])}

    def existing_event_ids(self, ids: list[str]) -> set[str]:
        if not ids:
            return set()
        with self.conn.cursor() as cur:
            cur.execute("SELECT event_id FROM telemetry_events WHERE event_id = ANY(%s)", (list(set(ids)),))
            out = {r[0] for r in cur.fetchall()}
        self.conn.commit()
        return out

    # ------------------------------------------------------------------ the batch transaction
    def write_batch(self, telemetry: list[dict[str, Any]], scores: list[dict[str, Any]], incidents: Iterable[dict[str, Any]],
                    dq: list[dict[str, Any]], checkpoints: list[dict[str, Any]]) -> dict[str, float]:
        t0 = time.perf_counter()
        stats: dict[str, float] = {}
        with self.conn.transaction(), self.conn.cursor() as cur:
            # optimistic concurrency: lock our checkpoint rows and make sure nobody wrote them since we loaded them.
            # revision changes on every checkpoint write (also late-only batches, where events_applied does not move).
            for cp in checkpoints:
                if cp["exists"]:
                    cur.execute("SELECT revision FROM pipeline_checkpoints WHERE pipeline=%s AND stream_key=%s FOR UPDATE",
                                (cp["pipeline"], cp["stream_key"]))
                    row = cur.fetchone()
                    if row is None or int(row[0]) != int(cp["expected_revision"]):
                        raise StaleStateError(f"checkpoint for {cp['stream_key']} changed concurrently")
            if telemetry:
                cur.executemany(_ins("telemetry_events", TELEMETRY_COLS, "(event_id, event_time) DO NOTHING"),
                                [[r.get(c) for c in TELEMETRY_COLS] for r in telemetry])
            if scores:
                cur.executemany(_ins("anomaly_scores", SCORE_COLS, "(event_id, detector_version, event_time) DO NOTHING"),
                                [[_json(r[c]) for c in SCORE_COLS] for r in scores])
            inc = list(incidents)
            if inc:
                upd = ", ".join(f"{c} = EXCLUDED.{c}" for c in INCIDENT_COLS if c not in ("incident_id", "status", "first_observed"))
                cur.executemany(
                    _ins("anomaly_incidents", INCIDENT_COLS, f"(incident_id) DO UPDATE SET {upd}, updated_at = now(), "
                         "status = CASE WHEN anomaly_incidents.status IN ('acknowledged','closed') THEN anomaly_incidents.status "
                         "ELSE EXCLUDED.status END"),
                    [[_json(r[c]) for c in INCIDENT_COLS] for r in inc])
            if dq:
                cur.executemany(_ins("data_quality_events", DQ_COLS, "(dq_id) DO NOTHING"), [[r[c] for c in DQ_COLS] for r in dq])
            for cp in checkpoints:
                vals = (cp["pipeline"], cp["stream_key"], cp["detector_version"], cp["model_sha256"], cp["last_event_time"],
                        cp["last_event_id"], cp["events_applied"], cp["kafka_partition"], cp["kafka_offset"],
                        Jsonb(cp["detector_state"]), Jsonb(cp["incident_state"]), int(cp["expected_revision"]) + 1)
                if cp["exists"]:
                    cur.execute("UPDATE pipeline_checkpoints SET detector_version=%s, model_sha256=%s, last_event_time=%s, "
                                "last_event_id=%s, events_applied=%s, kafka_partition=COALESCE(%s, kafka_partition), "
                                "kafka_offset=COALESCE(%s, kafka_offset), detector_state=%s, incident_state=%s, revision=%s, updated_at=now() "
                                "WHERE pipeline=%s AND stream_key=%s", vals[2:] + vals[:2])
                else:
                    cur.execute("INSERT INTO pipeline_checkpoints (pipeline, stream_key, detector_version, model_sha256, last_event_time, "
                                "last_event_id, events_applied, kafka_partition, kafka_offset, detector_state, incident_state, revision) "
                                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (pipeline, stream_key) DO NOTHING", vals)
                    if cur.rowcount == 0:
                        raise StaleStateError(f"checkpoint for {cp['stream_key']} was created concurrently")
        stats["db_ms"] = (time.perf_counter() - t0) * 1000.0
        return stats

    # ------------------------------------------------------------------ health and replay bookkeeping
    def write_health(self, row: dict[str, Any]) -> None:
        cols = list(row)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(f"INSERT INTO consumer_health ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
                        [_json(row[c]) for c in cols])

    def start_replay(self, row: dict[str, Any]) -> None:
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("INSERT INTO replay_runs (replay_id, started_at, status, parameters, streams, events_planned) "
                        "VALUES (%s, %s, 'running', %s, %s, %s) ON CONFLICT (replay_id) DO UPDATE SET started_at = EXCLUDED.started_at, "
                        "status = 'running', parameters = EXCLUDED.parameters, streams = EXCLUDED.streams, "
                        "events_planned = EXCLUDED.events_planned, finished_at = NULL",
                        (row["replay_id"], row["started_at"], Jsonb(row["parameters"]), Jsonb(row["streams"]), row["events_planned"]))

    def update_replay(self, replay_id: str, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = %s" for k in fields)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(f"UPDATE replay_runs SET {sets} WHERE replay_id = %s", [*map(_json, fields.values()), replay_id])

    def reset_pipeline_state(self, pipeline: str) -> int:
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("DELETE FROM pipeline_checkpoints WHERE pipeline = %s", (pipeline,))
            return cur.rowcount


