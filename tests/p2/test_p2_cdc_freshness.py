"""The AWS CDC freshness gate: a stopped or stale DMS task must fail the run, not pass it."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aquaops_aws.cdc.freshness import StaleCdcError, gate

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
FRESH = [(NOW - timedelta(minutes=2), 45.0), (NOW - timedelta(minutes=1), 60.0)]


def test_running_fresh_and_current_passes():
    out = gate("running", FRESH, run_beat_seq=7, lake_beat_seq=7, now=NOW)
    assert out["passed"] and out["cdc_latency_target_s_max"] == 60.0


@pytest.mark.parametrize("status", ["stopped", "ready", "failed", "starting"])
def test_task_not_running_fails_even_if_old_snapshot_reconciles(status):
    with pytest.raises(StaleCdcError, match="created stopped by design"):
        gate(status, FRESH, run_beat_seq=7, lake_beat_seq=7, now=NOW)


def test_no_recent_latency_datapoint_fails():
    old = [(NOW - timedelta(hours=2), 30.0)]
    with pytest.raises(StaleCdcError, match="no CDCLatencyTarget datapoint"):
        gate("running", old, run_beat_seq=7, lake_beat_seq=7, now=NOW)


def test_latency_above_limit_fails():
    with pytest.raises(StaleCdcError, match="exceeds"):
        gate("running", [(NOW, 900.0)], run_beat_seq=7, lake_beat_seq=7, now=NOW)


@pytest.mark.parametrize("lake", [None, 6])
def test_snapshot_older_than_this_runs_heartbeat_fails(lake):
    with pytest.raises(StaleCdcError, match="predates this run"):
        gate("running", FRESH, run_beat_seq=7, lake_beat_seq=lake, now=NOW)


def test_missing_run_heartbeat_fails():
    with pytest.raises(StaleCdcError, match="no heartbeat"):
        gate("running", FRESH, run_beat_seq=None, lake_beat_seq=7, now=NOW)
