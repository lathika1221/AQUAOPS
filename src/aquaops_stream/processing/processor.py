"""Batch processor: validated, ordered, idempotent scoring of telemetry messages.

The processor is independent of Kafka and PostgreSQL so it can be unit-tested
directly. The consumer feeds it a polled batch; it returns every row and
message that must be written, and the new per-stream state. The consumer then

1. publishes DLQ messages (and waits for delivery),
2. writes all rows and the new state checkpoints in ONE database transaction,
3. publishes alerts,
4. commits the Kafka offsets,

and only then adopts the new state (``commit_state``). If anything fails before
step 2 commits, the in-memory state is discarded and reloaded from the database
checkpoint, and Kafka redelivers the batch. Delivery is therefore at-least-once
with an idempotent sink: redelivered events are recognised by their
deterministic ``event_id`` and are never applied to the detector twice.
"""
from __future__ import annotations

import base64
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Protocol

from aquaops_stream import p0
from aquaops_stream.contracts.telemetry import TelemetryEvent, ValidationError, decode_and_validate, iso, iso_us
from aquaops_stream.detection.model import DetectorModel
from aquaops_stream.detection.streaming import StreamingPhysicsDetector, StreamState
from aquaops_stream.incidents.manager import IncidentManager
from aquaops_stream.processing.features import features_for_events


@dataclass(frozen=True)
class Message:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes | None


@dataclass
class StreamContext:
    key: str
    detector: StreamingPhysicsDetector
    incidents: IncidentManager
    loaded_events_applied: int          # optimistic-concurrency check against the stored checkpoint
    exists_in_db: bool


class StateStore(Protocol):
    def load_checkpoint(self, pipeline: str, key: str) -> dict[str, Any] | None: ...
    def existing_event_ids(self, ids: list[str]) -> set[str]: ...


@dataclass
class Counters:
    consumed: int = 0
    processed: int = 0
    rejected: int = 0
    dlq: int = 0
    duplicates: int = 0
    late: int = 0
    gaps: int = 0
    scored: int = 0


@dataclass
class BatchResult:
    telemetry: list[dict[str, Any]] = field(default_factory=list)
    scores: list[dict[str, Any]] = field(default_factory=list)
    incidents: dict[str, dict[str, Any]] = field(default_factory=dict)       # incident_id -> latest row
    dq: list[dict[str, Any]] = field(default_factory=list)
    dlq: list[tuple[bytes | None, bytes]] = field(default_factory=list)       # (key, value)
    alerts: list[tuple[bytes, bytes]] = field(default_factory=list)
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    offsets: dict[tuple[str, int], int] = field(default_factory=dict)        # (topic, partition) -> next offset to read
    new_state: dict[str, StreamContext] = field(default_factory=dict)
    counters: Counters = field(default_factory=Counters)


def _h(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:32]


def dlq_envelope(m: Message, reason: str, detail: str, consumer_id: str, now: datetime) -> bytes:
    v = m.value or b""
    try:
        payload: Any = v.decode("utf-8")
        enc = "utf-8"
    except UnicodeDecodeError:
        payload, enc = base64.b64encode(v).decode(), "base64"
    env = {"dlq_schema_version": "1.0", "dlq_id": _h("dlq", m.topic, m.partition, m.offset), "reason": reason,
           "detail": detail[:500], "source_topic": m.topic, "source_partition": m.partition, "source_offset": m.offset,
           "source_key": m.key.decode("utf-8", "replace") if m.key else None, "received_at": iso_us(now),
           "consumer_id": consumer_id, "payload_encoding": enc, "payload": payload}
    return json.dumps(env, separators=(",", ":")).encode()


