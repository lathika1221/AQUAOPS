"""Deterministic replay producer: P0 processed datasets -> aquaops.telemetry.raw.v1.

    python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 60
    python -m aquaops_stream.replay --site all --mode all --dataset both --speed 0      # as fast as possible

``--speed`` is simulated seconds per wall-clock second (60 = one telemetry hour per
minute per stream; 0 = no pacing). Streams are interleaved in event-time order and
each stream keeps its order inside its partition (key = facility_id|cooling_mode).
Event ids are deterministic, so replaying the same dataset again is recognised as
duplicates by the consumer and creates no new logical records.

Test-traffic options (``--malformed-rate`` etc.) inject known-bad messages with a
seeded RNG for failure testing; they are off by default.
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import logging
import random
import signal
import sys
import time
from datetime import datetime, timezone
from typing import Any, Iterator

from aquaops_stream import p0
from aquaops_stream.contracts.telemetry import encode, iso_us, stream_key
from aquaops_stream.producer.kafka import DeliveryTracker, ensure_topics, make_producer
from aquaops_stream.replay.datasets import StreamSpec, file_sha256, load_frame, resolve_streams, row_events, weather_identity
from aquaops_stream.settings import DbSettings, KafkaSettings

log = logging.getLogger("aquaops.replay")
DATASET_CHOICES = {"clean": "clean", "fault-injected": "fault_injected", "fault_injected": "fault_injected", "both": "all"}


def default_replay_id(params: dict[str, Any]) -> str:
    keep = {k: params[k] for k in ("sites", "modes", "dataset", "start", "end")}
    return "replay-" + hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:12]


def interleave(streams: list[tuple[StreamSpec, Iterator[dict[str, Any]]]]) -> Iterator[dict[str, Any]]:
    """Merge per-stream iterators by (event_time, facility, mode) - deterministic order."""
    heap: list[tuple[str, str, str, int, dict[str, Any]]] = []
    for i, (_, it) in enumerate(streams):
        ev = next(it, None)
        if ev is not None:
            heap.append((ev["event_time_utc"], ev["facility_id"], ev["cooling_mode"], i, ev))
    heapq.heapify(heap)
    while heap:
        _, _, _, i, ev = heapq.heappop(heap)
        yield ev
        nxt = next(streams[i][1], None)
        if nxt is not None:
            heapq.heappush(heap, (nxt["event_time_utc"], nxt["facility_id"], nxt["cooling_mode"], i, nxt))


class Injector:
    """Seeded generator of known-bad test traffic (never enabled by default)."""

    def __init__(self, seed: int, malformed: float, missing: float, bad_time: float, duplicate: float, late: float):
        self.rng = random.Random(seed)
        self.rates = {"malformed": malformed, "missing": missing, "bad_time": bad_time, "duplicate": duplicate, "late": late}
        self.held: list[tuple[int, bytes, bytes]] = []
        self.counts = {k: 0 for k in self.rates}

    def active(self) -> bool:
        return any(v > 0 for v in self.rates.values())

    def apply(self, n: int, key: bytes, ev: dict[str, Any]) -> list[tuple[bytes, bytes]]:
        out: list[tuple[bytes, bytes]] = []
        r = self.rng.random
        if r() < self.rates["late"]:
            self.held.append((n + self.rng.randint(3, 12), key, encode(ev)))   # released after newer events -> late
            self.counts["late"] += 1
        else:
            out.append((key, encode(ev)))
        if r() < self.rates["duplicate"]:
            out.append((key, encode(ev)))
            self.counts["duplicate"] += 1
        if r() < self.rates["malformed"]:
            out.append((key, encode(ev)[: self.rng.randint(5, 60)]))
            self.counts["malformed"] += 1
        if r() < self.rates["missing"]:
            bad = dict(ev)
            bad.pop("makeup_kg_h", None)
            out.append((key, encode(bad)))
            self.counts["missing"] += 1
        if r() < self.rates["bad_time"]:
            bad = dict(ev)
            bad["event_time_utc"] = ev["event_time_utc"].replace("Z", "+05:30")
            out.append((key, encode(bad)))
            self.counts["bad_time"] += 1
        due = [h for h in self.held if h[0] <= n]
        self.held = [h for h in self.held if h[0] > n]
        out += [(k, v) for _, k, v in due]
        return out

    def drain(self) -> list[tuple[bytes, bytes]]:
        out = [(k, v) for _, k, v in self.held]
        self.held = []
        return out


def build_parser() -> argparse.ArgumentParser:
    cfg = p0.load_cfg()
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.replay", description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", default="all", help="phoenix | dublin | chennai | all")
    ap.add_argument("--mode", default="all", help="chiller_tower | warm_water | all")
    ap.add_argument("--dataset", default="fault-injected", choices=sorted(DATASET_CHOICES), help="which P0 dataset to replay")
    ap.add_argument("--speed", type=float, default=3600.0, help="simulated seconds per wall second; 0 = unpaced")
    ap.add_argument("--start", default=cfg["splits"]["test"][0], help="first event time (UTC); default: start of the test year")
    ap.add_argument("--end", default=cfg["splits"]["test"][1], help="last event time (UTC); default: end of the test year")
    ap.add_argument("--replay-id", default=None, help="default: deterministic hash of the replay parameters")
    ap.add_argument("--max-events", type=int, default=0, help="stop after N events (0 = all)")
    ap.add_argument("--seed", type=int, default=int(cfg["seed"]), help="seed for injected test traffic")
    for name in ("malformed", "missing", "bad-time", "duplicate", "late"):
        ap.add_argument(f"--{name}-rate", type=float, default=0.0, help=f"probability per event of injecting a {name} test message")
    ap.add_argument("--no-db", action="store_true", help="do not record the replay run in the database")
    return ap


def run(a: argparse.Namespace) -> dict[str, Any]:
    cfg = p0.load_cfg()
    ks = KafkaSettings.from_env()
    variant = DATASET_CHOICES[a.dataset]
    specs = resolve_streams(a.site, a.mode, variant)
    wsrc, wmodel = weather_identity(cfg)
    params = {"sites": sorted({s.site for s in specs}), "modes": sorted({s.mode for s in specs}), "dataset": variant,
              "start": a.start, "end": a.end, "speed": a.speed, "seed": a.seed, "max_events": a.max_events,
              "injection": {k: getattr(a, f"{k}_rate") for k in ("malformed", "missing", "bad_time", "duplicate", "late")}}
    replay_id = a.replay_id or default_replay_id(params)
    frames = [(s, load_frame(s, a.start, a.end)) for s in specs]
    planned = sum(len(f) for _, f in frames)
    if a.max_events:
        planned = min(planned, a.max_events)
    streams = [(s, row_events(s, f, replay_id, wsrc, wmodel, p0.supply_setpoint_c(cfg, s.mode))) for s, f in frames]
    repo = None
    if not a.no_db:
        from aquaops_stream.storage.db import connect
        from aquaops_stream.storage.repository import Repository
        repo = Repository(connect(DbSettings.from_env("app")))
        repo.start_replay({"replay_id": replay_id, "started_at": datetime.now(timezone.utc), "parameters": params,
                           "streams": [{"dataset": s.path.name, "sha256": file_sha256(s.path), "facility_id": s.facility_id,
                                        "cooling_mode": s.mode, "events": len(f)} for s, f in frames],
                           "events_planned": planned})
    ensure_topics(ks)
    prod = make_producer(ks, f"aquaops-replay-{replay_id}")
    tr = DeliveryTracker()
    inj = Injector(a.seed, a.malformed_rate, a.missing_rate, a.bad_time_rate, a.duplicate_rate, a.late_rate)
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("flag", True))
    t_wall0 = time.monotonic()
    t_sim0: datetime | None = None
    first = last = None
    n = sent = 0
    status = "completed"
    try:
        for ev in interleave(streams):
            if stop["flag"]:
                status = "interrupted"
                break
            if a.max_events and n >= a.max_events:
                break
            et = datetime.fromisoformat(ev["event_time_utc"].replace("Z", "+00:00"))
            if a.speed > 0:
                t_sim0 = t_sim0 or et
                due = t_wall0 + (et - t_sim0).total_seconds() / a.speed
                while (wait := due - time.monotonic()) > 0:
                    prod.poll(min(wait, 0.2))
            ev["ingestion_time_utc"] = iso_us(datetime.now(timezone.utc))
            key = stream_key(ev["facility_id"], ev["cooling_mode"]).encode()
            out = inj.apply(n, key, ev) if inj.active() else [(key, encode(ev))]
            for k, v in out:
                while True:
                    try:
                        prod.produce(ks.topic_raw, value=v, key=k, on_delivery=tr)
                        break
                    except BufferError:
                        prod.poll(0.05)
                sent += 1
            prod.poll(0)
            first = first or ev["event_time_utc"]
            last = ev["event_time_utc"]
            n += 1
            if n % 10000 == 0:
                log.info("replay %s: %d/%d events queued", replay_id, n, planned)
        for k, v in inj.drain():
            prod.produce(ks.topic_raw, value=v, key=k, on_delivery=tr)
            sent += 1
    except KeyboardInterrupt:
        status = "interrupted"
    remaining = prod.flush(120)
    dur = time.monotonic() - t_wall0
    if remaining or tr.failed:
        status = "failed"
    summary = {"replay_id": replay_id, "status": status, "events_read": n, "messages_sent": sent, "delivered": tr.delivered,
               "delivery_failures": tr.failed + remaining, "duration_s": round(dur, 3),
               "producer_throughput_eps": round(tr.delivered / dur, 1) if dur > 0 else None, "first_event_time": first,
               "last_event_time": last, "injected": inj.counts if inj.active() else {}}
    if repo is not None:
        repo.update_replay(replay_id, status=status, finished_at=datetime.now(timezone.utc), events_published=tr.delivered,
                           publish_failures=tr.failed + remaining, first_event_time=first, last_event_time=last,
                           producer_throughput_eps=summary["producer_throughput_eps"])
        repo.conn.close()
    return summary


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    a = build_parser().parse_args(argv)
    s = run(a)
    print(json.dumps(s, indent=2))
    if s["status"] == "failed":
        sys.exit(1)


