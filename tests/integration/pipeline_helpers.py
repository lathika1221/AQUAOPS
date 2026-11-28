"""Helpers for driving the real consumer in-process against Redpanda and TimescaleDB."""
from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any, Callable

from confluent_kafka import Consumer, TopicPartition

from aquaops_stream.consumer.runner import StreamConsumer
from aquaops_stream.producer.kafka import ensure_topics, make_producer, produce_and_wait
from aquaops_stream.settings import DbSettings, KafkaSettings
from p1_helpers import key_of, make_event, payload


def events(n: int, t0: datetime, **kw: Any) -> list[dict[str, Any]]:
    return [make_event(i, t0=t0, **kw) for i in range(n)]


def publish(ks: KafkaSettings, items: list[tuple[bytes | None, bytes]]) -> None:
    ensure_topics(ks)
    p = make_producer(ks, "it-producer")
    produce_and_wait(p, ks.topic_raw, items)


def publish_events(ks: KafkaSettings, evs: list[dict[str, Any]]) -> None:
    publish(ks, [(key_of(e), payload(e)) for e in evs])


def consumer(ks: KafkaSettings, db: DbSettings, group: str, batch: int = 50,
             hooks: dict[str, Callable[[int], None]] | None = None) -> StreamConsumer:
    c = StreamConsumer(pipeline=group, consumer_id=f"it-{uuid.uuid4().hex[:6]}", batch_size=batch, hooks=hooks, kafka=ks, db=db)
    c.open()
    return c


def drain(c: StreamConsumer, idle_s: float = 6.0, timeout_s: float = 120.0) -> int:
    """Poll and handle batches until no message arrived for ``idle_s``. Returns messages handled."""
    n, last, start = 0, time.monotonic(), time.monotonic()
    while time.monotonic() - last < idle_s and time.monotonic() - start < timeout_s:
        msgs = c.poll_batch(0.5)
        if msgs:
            c.handle(msgs)
            n += len(msgs)
            last = time.monotonic()
    return n


def read_topic(ks: KafkaSettings, topic: str, timeout_s: float = 10.0) -> list[bytes]:
    cons = Consumer({"bootstrap.servers": ks.bootstrap, "group.id": f"reader-{uuid.uuid4().hex[:6]}", "auto.offset.reset": "earliest",
                     "enable.auto.commit": False})
    cons.subscribe([topic])
    out, end = [], time.monotonic() + timeout_s
    while time.monotonic() < end:
        m = cons.poll(0.5)
        if m is None:
            if out:
                break
            continue
        if m.error() is None:
            out.append(m.value())
    cons.close()
    return out


def committed(ks: KafkaSettings, group: str) -> dict[int, int]:
    cons = Consumer({"bootstrap.servers": ks.bootstrap, "group.id": group, "enable.auto.commit": False})
    md = cons.list_topics(ks.topic_raw, timeout=10)
    parts = [TopicPartition(ks.topic_raw, p) for p in md.topics[ks.topic_raw].partitions]
    res = {tp.partition: tp.offset for tp in cons.committed(parts, timeout=10)}
    cons.close()
    return res