class Processor:
    def __init__(self, models: Mapping[tuple[str, str], DetectorModel], store: StateStore, pipeline: str, consumer_id: str,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.models = dict(models)
        self.store = store
        self.pipeline = pipeline
        self.consumer_id = consumer_id
        self.clock = clock
        self.fac = p0.facility()
        self.cache: dict[str, StreamContext] = {}

    # ------------------------------------------------------------------ state
    def _context(self, ev: TelemetryEvent, working: dict[str, StreamContext]) -> StreamContext:
        key = ev.key
        if key in working:
            return working[key]
        model = self.models[(ev.raw["site"], ev.raw["cooling_mode"])]
        base = self.cache.get(key)
        if base is None:
            cp = self.store.load_checkpoint(self.pipeline, key)
            if cp is None:
                ctx = StreamContext(key, StreamingPhysicsDetector(model), IncidentManager(key, ev.raw["facility_id"], ev.raw["site"],
                                                                                         ev.raw["cooling_mode"]), 0, False)
            else:
                if cp["model_sha256"] != model.model_sha256:
                    raise RuntimeError(f"checkpoint for {key} was produced by model {cp['model_sha256'][:12]}, loaded model is "
                                       f"{model.model_sha256[:12]}; models are immutable during a replay. Reset the pipeline "
                                       "state (scripts/reset_state.sh) to evaluate a new model.")
                ctx = StreamContext(key, StreamingPhysicsDetector(model, StreamState.from_json(cp["detector_state"])),
                                    IncidentManager(key, ev.raw["facility_id"], ev.raw["site"], ev.raw["cooling_mode"], cp["incident_state"]),
                                    int(cp["events_applied"]), True)
            self.cache[key] = ctx
            base = ctx
        # work on a copy so a failed transaction leaves the committed state untouched
        copy = StreamContext(key, StreamingPhysicsDetector(model, StreamState.from_json(base.detector.state.to_json())),
                             IncidentManager(key, base.incidents.facility_id, base.incidents.site, base.incidents.mode,
                                             json.loads(json.dumps(base.incidents.to_json()))),
                             base.loaded_events_applied, base.exists_in_db)
        working[key] = copy
        return copy

    def commit_state(self, result: BatchResult) -> None:
        for key, ctx in result.new_state.items():
            ctx.loaded_events_applied = ctx.detector.state.events_applied
            ctx.exists_in_db = True
            self.cache[key] = ctx

    def drop_state(self, keys: Iterable[str] | None = None) -> None:
        """Forget cached state (after a failed transaction or a partition revocation); it reloads from the DB."""
        if keys is None:
            self.cache.clear()
        else:
            for k in keys:
                self.cache.pop(k, None)

    # ------------------------------------------------------------------ batch
    def _dq(self, res: BatchResult, m: Message, category: str, reason: str, detail: str, ev: TelemetryEvent | None,
            to_dlq: bool, now: datetime) -> None:
        res.dq.append({"dq_id": _h(category, reason, m.topic, m.partition, m.offset), "observed_at": now,
                       "event_time": ev.event_time if ev else None, "facility_id": ev.raw["facility_id"] if ev else None,
                       "cooling_mode": ev.raw["cooling_mode"] if ev else None, "event_id": ev.event_id if ev else None,
                       "category": category, "reason": reason, "detail": detail[:500], "kafka_topic": m.topic,
                       "kafka_partition": m.partition, "kafka_offset": m.offset, "sent_to_dlq": to_dlq})

    def _reject(self, res: BatchResult, m: Message, reason: str, detail: str, now: datetime) -> None:
        res.counters.rejected += 1
        res.counters.dlq += 1
        res.dlq.append((m.key, dlq_envelope(m, reason, detail, self.consumer_id, now)))
        self._dq(res, m, "rejected", reason, detail, None, True, now)

    def process(self, messages: list[Message]) -> BatchResult:
        now = self.clock()
        res = BatchResult()
        working: dict[str, StreamContext] = {}
        valid: list[tuple[Message, TelemetryEvent]] = []
        for m in messages:
            res.counters.consumed += 1
            tp = (m.topic, m.partition)
            res.offsets[tp] = max(res.offsets.get(tp, -1), m.offset + 1)
            try:
                ev = decode_and_validate(m.value, now)
            except ValidationError as e:
                self._reject(res, m, e.reason, e.detail, now)
                continue
            if (ev.raw["site"], ev.raw["cooling_mode"]) not in self.models:
                self._reject(res, m, "no_model", f"no detector model for {ev.raw['site']}/{ev.raw['cooling_mode']}", now)
                continue
            if m.key is not None and m.key.decode("utf-8", "replace") != ev.key:
                self._reject(res, m, "partition_key_mismatch", f"message key {m.key[:80]!r} != {ev.key}", now)
                continue
            valid.append((m, ev))
        known = self.store.existing_event_ids([ev.event_id for _, ev in valid]) if valid else set()
        seen: set[str] = set()
        fresh: list[tuple[Message, TelemetryEvent]] = []
        for m, ev in valid:
            if ev.event_id in known or ev.event_id in seen:
                res.counters.duplicates += 1
                self._dq(res, m, "duplicate", "event_id_already_processed", "redelivered or replayed event; not re-applied", ev, False, now)
                continue
            seen.add(ev.event_id)
            fresh.append((m, ev))
        # pointwise physics features for the whole batch, grouped by cooling mode (P0 nominal model)
        by_mode: dict[str, list[int]] = defaultdict(list)
        for i, (_, ev) in enumerate(fresh):
            by_mode[ev.raw["cooling_mode"]].append(i)
        feats: dict[int, dict[str, float]] = {}
        for mode, idx in by_mode.items():
            f = features_for_events([fresh[i][1].raw for i in idx], mode, self.fac)
            for j, i in enumerate(idx):
                feats[i] = {k: float(v[j]) for k, v in f.items()}
        last_offset: dict[str, tuple[int, int]] = {}
        for i, (m, ev) in enumerate(fresh):
            ctx = self._context(ev, working)
            model = ctx.detector.model
            arrival = ctx.detector.classify_arrival(ev.event_time)
            res.telemetry.append({**ev.raw, "event_time": ev.event_time, "ingestion_time": ev.ingestion_time,
                                  "arrival_status": arrival, "kafka_partition": m.partition, "kafka_offset": m.offset})
            last_offset[ctx.key] = (m.partition, m.offset)
            res.counters.processed += 1
            if arrival == "late":
                res.counters.late += 1
                detail = f"event hour {iso(ev.event_time)} is not after the last scored hour {iso(ctx.detector.state.last_time)}"
                self._dq(res, m, "late", "out_of_order_or_late", detail, ev, False, now)
                rows, alerts = ctx.incidents.on_data_quality(ev.event_time, "late", "out_of_order_or_late", detail)
                self._collect(res, rows, alerts)
                continue
            fx = feats[i]
            r = ctx.detector.apply(ev.event_time, ev.event_id, fx["r_water_kg_h"], fx["e_hat_kg_h"], fx["r_valve_kg_h"], fx["r_cond"])
            dq_status = "ok"
            if r.gap_filled_h:
                res.counters.gaps += 1
                dq_status = "gap_before"
                detail = f"{r.gap_filled_h} h missing before {iso(ev.event_time)}"
                self._dq(res, m, "gap", "missing_hours", detail, ev, False, now)
                rows, alerts = ctx.incidents.on_data_quality(ev.event_time, "gap", "missing_hours", detail)
                self._collect(res, rows, alerts)
            elif not r.warmup_complete:
                dq_status = "partial_warmup"
            res.counters.scored += 1
            res.scores.append({
                "event_id": ev.event_id, "event_time": ev.event_time, "detector_version": model.detector_version,
                "facility_id": ev.raw["facility_id"], "site": ev.raw["site"], "cooling_mode": ev.raw["cooling_mode"],
                "anomaly_score": r.score if r.score == r.score else None, "calibrated_threshold": model.threshold,
                "anomaly_status": r.status, "alarm": r.alarm, "warmup_complete": r.warmup_complete, "dominant_residual": r.dominant,
                "residuals": r.residuals(), "e_hat_kg_h": fx["e_hat_kg_h"], "d_hat_kg_h": fx["d_hat_kg_h"],
                "data_quality_status": dq_status, "score_time": now, "synthetic": True})
            rows, alerts = ctx.incidents.on_score(ev.raw, ev.event_time, r, model.threshold, model.detector_version,
                                                  fx["e_hat_kg_h"], fx["d_hat_kg_h"], model.persistence)
            self._collect(res, rows, alerts)
        for key, ctx in working.items():
            st = ctx.detector.state
            part, off = last_offset.get(key, (None, None))
            res.checkpoints.append({
                "pipeline": self.pipeline, "stream_key": key, "detector_version": ctx.detector.model.detector_version,
                "model_sha256": ctx.detector.model.model_sha256, "last_event_time": st.last_time, "last_event_id": st.last_event_id,
                "events_applied": st.events_applied, "kafka_partition": part, "kafka_offset": off,
                "detector_state": st.to_json(), "incident_state": ctx.incidents.to_json(),
                "expected_events_applied": ctx.loaded_events_applied, "exists": ctx.exists_in_db})
        res.new_state = working
        return res

    @staticmethod
    def _collect(res: BatchResult, rows: list[dict[str, Any]], alerts: list[dict[str, Any]]) -> None:
        for r in rows:
            res.incidents[r["incident_id"]] = r
        for a in alerts:
            res.alerts.append((a["incident_id"].encode(), json.dumps(a, separators=(",", ":")).encode()))

