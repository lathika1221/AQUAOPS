"""Detection and forecast metrics."""
from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from faults.events import FaultEvent

F = NDArray[np.float64]
B = NDArray[np.bool_]


def point_metrics(alarm: B, label: B) -> dict[str, float]:
    """Hour-level confusion metrics. label=True only for active FAULT hours."""
    a, y = np.asarray(alarm, bool), np.asarray(label, bool)
    tp, fp = int(np.sum(a & y)), int(np.sum(a & ~y))
    fn, tn = int(np.sum(~a & y)), int(np.sum(~a & ~y))
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else float("nan"),
        "recall": tp / (tp + fn) if tp + fn else float("nan"),
        "fpr": fp / (fp + tn) if fp + tn else float("nan"),
    }


def event_metrics(alarm: B, events: Sequence[FaultEvent], grace_h: int) -> tuple[pd.DataFrame, dict[str, float]]:
    """Per-event detection and delay; alarm episodes outside all fault windows are false alarms.

    A fault counts as detected only if an alarm episode starts inside [start, end + grace);
    an alarm already running before the fault does not count.

    Fault window = [start, end + grace). Alarms during normal operating events
    (fan staging) are counted as false alarms and also reported per event.
    """
    a = np.asarray(alarm, bool)
    n = len(a)
    covered = np.zeros(n, bool)
    rows = []
    for ev in events:
        s, e = ev.start_idx, min(ev.end_idx + grace_h, n)
        on = a & ~np.concatenate([[False], a[:-1]])
        hit = np.flatnonzero(on[s:e])              # an alarm must START during the event window
        if ev.is_fault:
            covered[s:e] = True
        rows.append({
            "event_id": ev.event_id, "fault_type": ev.fault_type, "is_fault": ev.is_fault,
            "severity": ev.severity, "severity_units": ev.severity_units, "duration_h": ev.end_idx - ev.start_idx,
            "detected": bool(len(hit)) if ev.is_fault else False,
            "alarm_during_event": bool(a[s:e].any()),
            "delay_h": float(hit[0]) if len(hit) else float("nan"),
        })
    starts = np.flatnonzero(a & ~np.concatenate([[False], a[:-1]]))
    fa = int(np.sum(~covered[starts]))
    hours_clear = int(np.sum(~covered))
    return pd.DataFrame(rows), {"false_alarm_episodes": fa, "clear_hours": hours_clear,
                                "false_alarms_per_30d": fa / max(hours_clear, 1) * 720.0}


def false_alarms_per_30d(alarm: B) -> float:
    a = np.asarray(alarm, bool)
    starts = int(np.sum(a[..., 1:] & ~a[..., :-1]) + np.sum(a[..., 0]))
    return starts / max(a.size, 1) * 720.0


def minimum_detectable(magnitudes: Sequence[float], pd_: Sequence[float], target: float) -> float:
    """Smallest magnitude at which detection probability first reaches ``target``.

    Linear interpolation between grid points; NaN if never reached on the grid.
    Magnitude 0 (if present) is excluded from the search.
    """
    m = np.asarray(magnitudes, float)
    p = np.asarray(pd_, float)
    keep = m > 0
    m, p = m[keep], p[keep]
    order = np.argsort(m)
    m, p = m[order], p[order]
    idx = np.flatnonzero(p >= target)
    if not len(idx):
        return float("nan")
    i = idx[0]
    if i == 0:
        return float(m[0])
    m0, m1, p0, p1 = m[i - 1], m[i], p[i - 1], p[i]
    return float(m0 + (target - p0) * (m1 - m0) / (p1 - p0)) if p1 > p0 else float(m1)


def mae(y: F, yhat: F) -> float:
    ok = np.isfinite(y) & np.isfinite(yhat)
    return float(np.mean(np.abs(y[ok] - yhat[ok])))


def mape(y: F, yhat: F, min_actual: float) -> tuple[float, float]:
    """MAPE (%) over hours with |actual| >= min_actual, and the share of hours included."""
    ok = np.isfinite(y) & np.isfinite(yhat)
    sel = ok & (np.abs(y) >= min_actual)
    if not sel.any():
        return float("nan"), 0.0
    return float(np.mean(np.abs(y[sel] - yhat[sel]) / np.abs(y[sel])) * 100), float(sel.sum() / max(ok.sum(), 1))


def wape(y: F, yhat: F) -> float:
    ok = np.isfinite(y) & np.isfinite(yhat)
    den = np.sum(np.abs(y[ok]))
    return float(np.sum(np.abs(y[ok] - yhat[ok])) / den * 100) if den > 0 else float("nan")


def recovery_mask(events: Sequence[FaultEvent], n: int, hours: int) -> B:
    """Hours in [end, end + hours) after each FAULT that are not themselves fault hours."""
    m = np.zeros(n, bool)
    for ev in events:
        if ev.is_fault:
            m[max(ev.end_idx, 0):min(ev.end_idx + hours, n)] = True
    return m


def false_positive_breakdown(alarm: B, label: B, normal_event: B, recovery: B) -> dict[str, int]:
    """Where false-positive alarm hours fall."""
    fp = np.asarray(alarm, bool) & ~np.asarray(label, bool)
    return {"fp_hours": int(fp.sum()), "fp_in_normal_event": int((fp & normal_event).sum()),
            "fp_in_post_fault_recovery": int((fp & recovery & ~normal_event).sum()),
            "fp_elsewhere": int((fp & ~recovery & ~normal_event).sum())}
