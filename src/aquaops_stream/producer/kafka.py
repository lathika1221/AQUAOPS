"""Kafka (Redpanda) client configuration, topic administration and a delivery-checked producer."""
from __future__ import annotations

import logging
from typing import Any

from confluent_kafka import KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from aquaops_stream.settings import KafkaSettings

log = logging.getLogger(__name__)

DAY_MS = 24 * 3600 * 1000


def topic_config(ks: KafkaSettings) -> dict[str, dict[str, str]]:
    return {ks.topic_raw: {"cleanup.policy": "delete", "retention.ms": str(7 * DAY_MS)},
            ks.topic_dlq: {"cleanup.policy": "delete", "retention.ms": str(30 * DAY_MS)},
            ks.topic_alerts: {"cleanup.policy": "delete", "retention.ms": str(30 * DAY_MS)}}


def producer_config(ks: KafkaSettings, client_id: str) -> dict[str, Any]:
    return {
        "bootstrap.servers": ks.bootstrap, "client.id": client_id,
        "enable.idempotence": True,          # no duplicates or reordering from producer retries within a session
        "acks": "all", "max.in.flight.requests.per.connection": 5,
        "linger.ms": 20, "batch.num.messages": 2000, "compression.type": "lz4",
        "message.timeout.ms": 120000, "retry.backoff.ms": 250,
    }


def ensure_topics(ks: KafkaSettings, timeout_s: float = 30.0) -> list[str]:
    admin = AdminClient({"bootstrap.servers": ks.bootstrap})
    existing = set(admin.list_topics(timeout=timeout_s).topics)
    new = [NewTopic(t, num_partitions=ks.partitions if t == ks.topic_raw else max(1, ks.partitions // 2),
                    replication_factor=ks.replication, config=cfg) for t, cfg in topic_config(ks).items() if t not in existing]
    created = []
    if new:
        for t, fut in admin.create_topics(new, operation_timeout=timeout_s).items():
            try:
                fut.result()
                created.append(t)
            except KafkaException as e:
                if "TOPIC_ALREADY_EXISTS" not in str(e):
                    raise
    return created


class DeliveryTracker:
    """Counts delivery reports; a message is only 'published' once the broker acknowledged it."""

    def __init__(self) -> None:
        self.delivered = 0
        self.failed = 0
        self.errors: list[str] = []

    def __call__(self, err: Any, msg: Any) -> None:
        if err is not None:
            self.failed += 1
            if len(self.errors) < 20:
                self.errors.append(str(err))
        else:
            self.delivered += 1


def make_producer(ks: KafkaSettings, client_id: str, **overrides: Any) -> Producer:
    return Producer({**producer_config(ks, client_id), **overrides})


def produce_and_wait(p: Producer, topic: str, items: list[tuple[bytes | None, bytes]], timeout_s: float = 60.0) -> DeliveryTracker:
    """Publish messages and block until every one is acknowledged or failed."""
    tr = DeliveryTracker()
    for key, value in items:
        while True:
            try:
                p.produce(topic, value=value, key=key, on_delivery=tr)
                break
            except BufferError:
                p.poll(0.1)
    remaining = p.flush(timeout_s)
    if remaining or tr.failed:
        raise KafkaException(f"{tr.failed} deliveries failed, {remaining} not acknowledged on {topic}: {tr.errors[:3]}")
    return tr
