"""Deterministic replay of P1 telemetry into the SQS FIFO telemetry queue.

    python -m aquaops_aws.ingest.sqs_producer --site all --mode all --dataset fault-injected \
        --start 2024-01-01 --end 2024-01-07 --queue-url <sqs_queue_url output>

The events are exactly the P1 contract events (``aquaops_stream.contracts.telemetry``) that the
Kinesis producer sends, in the same event-time interleaving. Only the transport differs:

* ``MessageGroupId`` = ``facility_id|cooling_mode`` (``stream_key``), the Kinesis partition key and
  P1 Kafka key. SQS FIFO keeps strict order inside a message group, and the consumer
  (``aquaops_aws.lambdas.sqs_processor``) keeps one detector state per group.
* ``MessageDeduplicationId`` = the contract's deterministic ``event_id``
  (sha256 of facility, cooling mode and event hour). A re-send of the same event inside the
  5-minute SQS deduplication interval is dropped by SQS; a later re-send is recognised by the
  consumer's event ledger (DynamoDB), so either way it is scored once.

Ordering under retries: ``SendMessageBatch`` can fail some entries and accept others. A failed
entry re-sent later would land *behind* later messages of its group that succeeded, so (as in
the Kinesis producer) every batch carries at most ONE message per group, and a failed message is
re-sent before any later message of its group is attempted.

Errors: entries with ``SenderFault=true`` (invalid body, attribute or id) are not retried and
count as permanent failures; service-side entry failures and whole-call failures (throttling,
5xx, network) are retried with capped exponential backoff and jitter up to ``max_attempts``.
Nothing here creates or changes AWS resources: the queue comes from Terraform.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator

from aquaops_stream.contracts.telemetry import MAX_PAYLOAD_BYTES, encode, iso_us, make_event_id, stream_key

log = logging.getLogger("aquaops.sqs_producer")

MAX_ENTRIES_PER_CALL = 10                  # SendMessageBatch limit
MAX_BATCH_BYTES = 256 * 1024               # conservative batch payload limit (the contract caps one event at 16 KiB)
MAX_GROUP_ID_LEN = 128                     # MessageGroupId / MessageDeduplicationId limit
_ID_CHARS = re.compile(r"^[A-Za-z0-9!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]{1,128}$")
RETRYABLE_CALL_ERRORS = {
    "ThrottlingException", "RequestThrottled", "ServiceUnavailable", "InternalError", "InternalFailure",
    "KmsThrottled", "RequestTimeout", "RequestTimeoutException", "EndpointConnectionError",
    "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError",
}


class ProducerContractError(ValueError):
    """The event cannot be sent without breaking the telemetry or SQS FIFO contract."""


@dataclass
class SQSProducerMetrics:
    records_offered: int = 0
    records_delivered: int = 0
    records_failed_permanently: int = 0
    send_calls: int = 0
    retry_attempts: int = 0
    error_codes: Counter = field(default_factory=Counter)
    per_group: Counter = field(default_factory=Counter)
    call_latency_ms: list[float] = field(default_factory=list)
    failed_event_ids: list[str] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None

    def summary(self) -> dict[str, Any]:
        dur = (self.finished or time.monotonic()) - self.started
        lat = sorted(self.call_latency_ms)
        q = (lambda p: round(lat[min(len(lat) - 1, int(p * len(lat)))], 2) if lat else None)
        return {"records_offered": self.records_offered, "records_delivered": self.records_delivered,
                "records_failed_permanently": self.records_failed_permanently, "send_calls": self.send_calls,
                "retry_attempts": self.retry_attempts, "error_codes": dict(self.error_codes),
                "groups": len(self.per_group), "failed_event_ids": list(self.failed_event_ids),
                "duration_s": round(dur, 3),
                "throughput_records_per_s": round(self.records_delivered / dur, 1) if dur > 0 else None,
                "send_latency_ms_p50": q(0.50), "send_latency_ms_p95": q(0.95),
                "send_latency_ms_max": lat[-1] if lat else None}


@dataclass(frozen=True)
class SQSMessage:
    group_id: str
    dedup_id: str
    body: str

    @property
    def size(self) -> int:
        return len(self.body.encode("utf-8"))


@dataclass
class _Pending:
    msg: SQSMessage
    attempts: int = 0


def _check_id(value: str, what: str) -> str:
    if not isinstance(value, str) or not _ID_CHARS.match(value):
        raise ProducerContractError(f"{what} must be 1-{MAX_GROUP_ID_LEN} printable ASCII characters: {value!r:.60}")
    return value


def message_for_event(event: dict[str, Any]) -> SQSMessage:
    """One FIFO message for one contract event. The ids are derived, never random."""
    for k in ("event_id", "facility_id", "cooling_mode", "event_time_utc"):
        if not isinstance(event.get(k), str) or not event[k]:
            raise ProducerContractError(f"event has no {k}")
    if event.get("synthetic") is not True:
        raise ProducerContractError("every event in this repository must carry synthetic=true")
    expected = make_event_id(event["facility_id"], event["cooling_mode"], event["event_time_utc"])
    if event["event_id"] != expected:
        # a non-deterministic id would defeat both SQS deduplication and the consumer ledger
        raise ProducerContractError(f"event_id {event['event_id']!r} is not the contract id {expected!r}")
    body = encode(event).decode("utf-8")
    if len(body.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ProducerContractError(f"event is larger than the contract limit of {MAX_PAYLOAD_BYTES} bytes")
    return SQSMessage(group_id=_check_id(stream_key(event["facility_id"], event["cooling_mode"]), "MessageGroupId"),
                      dedup_id=_check_id(event["event_id"], "MessageDeduplicationId"), body=body)


def encode_for_sqs(events: Iterable[dict[str, Any]],
                   clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> Iterator[SQSMessage]:
    for ev in events:
        ev = dict(ev)
        ev["ingestion_time_utc"] = iso_us(clock())
        yield message_for_event(ev)


def _error_code(exc: Exception) -> str:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        code = resp.get("Error", {}).get("Code")
        if code:
            return str(code)
    return type(exc).__name__


class SQSFifoProducer:
    """Publishes FIFO messages in batches of up to 10 with per-group ordering, bounded retries
    and full delivery accounting. ``client`` is a boto3 SQS client (or a stub with send_message_batch)."""

    def __init__(self, client: Any, queue_url: str, max_attempts: int = 8, base_backoff_s: float = 0.1,
                 max_backoff_s: float = 5.0, sleep: Callable[[float], None] = time.sleep, seed: int = 0,
                 max_entries: int = MAX_ENTRIES_PER_CALL, max_batch_bytes: int = MAX_BATCH_BYTES):
        if not isinstance(queue_url, str) or not queue_url.endswith(".fifo"):
            raise ValueError("queue_url must be the URL of a FIFO queue (name ending in .fifo)")
        if not 1 <= max_entries <= MAX_ENTRIES_PER_CALL:
            raise ValueError(f"max_entries must be 1..{MAX_ENTRIES_PER_CALL}")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self.client, self.queue_url = client, queue_url
        self.max_attempts, self.base, self.cap = max_attempts, base_backoff_s, max_backoff_s
        self.max_entries, self.max_batch_bytes = max_entries, max_batch_bytes
        self.sleep = sleep
        self.rng = random.Random(seed)            # jitter only; never affects message content or order
        self.metrics = SQSProducerMetrics()
        self.sequence: dict[str, str] = {}        # group id -> last acknowledged SequenceNumber

    def _backoff(self, attempt: int) -> float:
        return min(self.cap, self.base * 2 ** (attempt - 1)) * (0.5 + 0.5 * self.rng.random())

    def _next_call(self, retry: deque[_Pending], queue: deque[_Pending]) -> list[_Pending]:
        call: list[_Pending] = []
        groups: set[str] = set()
        size = 0
        for src in (retry, queue):                # retries first; their groups block later queue messages
            held: deque[_Pending] = deque()
            while src and len(call) < self.max_entries:
                p = src.popleft()
                if p.msg.group_id in groups or (call and size + p.msg.size > self.max_batch_bytes):
                    held.append(p)
                    if src is queue:              # keep queue order: stop at the first blocked message
                        break
                    continue
                call.append(p)
                groups.add(p.msg.group_id)
                size += p.msg.size
            src.extendleft(reversed(held))
            if src is retry and retry:
                groups |= {p.msg.group_id for p in retry}
        return call

    def _permanent(self, p: _Pending, code: str, message: str) -> None:
        self.metrics.records_failed_permanently += 1
        self.metrics.failed_event_ids.append(p.msg.dedup_id)
        log.error("message %s (group %s) failed permanently: %s %s", p.msg.dedup_id, p.msg.group_id, code,
                  message[:200])

    def publish(self, messages: Iterable[SQSMessage]) -> SQSProducerMetrics:
        queue: deque[_Pending] = deque(_Pending(m) for m in messages)
        self.metrics.records_offered += len(queue)
        retry: deque[_Pending] = deque()
        while queue or retry:
            call = self._next_call(retry, queue)
            if not call:                          # only blocked retries left: send one on its own
                call = [retry.popleft()]
            entries = [{"Id": str(i), "MessageBody": p.msg.body, "MessageGroupId": p.msg.group_id,
                        "MessageDeduplicationId": p.msg.dedup_id} for i, p in enumerate(call)]
            t0 = time.monotonic()
            outcome: dict[str, tuple[bool, str, str, bool]] = {}   # Id -> (ok, code/seq, message, sender_fault)
            try:
                resp = self.client.send_message_batch(QueueUrl=self.queue_url, Entries=entries)
                for ok in resp.get("Successful", []):
                    outcome[ok["Id"]] = (True, str(ok.get("SequenceNumber", "")), "", False)
                for bad in resp.get("Failed", []):
                    outcome[bad["Id"]] = (False, str(bad.get("Code", "Unknown")), str(bad.get("Message", "")),
                                          bool(bad.get("SenderFault", False)))
            except Exception as e:                # whole-call failure: retry all if transient, else fail all
                code = _error_code(e)
                transient = code in RETRYABLE_CALL_ERRORS
                for i in range(len(call)):
                    outcome[str(i)] = (False, code, str(e), not transient)
            self.metrics.call_latency_ms.append((time.monotonic() - t0) * 1000)
            self.metrics.send_calls += 1
            failed: list[_Pending] = []
            for i, p in enumerate(call):
                p.attempts += 1
                ok, info, message, sender_fault = outcome.get(str(i), (False, "MissingResult", "no result", False))
                if ok:
                    self.metrics.records_delivered += 1
                    self.metrics.per_group[p.msg.group_id] += 1
                    if info:
                        self.sequence[p.msg.group_id] = info
                    continue
                self.metrics.error_codes[info] += 1
                if sender_fault or p.attempts >= self.max_attempts:
                    self._permanent(p, info, message)
                else:
                    failed.append(p)
            if failed:
                self.metrics.retry_attempts += len(failed)
                retry.extendleft(reversed(failed))
                self.sleep(self._backoff(max(p.attempts for p in failed)))
        self.metrics.finished = time.monotonic()
        return self.metrics


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - needs a real or emulated queue
    import os

    from aquaops_aws.config import PlatformConfig
    from aquaops_aws.ingest.kinesis_producer import replay_events
    ap = argparse.ArgumentParser(prog="python -m aquaops_aws.ingest.sqs_producer", description=__doc__.split("\n\n")[0])
    ap.add_argument("--queue-url", default=os.environ.get("AQUAOPS_SQS_QUEUE_URL"),
                    help="FIFO queue URL (Terraform output sqs_queue_url); default $AQUAOPS_SQS_QUEUE_URL")
    ap.add_argument("--site", default="all")
    ap.add_argument("--mode", default="all")
    ap.add_argument("--dataset", default="fault-injected")
    ap.add_argument("--start", default="2024-01-01")
    ap.add_argument("--end", default="2024-01-07")
    ap.add_argument("--replay-id", default=None)
    ap.add_argument("--max-events", type=int, default=0,
                    help="stop after N events (0 = all); keep small on AWS, every message is a billed request")
    ap.add_argument("--summary-out", default=None, help="write the delivery metrics JSON here")
    a = ap.parse_args(argv)
    if not a.queue_url:
        ap.error("--queue-url (or AQUAOPS_SQS_QUEUE_URL) is required")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = PlatformConfig.from_env()
    rid, events = replay_events(a.site, a.mode, a.dataset, a.start, a.end, a.replay_id, a.max_events)
    prod = SQSFifoProducer(cfg.client("sqs"), a.queue_url)
    m = prod.publish(encode_for_sqs(events)).summary()
    m.update({"replay_id": rid, "queue_url": a.queue_url, "synthetic": True})
    print(json.dumps(m, indent=2))
    if a.summary_out:
        with open(a.summary_out, "w") as fh:
            json.dump(m, fh, indent=2)
    if m["records_failed_permanently"]:
        raise SystemExit(1)


if __name__ == "__main__":  # pragma: no cover
    main()
