"""Lambda: validate, deduplicate and score Kinesis telemetry with the P1 processor.

This is the P1 ``Processor`` (contract validation, DLQ reasons, duplicate/late/gap handling,
streaming P0 detector, incident rules) with DynamoDB as its state store. Per invocation
(one shard, records in sequence order):

1. skip records at or below the shard watermark (a redelivered batch that already committed);
2. ``Processor.process`` -> telemetry status, scores, incidents, data-quality rows, DLQ envelopes;
3. write scores / dq / dlq JSONL to ``processed/stream/<kind>/`` (deterministic keys, idempotent);
4. upsert incidents into Aurora (idempotent; human status preserved);
5. ONE DynamoDB transaction: detector checkpoints (revision check) + shard watermark;
6. record applied event ids in the ledger, then conditional latest-state and health writes.

A failure before step 5 commits leaves state untouched; the event-source mapping retries
the batch (bisecting on error) and steps 3-4 rewrite identical results. A failure after
step 5 is safe because the watermark makes the retry skip the committed records; at worst
their ids are missing from the ledger, so a later *replay* of them is classified ``late``
(stored, not re-scored) instead of ``duplicate``. No event is ever applied twice.
Telemetry itself is persisted by ``raw_archiver`` (separate consumer of the same stream).
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable

from aquaops_aws import lake
from aquaops_aws.lambdas.kinesis_event import KinesisRecord, parse_event
from aquaops_aws.objectstore import ObjectStore, jsonl_gz
from aquaops_aws.ops.incidents import IncidentSink
from aquaops_aws.state.dynamo import DynamoStateStore
from aquaops_stream.contracts.telemetry import iso, iso_us
from aquaops_stream.processing.processor import Message, Processor

log = logging.getLogger("aquaops.stream_processor")
log.setLevel(logging.INFO)
COMPONENT = "stream_processor"
LATEST_FIELDS = ("p_it_kw", "makeup_kg_h", "blowdown_kg_h", "conductivity_us_cm", "t_db_c", "t_wb_c", "t_supply_c",
                 "supply_shortfall_c", "cooling_power_kw", "dataset_variant", "site", "replay_id")


def _row_ts(v: Any) -> str:
    return iso(v) if isinstance(v, datetime) else str(v)


def _serialisable(r: dict[str, Any]) -> dict[str, Any]:
    return {k: (iso_us(v) if isinstance(v, datetime) else v) for k, v in r.items()}


class StreamProcessorApp:
    def __init__(self, models: dict, state: DynamoStateStore, store: ObjectStore, incidents: IncidentSink, pipeline: str,
                 stream_name: str, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.models, self.state, self.store, self.incidents = models, state, store, incidents
        self.pipeline, self.stream_name, self.clock = pipeline, stream_name, clock

    def handle(self, records: list[KinesisRecord]) -> dict[str, Any]:
        t0 = time.monotonic()
        now = self.clock()
        out: dict[str, Any] = {"records": len(records), "shards": {}}
        by_shard: dict[str, list[KinesisRecord]] = {}
        for r in records:
            by_shard.setdefault(r.shard_id, []).append(r)
        for shard, recs in sorted(by_shard.items()):
            out["shards"][shard] = self._shard(shard, sorted(recs, key=lambda r: int(r.sequence_number)), now)
        out["duration_ms"] = round((time.monotonic() - t0) * 1000, 2)
        return out

    def _shard(self, shard: str, recs: list[KinesisRecord], now: datetime) -> dict[str, Any]:
        wm = self.state.shard_watermark(self.pipeline, shard)
        fresh = [r for r in recs if wm is None or r.seq_padded > wm]
        stats: dict[str, Any] = {"received": len(recs), "redelivered_skipped": len(recs) - len(fresh)}
        if not fresh:
            return stats
        msgs = [Message(self.stream_name, r.shard_index, int(r.sequence_number), r.partition_key.encode(), r.data) for r in fresh]
        proc = Processor(self.models, self.state, self.pipeline, consumer_id=f"lambda:{shard}", clock=lambda: now)
        res = proc.process(msgs)
        day = lake.ingest_date(fresh[0].approximate_arrival)
        first, last = fresh[0].sequence_number, fresh[-1].sequence_number
        # 3. lake outputs (deterministic object per batch and kind)
        payloads = {"scores": [_serialisable({**s, "residuals": s["residuals"]}) for s in res.scores],
                    "dq": [_serialisable(d) for d in res.dq],
                    "dlq": [json.loads(v) for _, v in res.dlq]}
        for kind, rows in payloads.items():
            if rows:
                self.store.put(lake.batch_object_key(f"{lake.PROCESSED}/{kind}", day, shard, first, last), jsonl_gz(rows),
                               "application/x-ndjson")
        # 4. operational incidents (Aurora)
        n_inc = self.incidents.upsert(res.incidents.values())
        # 5. state + position, atomically
        self.state.commit(self.pipeline, res.checkpoints, shard, fresh[-1].seq_padded, wm, iso_us(now))
        # 6. after commit: ledger, latest state, health
        applied = [t["event_id"] for t in res.telemetry]
        self.state.record_ledger(applied, {t["event_id"]: t["replay_id"] for t in res.telemetry}, int(now.timestamp()))
        latest = self._latest_rows(res, now)
        accepted = sum(self.state.put_latest(r) for r in latest)
        c = res.counters
        lag_s = max(0.0, now.timestamp() - fresh[-1].approximate_arrival)
        stats.update({"consumed": c.consumed, "processed": c.processed, "scored": c.scored, "rejected": c.rejected,
                      "duplicates": c.duplicates, "late": c.late, "gaps": c.gaps, "incidents_upserted": n_inc,
                      "latest_written": accepted, "latest_stale_rejected": len(latest) - accepted,
                      "reasons": dict(Counter(d["reason"] for d in res.dq)), "lag_s": round(lag_s, 3)})
        self.state.put_health(COMPONENT, shard, {"updated_at": iso_us(now), "last_sequence_number": last,
                                                 "last_batch": {k: v for k, v in stats.items() if k != "reasons"},
                                                 "status": "ok" if c.rejected == 0 else "rejections"}, fresh[-1].seq_padded)
        return stats

    @staticmethod
    def _latest_rows(res: Any, now: datetime) -> list[dict[str, Any]]:
        tel = {t["event_id"]: t for t in res.telemetry}
        newest: dict[tuple[str, str], dict[str, Any]] = {}
        for s in res.scores:
            k = (s["facility_id"], s["cooling_mode"])
            if k not in newest or s["event_time"] > newest[k]["event_time"]:
                newest[k] = s
        open_by_stream = Counter((i["facility_id"], i["cooling_mode"]) for i in res.incidents.values() if i["status"] == "open")
        rows = []
        for (fid, mode), s in newest.items():
            t = tel.get(s["event_id"], {})
            rows.append({"facility_id": fid, "cooling_mode": mode, "event_time": _row_ts(s["event_time"]),
                         "event_id": s["event_id"], "anomaly_status": s["anomaly_status"], "anomaly_score": s["anomaly_score"],
                         "alarm": s["alarm"], "calibrated_threshold": s["calibrated_threshold"],
                         "detector_version": s["detector_version"], "dominant_residual": s["dominant_residual"],
                         "open_incidents_in_batch": open_by_stream.get((fid, mode), 0), "updated_at": iso_us(now),
                         "synthetic": True, "advisory_only": True, **{f: t.get(f) for f in LATEST_FIELDS}})
        return rows


_APP: StreamProcessorApp | None = None


def _build_app() -> StreamProcessorApp:                         # pragma: no cover - AWS wiring
    import boto3
    from aquaops_aws.objectstore import store_for
    from aquaops_aws.ops.incidents import DataApiIncidentSink, NullIncidentSink
    from aquaops_stream.detection.model import load_all
    env = os.environ
    state = DynamoStateStore(boto3.resource("dynamodb"), env["AQUAOPS_STATE_TABLE"], env["AQUAOPS_LEDGER_TABLE"])
    sink = (DataApiIncidentSink(boto3.client("rds-data"), env["AQUAOPS_AURORA_CLUSTER_ARN"], env["AQUAOPS_AURORA_SECRET_ARN"],
                                env.get("AQUAOPS_AURORA_DATABASE", "aquaops"))
            if env.get("AQUAOPS_AURORA_CLUSTER_ARN") else NullIncidentSink())
    return StreamProcessorApp(load_all(), state, store_for(env["AQUAOPS_LAKE_ROOT"], lambda s: boto3.client(s)), sink,
                              env.get("AQUAOPS_PIPELINE", "aws-stream-processor-v1"), env.get("AQUAOPS_KINESIS_STREAM", "kinesis"))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:     # pragma: no cover - AWS entry point
    global _APP
    if _APP is None:
        _APP = _build_app()
    out = _APP.handle(parse_event(event))
    log.info(json.dumps({"metric": "stream_processor_batch", "records": out["records"], "duration_ms": out["duration_ms"],
                         **{f"{s}.{k}": v for s, st in out["shards"].items() for k, v in st.items() if not isinstance(v, dict)}}))
    return out
