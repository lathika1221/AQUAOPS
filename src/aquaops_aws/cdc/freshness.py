"""Freshness gate for the AWS CDC path: a run may reconcile only CDC input that is current.

The DMS task is created stopped (``start_replication_task = false``) and is started by an
operator for a measured window, so a scheduled run can easily meet a stopped or stale task
while an older, already-reconciled snapshot still sits in the lake. Reconciling that
snapshot would pass and look healthy. The gate fails the run unless all of these hold:

1. the DMS task status is ``running``;
2. CloudWatch has a ``CDCLatencyTarget`` datapoint no older than ``max_metric_age_s`` and its
   maximum is at most ``max_latency_s`` (latency is measured, never assumed to be zero);
3. the lake copy of ``ops.cdc_heartbeat`` has reached the heartbeat this run wrote at its
   start (``beat_seq``), i.e. a change committed during this run went through DMS and the
   CDC apply job into the snapshot that is about to be reconciled.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Sequence


class StaleCdcError(RuntimeError):
    pass


def gate(task_status: str, latency_points: Sequence[tuple[datetime, float]], run_beat_seq: int | None,
         lake_beat_seq: int | None, now: datetime, max_metric_age_s: float = 900, max_latency_s: float = 300
         ) -> dict[str, Any]:
    problems = []
    if task_status != "running":
        problems.append(f"DMS task status is '{task_status}', not 'running'. The task is created stopped by design; "
                        "start it for the test window (aws dms start-replication-task) before this run")
    fresh = [(t, v) for t, v in latency_points if (now - t).total_seconds() <= max_metric_age_s]
    latency_max = max((v for _, v in fresh), default=None)
    if not fresh:
        problems.append(f"no CDCLatencyTarget datapoint in the last {max_metric_age_s:.0f} s")
    elif latency_max > max_latency_s:
        problems.append(f"CDCLatencyTarget max {latency_max:.0f} s exceeds {max_latency_s:.0f} s")
    if run_beat_seq is None:
        problems.append("this run wrote no heartbeat (replay_or_ingest must run ops.cdc_beat() first)")
    elif lake_beat_seq is None or lake_beat_seq < run_beat_seq:
        problems.append(f"lake heartbeat beat_seq={lake_beat_seq} has not reached this run's beat {run_beat_seq}: "
                        "the CDC snapshot predates this run")
    out = {"dms_status": task_status, "cdc_latency_target_s_max": latency_max, "fresh_datapoints": len(fresh),
           "run_beat_seq": run_beat_seq, "lake_beat_seq": lake_beat_seq, "passed": not problems, "problems": problems}
    if problems:
        raise StaleCdcError("; ".join(problems))
    return out
