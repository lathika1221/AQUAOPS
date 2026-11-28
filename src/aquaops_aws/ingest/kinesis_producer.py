"""Deterministic replay of P1 telemetry into Kinesis Data Streams.

    python -m aquaops_aws.ingest.kinesis_producer --site all --mode all --dataset fault-injected \
        --start 2024-01-01 --end 2024-01-07 --speed 0

The events are exactly the P1 contract events (``aquaops_stream.replay.datasets.row_events``),
interleaved in event-time order like the P1 Redpanda replay. The Kinesis partition key is the
P1 Kafka key ``facility_id|cooling_mode``, so one stream (facility + cooling system) always maps
to one shard and keeps its order there.

Ordering under retries: ``PutRecords`` can partially fail, and a re-sent record would land
*behind* later records of the same key that succeeded. To keep per-key order, every
``PutRecords`` call carries at most ONE record per partition key, and a failed record is
re-sent before any later record of its key is attempted. Because replays are interleaved
by event hour, a call naturally holds the 12 streams' events of one hour.

Duplicates: an SDK-level retry after a timeout can write a record twice. The consumer
recognises the copy by the deterministic ``event_id`` (``aquaops_aws.state.dynamo``).
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator

from aquaops_stream.contracts.telemetry import encode, iso_us, stream_key

log = logging.getLogger("aquaops.kinesis_producer")

MAX_RECORDS_PER_CALL = 500
MAX_BYTES_PER_CALL = 5 * 1024 * 1024
RETRYABLE = {"ProvisionedThroughputExceededException", "InternalFailure", "ServiceUnavailable", "KMSThrottlingException"}


@dataclass
class ProducerMetrics:
    records_offered: int = 0
    records_delivered: int = 0
    records_failed_permanently: int = 0
    put_calls: int = 0
    retry_attempts: int = 0
    error_codes: Counter = field(default_factory=Counter)
    per_shard: Counter = field(default_factory=Counter)
    call_latency_ms: list[float] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None

    def summary(self) -> dict[str, Any]:
        dur = (self.finished or time.monotonic()) - self.started
        lat = sorted(self.call_latency_ms)
        q = (lambda p: round(lat[min(len(lat) - 1, int(p * len(lat)))], 2) if lat else None)
        return {"records_offered": self.records_offered, "records_delivered": self.records_delivered,
                "records_failed_permanently": self.records_failed_permanently, "put_calls": self.put_calls,
                "retry_attempts": self.retry_attempts, "error_codes": dict(self.error_codes), "per_shard": dict(self.per_shard),
                "duration_s": round(dur, 3), "throughput_records_per_s": round(self.records_delivered / dur, 1) if dur > 0 else None,
                "put_latency_ms_p50": q(0.50), "put_latency_ms_p95": q(0.95), "put_latency_ms_max": lat[-1] if lat else None}


@dataclass
class _Pending:
    key: str
    data: bytes
    attempts: int = 0


class KinesisReplayProducer:
    """Publishes encoded events with per-key ordering, bounded retries and full delivery accounting."""

    def __init__(self, client: Any, stream_name: str, max_attempts: int = 8, base_backoff_s: float = 0.1,
                 max_backoff_s: float = 5.0, sleep: Callable[[float], None] = time.sleep, seed: int = 0):
        self.client, self.stream = client, stream_name
        self.max_attempts, self.base, self.cap = max_attempts, base_backoff_s, max_backoff_s
        self.sleep = sleep
        self.rng = random.Random(seed)          # jitter only; never affects record content or order
        self.metrics = ProducerMetrics()
        self.sequence: dict[str, str] = {}      # partition key -> last acknowledged sequence number

    def _backoff(self, attempt: int) -> float:
        return min(self.cap, self.base * 2 ** (attempt - 1)) * (0.5 + 0.5 * self.rng.random())

    def _next_call(self, retry: deque[_Pending], queue: deque[_Pending]) -> list[_Pending]:
        call: list[_Pending] = []
        keys: set[str] = set()
        size = 0
        # retries first: their keys are blocked for everything else in this call
        for src in (retry, queue):
            held: deque[_Pending] = deque()
            while src and len(call) < MAX_RECORDS_PER_CALL:
                p = src.popleft()
                n = len(p.data) + len(p.key.encode())
                if p.key in keys or size + n > MAX_BYTES_PER_CALL:
                    held.append(p)
                    if src is queue:          # keep queue order: stop at the first blocked record
                        break
                    continue
                call.append(p)
                keys.add(p.key)
                size += n
            src.extendleft(reversed(held))
            if src is retry and retry:        # blocked keys from retries also block their later queue records
                keys |= {p.key for p in retry}
        return call

    def publish(self, records: Iterable[tuple[str, bytes]]) -> ProducerMetrics:
        queue: deque[_Pending] = deque(_Pending(k, d) for k, d in records)
        self.metrics.records_offered += len(queue)
        retry: deque[_Pending] = deque()
        while queue or retry:
            call = self._next_call(retry, queue)
            if not call:                          # only blocked retries left: send them on their own
                call = [retry.popleft()]
            t0 = time.monotonic()
            try:
                resp = self.client.put_records(StreamName=self.stream,
                                               Records=[{"Data": p.data, "PartitionKey": p.key} for p in call])
                results = resp["Records"]
            except Exception as e:  # whole-call failure (throttling of the API itself, network): retry all
                code = getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)
                results = [{"ErrorCode": code, "ErrorMessage": str(e)[:200]} for _ in call]
            self.metrics.call_latency_ms.append((time.monotonic() - t0) * 1000)
            self.metrics.put_calls += 1
            failed: list[_Pending] = []
            for p, r in zip(call, results):
                p.attempts += 1
                if "ErrorCode" in r and r["ErrorCode"]:
                    self.metrics.error_codes[r["ErrorCode"]] += 1
                    if p.attempts >= self.max_attempts or r["ErrorCode"] not in RETRYABLE | {"ThrottlingException"}:
                        self.metrics.records_failed_permanently += 1
                        log.error("record for %s failed permanently: %s", p.key, r.get("ErrorMessage"))
                    else:
                        failed.append(p)
                else:
                    self.metrics.records_delivered += 1
                    self.metrics.per_shard[r["ShardId"]] += 1
                    self.sequence[p.key] = r["SequenceNumber"]
            if failed:
                self.metrics.retry_attempts += len(failed)
                retry.extendleft(reversed(failed))
                self.sleep(self._backoff(max(p.attempts for p in failed)))
        self.metrics.finished = time.monotonic()
        return self.metrics


def encode_for_kinesis(events: Iterable[dict[str, Any]], clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
                       ) -> Iterator[tuple[str, bytes]]:
    for ev in events:
        ev = dict(ev)
        ev["ingestion_time_utc"] = iso_us(clock())
        yield stream_key(ev["facility_id"], ev["cooling_mode"]), encode(ev)


def replay_events(site: str, mode: str, dataset: str, start: str, end: str, replay_id: str | None = None,
                  max_events: int = 0) -> tuple[str, list[dict[str, Any]]]:
    """P1 replay events (deterministic content and order) for the given selection."""
    from aquaops_stream import p0
    from aquaops_stream.replay.cli import DATASET_CHOICES, default_replay_id, interleave
    from aquaops_stream.replay.datasets import load_frame, resolve_streams, row_events, weather_identity
    cfg = p0.load_cfg()
    variant = DATASET_CHOICES[dataset]
    specs = resolve_streams(site, mode, variant)
    wsrc, wmodel = weather_identity(cfg)
    params = {"sites": sorted({s.site for s in specs}), "modes": sorted({s.mode for s in specs}), "dataset": variant,
              "start": start, "end": end}
    rid = replay_id or default_replay_id(params)
    streams = [(s, row_events(s, load_frame(s, start, end), rid, wsrc, wmodel, p0.supply_setpoint_c(cfg, s.mode))) for s in specs]
    out = []
    for ev in interleave(streams):
        out.append(ev)
        if max_events and len(out) >= max_events:
            break
    return rid, out


def main(argv: list[str] | None = None) -> None:
    from aquaops_aws.config import PlatformConfig
    ap = argparse.ArgumentParser(prog="python -m aquaops_aws.ingest.kinesis_producer", description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", default="all")
    ap.add_argument("--mode", default="all")
    ap.add_argument("--dataset", default="fault-injected")
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--end", default="2024-01-07")
    ap.add_argument("--replay-id", default=None)
    ap.add_argument("--max-events", type=int, default=0)
    ap.add_argument("--summary-out", default=None, help="write the delivery metrics JSON here")
    ap.add_argument("--cloudwatch", action="store_true", help="also publish delivery metrics to CloudWatch (AQUAOPS/P2)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = PlatformConfig.from_env()
    rid, events = replay_events(a.site, a.mode, a.dataset, a.start, a.end, a.replay_id, a.max_events)
    prod = KinesisReplayProducer(cfg.client("kinesis"), cfg.stream_name)
    m = prod.publish(encode_for_kinesis(events)).summary()
    m.update({"replay_id": rid, "stream": cfg.stream_name, "synthetic": True})
    print(json.dumps(m, indent=2))
    if a.summary_out:
        with open(a.summary_out, "w") as fh:
            json.dump(m, fh, indent=2)
    if a.cloudwatch:  # pragma: no cover - needs AWS
        cfg.client("cloudwatch").put_metric_data(Namespace="AQUAOPS/P2", MetricData=[
            {"MetricName": "ProducerRecordsDelivered", "Value": m["records_delivered"], "Unit": "Count",
             "Dimensions": [{"Name": "Stream", "Value": cfg.stream_name}]},
            {"MetricName": "ProducerRecordsFailed", "Value": m["records_failed_permanently"], "Unit": "Count",
             "Dimensions": [{"Name": "Stream", "Value": cfg.stream_name}]},
            {"MetricName": "ProducerThroughput", "Value": m["throughput_records_per_s"] or 0, "Unit": "Count/Second",
             "Dimensions": [{"Name": "Stream", "Value": cfg.stream_name}]}])
    if m["records_failed_permanently"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
