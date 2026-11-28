"""In-process consumer metrics, reported to the consumer_health table."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from aquaops_stream.processing.processor import BatchResult


class ConsumerMetrics:
    def __init__(self, consumer_id: str, pipeline: str):
        self.consumer_id, self.pipeline = consumer_id, pipeline
        self.started_at = datetime.now(timezone.utc)
        self.status = "running"
        self.consumed = self.processed = self.rejected = self.dlq = self.duplicates = self.late = 0
        self.db_failures = self.batches = self.alert_publish_failures = 0
        self.restarts_detected = 0
        self.last_batch_size: int | None = None
        self.last_db_ms: float | None = None
        self.db_ms_window: deque = deque(maxlen=500)
        self._window: deque = deque(maxlen=60)           # (monotonic time, processed so far)

    def add(self, r: BatchResult) -> None:
        c = r.counters
        self.consumed += c.consumed
        self.processed += c.processed
        self.rejected += c.rejected
        self.dlq += c.dlq
        self.duplicates += c.duplicates
        self.late += c.late
        self.batches += 1
        self.last_batch_size = c.consumed
        self._window.append((time.monotonic(), self.consumed))

    def db_ms(self, ms: float) -> None:
        self.last_db_ms = ms
        self.db_ms_window.append(ms)

    def throughput(self) -> float | None:
        if len(self._window) < 2:
            return None
        (t0, n0), (t1, n1) = self._window[0], self._window[-1]
        return (n1 - n0) / (t1 - t0) if t1 > t0 else None

    def health_row(self, lag: int | None, lag_by_partition: dict[str, int]) -> dict[str, Any]:
        return {"consumer_id": self.consumer_id, "pipeline": self.pipeline, "reported_at": datetime.now(timezone.utc),
                "started_at": self.started_at, "status": self.status, "events_consumed": self.consumed,
                "events_processed": self.processed, "events_rejected": self.rejected, "events_dlq": self.dlq,
                "duplicates": self.duplicates, "late_events": self.late, "db_write_failures": self.db_failures,
                "batches_committed": self.batches, "last_batch_size": self.last_batch_size, "last_batch_db_ms": self.last_db_ms,
                "throughput_eps": self.throughput(), "consumer_lag": lag, "lag_by_partition": lag_by_partition,
                "restarts_detected": self.restarts_detected, **self.db_percentiles()}

    def db_percentiles(self) -> dict[str, float | None]:
        if not self.db_ms_window:
            return {"db_ms_p50": None, "db_ms_p95": None, "db_ms_max": None}
        a = sorted(self.db_ms_window)
        return {"db_ms_p50": a[len(a) // 2], "db_ms_p95": a[min(len(a) - 1, int(0.95 * len(a)))], "db_ms_max": a[-1]}
