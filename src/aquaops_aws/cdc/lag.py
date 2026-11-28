"""Replication lag from the heartbeat table: CDC delivery time minus source commit time.

``ops.cdc_beat()`` updates one row; each update becomes one CDC record whose ``dms_commit_ts``
is the source commit time. The lag of that record is the time its file became visible in the
lake (S3 ``LastModified``, or the local file time) minus that commit time. On AWS, DMS also
publishes ``CDCLatencySource`` / ``CDCLatencyTarget`` CloudWatch metrics; both are reported.
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable


def lag_summary(samples: Iterable[tuple[datetime, datetime]]) -> dict[str, float | int | None]:
    """samples: (source commit time, delivery time) pairs."""
    lags = sorted((d - c).total_seconds() for c, d in samples)
    if not lags:
        return {"samples": 0, "p50_s": None, "p95_s": None, "max_s": None, "min_s": None}
    q = lambda p: round(lags[min(len(lags) - 1, int(p * (len(lags) - 1) + 0.5))], 3)  # noqa: E731
    return {"samples": len(lags), "min_s": round(lags[0], 3), "p50_s": q(0.5), "p95_s": q(0.95), "max_s": round(lags[-1], 3)}
