"""Streaming consumer: Redpanda -> validation -> stateful P0 detector -> TimescaleDB.

    python -m aquaops_stream.consumer

Delivery semantics: AT-LEAST-ONCE consumption with an IDEMPOTENT database sink.
Per polled batch:

1. validate every message; invalid ones are published to the DLQ topic
   (wait for broker acknowledgement);
2. write telemetry, scores, incidents, data-quality rows and the detector/incident
   checkpoints in ONE transaction (bounded retries with exponential backoff);
3. publish incident alerts (best effort; the incident table is the system of record);
4. commit Kafka offsets synchronously - only after step 2 committed.

A crash before step 2 commits loses nothing (Kafka redelivers, state reloads from
the last checkpoint). A crash between 2 and 4 causes redelivery of events that are
already stored; they are recognised by event_id and not applied twice. This is not
exactly-once end-to-end: DLQ and alert messages can be published more than once.

The platform never actuates equipment: nothing here writes to any control system.
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import psycopg
from confluent_kafka import OFFSET_INVALID, Consumer, KafkaError, KafkaException, TopicPartition

from aquaops_stream.detection.model import load_all
from aquaops_stream.monitoring.metrics import ConsumerMetrics
from aquaops_stream.processing.processor import BatchResult, Message, Processor
from aquaops_stream.producer.kafka import ensure_topics, make_producer, produce_and_wait
from aquaops_stream.settings import DbSettings, KafkaSettings, env
from aquaops_stream.storage.db import TRANSIENT, connect, with_retry
from aquaops_stream.storage.repository import Repository, StaleStateError

log = logging.getLogger("aquaops.consumer")
EXIT_DB_UNAVAILABLE = 75
HEARTBEAT = Path(os.environ.get("AQUAOPS_HEARTBEAT_FILE", "/tmp/aquaops_consumer_heartbeat"))


class DatabaseUnavailable(RuntimeError):
    pass


class ReconnectingRepository:
    """Repository facade that reconnects after a lost connection (used inside with_retry)."""

    def __init__(self, settings: DbSettings):
        self.settings = settings
        self._repo: Repository | None = None

    @property
    def repo(self) -> Repository:
        if self._repo is None or self._repo.conn.closed or self._repo.conn.broken:
            self._repo = Repository(connect(self.settings))
        return self._repo

    def reset(self) -> None:
        if self._repo is not None:
            try:
                self._repo.conn.close()
            except Exception:  # noqa: BLE001
                pass
        self._repo = None

    def load_checkpoint(self, pipeline: str, key: str) -> dict[str, Any] | None:
        return self._call(lambda: self.repo.load_checkpoint(pipeline, key))

    def existing_event_ids(self, ids: list[str]) -> set[str]:
        return self._call(lambda: self.repo.existing_event_ids(ids))

    def _call(self, fn: Callable[[], Any]) -> Any:
        def attempt() -> Any:
            try:
                return fn()
            except TRANSIENT:
                self.reset()
                raise
        return with_retry(attempt, attempts=int(env("AQUAOPS_DB_RETRIES", "6")), base_s=0.5, cap_s=10.0)


class StreamConsumer:
    def __init__(self, pipeline: str | None = None, consumer_id: str | None = None, batch_size: int | None = None,
                 hooks: dict[str, Callable[[int], None]] | None = None, kafka: KafkaSettings | None = None,
                 db: DbSettings | None = None):
        self.pipeline = pipeline or env("AQUAOPS_CONSUMER_GROUP", "aquaops-stream-v1")
        self.consumer_id = consumer_id or f"{socket.gethostname()}-{os.getpid()}"
        self.batch_size = batch_size or int(env("AQUAOPS_BATCH_SIZE", "500"))
        self.hooks = hooks or {}
        self.ks = kafka or KafkaSettings.from_env()
        self.db = ReconnectingRepository(db or DbSettings.from_env("app"))
        self.models = load_all()
        self.processor = Processor(self.models, self.db, self.pipeline, self.consumer_id)
        self.metrics = ConsumerMetrics(self.consumer_id, self.pipeline)
        self.stopping = False
        self.batches = 0
        self.consumer: Consumer | None = None
        self.producer = None
        crash = os.environ.get("AQUAOPS_FAULT_INJECT", "")          # test-only, e.g. "crash_after_db_commit:3"
        if crash:
            point, _, n = crash.partition(":")
            point = point.removeprefix("crash_")
            if point not in ("before_db_commit", "after_db_commit", "after_offset_commit"):
                raise ValueError(f"unknown fault injection point {point}")
            log.warning("TEST FAULT INJECTION ACTIVE: process exits at %s of batch %s", point, n or 1)
            self.hooks.setdefault(point, lambda b, n=int(n or 1): os._exit(137) if b >= n else None)

    # ------------------------------------------------------------------ kafka plumbing
    def _on_revoke(self, consumer: Consumer, parts: list[TopicPartition]) -> None:
        log.info("partitions revoked: %s; dropping cached detector state", [p.partition for p in parts])
        self.processor.drop_state()

    def _on_assign(self, consumer: Consumer, parts: list[TopicPartition]) -> None:
        log.info("partitions assigned: %s", [p.partition for p in parts])

    def open(self) -> None:
        ensure_topics(self.ks)
        self.consumer = Consumer({
            "bootstrap.servers": self.ks.bootstrap, "group.id": self.pipeline, "client.id": self.consumer_id,
            "enable.auto.commit": False, "enable.auto.offset.store": False, "auto.offset.reset": "earliest",
            "isolation.level": "read_committed", "max.poll.interval.ms": 300000, "session.timeout.ms": 30000,
            "partition.assignment.strategy": "range",
        })
        self.consumer.subscribe([self.ks.topic_raw], on_assign=self._on_assign, on_revoke=self._on_revoke)
        self.producer = make_producer(self.ks, f"{self.consumer_id}-side")
        self.metrics.restarts_detected = self._previous_starts()

    def _previous_starts(self) -> int:
        try:
            with self.db.repo.conn.cursor() as cur:
                cur.execute("SELECT count(DISTINCT (consumer_id, started_at)) FROM consumer_health WHERE pipeline = %s", (self.pipeline,))
                n = int(cur.fetchone()[0])
            self.db.repo.conn.commit()
            return n
        except psycopg.Error:
            self.db.reset()
            return 0

    def close(self) -> None:
        if self.consumer is not None:
            self.consumer.close()
            self.consumer = None
        if self.producer is not None:
            self.producer.flush(10)
        self.db.reset()

    def _hook(self, name: str) -> None:
        fn = self.hooks.get(name)
        if fn:
            fn(self.batches + 1)

    def _rewind(self, first_offsets: dict[tuple[str, int], int]) -> None:
        assert self.consumer is not None
        for (topic, part), off in first_offsets.items():
            try:
                self.consumer.seek(TopicPartition(topic, part, off))
            except KafkaException as e:
                log.warning("seek failed for %s[%d]: %s", topic, part, e)

    # ------------------------------------------------------------------ one batch
    def poll_batch(self, timeout: float = 1.0) -> list[Message]:
        assert self.consumer is not None
        msgs = self.consumer.consume(num_messages=self.batch_size, timeout=timeout)
        out = []
        for m in msgs:
            err = m.error()
            if err is not None:
                if err.code() != KafkaError._PARTITION_EOF:
                    log.warning("consumer error: %s", err)
                continue
            out.append(Message(m.topic(), m.partition(), m.offset(), m.key(), m.value()))
        return out

    def handle(self, msgs: list[Message]) -> BatchResult | None:
        """Process, persist and acknowledge one batch. Returns the result, or None after a rewind."""
        assert self.consumer is not None and self.producer is not None
        first: dict[tuple[str, int], int] = {}
        for m in msgs:
            first.setdefault((m.topic, m.partition), m.offset)
        try:
            res = self.processor.process(msgs)
            if res.dlq:
                produce_and_wait(self.producer, self.ks.topic_dlq, res.dlq)
            self._hook("before_db_commit")
            t0 = time.perf_counter()
            stats = self._write(res)
            self.metrics.db_ms(stats.get("db_ms", (time.perf_counter() - t0) * 1000.0))
            self._hook("after_db_commit")
        except StaleStateError as e:
            log.warning("%s; reloading state and reprocessing batch", e)
            self.processor.drop_state()
            self._rewind(first)
            return None
        except (DatabaseUnavailable, *TRANSIENT) as e:
            self.metrics.db_failures += 1
            self.processor.drop_state()
            self._rewind(first)
            raise DatabaseUnavailable(str(e)) from e
        except KafkaException as e:
            log.error("DLQ publish failed (%s); batch will be retried", e)
            self.processor.drop_state()
            self._rewind(first)
            return None
        if res.alerts:
            try:
                produce_and_wait(self.producer, self.ks.topic_alerts, res.alerts, timeout_s=20)
            except KafkaException as e:
                self.metrics.alert_publish_failures += 1
                log.error("alert publish failed after DB commit (incidents are stored): %s", e)
        offsets = [TopicPartition(t, p, o) for (t, p), o in res.offsets.items()]
        self.consumer.commit(offsets=offsets, asynchronous=False)
        self._hook("after_offset_commit")
        self.processor.commit_state(res)
        self.batches += 1
        self.metrics.add(res)
        return res

    def _write(self, res: BatchResult) -> dict[str, float]:
        def attempt() -> dict[str, float]:
            try:
                return self.db.repo.write_batch(res.telemetry, res.scores, res.incidents.values(), res.dq, res.checkpoints)
            except TRANSIENT:
                self.db.reset()
                raise

        def failed(i: int, e: BaseException) -> None:
            self.metrics.db_failures += 1
            self.metrics.status = "db_unavailable"

        out = with_retry(attempt, attempts=int(env("AQUAOPS_DB_RETRIES", "6")), base_s=0.5, cap_s=10.0, on_failure=failed)
        self.metrics.status = "running"
        return out

    # ------------------------------------------------------------------ health
    def lag(self) -> tuple[int | None, dict[str, int]]:
        assert self.consumer is not None
        try:
            parts = self.consumer.assignment()
            if not parts:
                return None, {}
            committed = self.consumer.committed(parts, timeout=5)
            total, by = 0, {}
            for tp in committed:
                lo, hi = self.consumer.get_watermark_offsets(tp, timeout=5, cached=False)
                pos = tp.offset if tp.offset not in (OFFSET_INVALID,) and tp.offset >= 0 else lo
                by[str(tp.partition)] = max(hi - pos, 0)
                total += by[str(tp.partition)]
            return total, by
        except KafkaException as e:
            log.warning("lag query failed: %s", e)
            return None, {}

    def report_health(self) -> None:
        total, by = self.lag()
        row = self.metrics.health_row(total, by)
        try:
            self.db.repo.write_health(row)
        except psycopg.Error as e:
            self.db.reset()
            log.warning("could not write health row: %s", type(e).__name__)
        log.info("health: processed=%d rejected=%d dup=%d late=%d lag=%s eps=%.0f", row["events_processed"], row["events_rejected"],
                 row["duplicates"], row["late_events"], total, row["throughput_eps"] or 0)

    # ------------------------------------------------------------------ main loop
    def run(self, max_idle_s: float | None = None, health_every_s: float = 5.0) -> None:
        self.open()
        idle_since = time.monotonic()
        last_health = 0.0
        db_down_rounds = 0
        try:
            while not self.stopping:
                HEARTBEAT.write_text(datetime.now(timezone.utc).isoformat())
                msgs = self.poll_batch()
                if msgs:
                    try:
                        self.handle(msgs)
                        db_down_rounds = 0
                    except DatabaseUnavailable as e:
                        db_down_rounds += 1
                        log.error("database unavailable after bounded retries (%d rounds): %s", db_down_rounds, e)
                        if db_down_rounds >= int(env("AQUAOPS_DB_MAX_ROUNDS", "3")):
                            log.error("exiting with status %d; offsets were not committed, nothing is lost", EXIT_DB_UNAVAILABLE)
                            raise SystemExit(EXIT_DB_UNAVAILABLE) from e
                        time.sleep(5.0)
                    idle_since = time.monotonic()
                elif max_idle_s is not None and time.monotonic() - idle_since > max_idle_s:
                    break
                if time.monotonic() - last_health > health_every_s:
                    self.report_health()
                    last_health = time.monotonic()
        finally:
            self.metrics.status = "stopping"
            try:
                self.report_health()
            except Exception:  # noqa: BLE001
                pass
            self.close()


def main() -> None:
    logging.basicConfig(level=os.environ.get("AQUAOPS_LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    c = StreamConsumer()
    signal.signal(signal.SIGTERM, lambda *_: setattr(c, "stopping", True))
    idle = os.environ.get("AQUAOPS_EXIT_WHEN_IDLE_S")
    log.info("consumer %s starting (group %s, database %s)", c.consumer_id, c.pipeline, c.db.settings.redacted())
    c.run(max_idle_s=float(idle) if idle else None)
    sys.exit(0)
