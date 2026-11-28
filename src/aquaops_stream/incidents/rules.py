"""Explainable incident classification and operator recommendations.

The detector reports an abnormal physics residual. It does not observe a leak,
a meter fault or a valve position directly, so each category below is worded
as what the evidence is CONSISTENT WITH, and every recommendation is an
investigation step for a person to approve. Nothing here, or anywhere in
AQUAOPS, actuates equipment.

Classification at alarm onset (first matching rule):

1. dominant residual = valve        -> blowdown_valve_abnormality
2. dominant residual = conductivity -> conductivity_deviation
3. dominant residual = water, z < 0 -> water_balance_anomaly (makeup below modelled demand)
4. dominant residual = water, z > 0 and the water residual over the preceding
   48 h is better explained by a straight line than by a single step
   (sum of squared errors)            -> makeup_meter_drift
5. otherwise (step-like rise)         -> potential_cooling_water_leak

Rules 4/5 were fixed before looking at the 2024 fault replay; their accuracy on
the fault-injected replay is reported, not tuned (``evaluation.fault_replay``).
"""
from __future__ import annotations

from typing import Any, Sequence

import numpy as np

CATEGORIES = {
    "water_balance_anomaly": "Water-balance anomaly",
    "potential_cooling_water_leak": "Potential cooling-water leak (unconfirmed)",
    "makeup_meter_drift": "Suspected makeup meter drift",
    "blowdown_valve_abnormality": "Blowdown valve abnormality",
    "conductivity_deviation": "Conductivity deviation",
    "thermal_supply_violation": "Thermal supply-temperature violation",
    "data_quality": "Data-quality or sensor communication problem",
}

TREND_WINDOW_H = 48
MIN_TREND_SAMPLES = 24

APPROVAL = {"approval_required": True, "approval_status": "pending_human_review",
            "automated_action": "none - AQUAOPS is monitoring and decision support only"}

RECOMMENDATIONS: dict[str, list[str]] = {
    "potential_cooling_water_leak": [
        "Confirm the makeup-minus-blowdown excess against an independent reading (portable ultrasonic meter or basin level trend).",
        "Walk down the tower basin, overflow, drain valves and accessible make-up and return piping for visible loss.",
        "Check that no planned drain-down, filling or maintenance activity explains the extra makeup.",
        "Only after on-site confirmation, decide on isolation or repair through the site's normal change process.",
    ],
    "makeup_meter_drift": [
        "Compare the makeup meter with a reference measurement or the utility meter over the same period.",
        "Review the meter's calibration and maintenance history; check for fouling or air entrainment.",
        "Treat water-balance alarms on this stream as lower confidence until the meter is verified.",
    ],
    "water_balance_anomaly": [
        "Check whether an unmetered supply or bypass is feeding the basin, or whether the makeup meter is under-reading.",
        "Review the evaporation model inputs (IT load, dry/wet-bulb sensors) for faults during the alarm window.",
        "Compare with neighbouring days of similar weather and load before drawing conclusions.",
    ],
    "blowdown_valve_abnormality": [
        "Compare the blowdown flow reading with the controller command and the valve position indication on site.",
        "Inspect the blowdown valve and actuator for sticking, passing or blockage; check the strainer.",
        "Review conductivity: a stuck-closed valve raises it, a stuck-open valve lowers it and wastes water.",
    ],
    "conductivity_deviation": [
        "Verify the conductivity probe with a hand-held meter and check its last calibration.",
        "Check blowdown operation and chemical dosing; high cycles of concentration raise scaling risk.",
        "Ask the water-treatment provider to review the trend before changing any setpoint.",
    ],
    "thermal_supply_violation": [
        "Confirm the supply temperature with an independent sensor and check IT inlet temperatures.",
        "Review heat-rejection capacity versus current wet-bulb and dry-bulb conditions.",
        "Escalate to the facility operator to decide on any load or setpoint change; AQUAOPS does not change setpoints.",
    ],
    "data_quality": [
        "Check the telemetry gateway, network path and sensor communication status for this stream.",
        "Inspect the dead-letter queue for rejected messages and their rejection reasons.",
        "Treat detector output on this stream as lower confidence until data flow is normal.",
    ],
}

INTERPRETATION = {
    "potential_cooling_water_leak": "Metered makeup exceeds blowdown plus modelled evaporation and drift by more than the calibrated "
                                    "threshold, with a step-like onset. This is consistent with an unaccounted water loss such as a "
                                    "leak, but it is a residual, not a confirmed physical leak.",
    "makeup_meter_drift": "The water-balance residual rose gradually, which is more consistent with a drifting makeup meter than a "
                          "sudden loss. It may still be a slowly growing leak.",
    "water_balance_anomaly": "Metered makeup is lower than the modelled demand. Possible causes include meter under-reading, an "
                             "unmetered supply, or evaporation-model bias.",
    "blowdown_valve_abnormality": "Measured blowdown departs from the controller command beyond the calibrated threshold.",
    "conductivity_deviation": "Basin conductivity is above the setpoint beyond the calibrated threshold (scaling risk).",
    "thermal_supply_violation": "The cooling plant cannot hold the supply setpoint under current weather and load.",
    "data_quality": "Telemetry for this stream is missing, late or rejected, so monitoring coverage is reduced.",
}


def recommendations(category: str) -> dict[str, Any]:
    return {"steps": [{"order": i + 1, "action": s} for i, s in enumerate(RECOMMENDATIONS[category])],
            "interpretation": INTERPRETATION[category], **APPROVAL}


def trend_or_step(y: Sequence[float]) -> tuple[str, dict[str, float]]:
    """Compare a straight-line fit with the best single-step fit (SSE). Returns ('trend'|'step'|'unknown', diagnostics)."""
    a = np.asarray([v for v in y if v is not None and np.isfinite(v)], float)
    if len(a) < MIN_TREND_SAMPLES:
        return "unknown", {"n": float(len(a))}
    x = np.arange(len(a), dtype=float)
    coef = np.polyfit(x, a, 1)
    sse_lin = float(np.sum((a - np.polyval(coef, x)) ** 2))
    best = np.inf
    for k in range(4, len(a) - 4):
        l, r = a[:k], a[k:]
        best = min(best, float(np.sum((l - l.mean()) ** 2) + np.sum((r - r.mean()) ** 2)))
    kind = "trend" if sse_lin <= best else "step"
    return kind, {"n": float(len(a)), "sse_linear": sse_lin, "sse_step": best, "slope_kg_h_per_h": float(coef[0])}


def classify_detector_alarm(dominant: str | None, z_water: float, water_history: Sequence[float]) -> tuple[str, str, dict[str, float]]:
    """Return (category, rule description, diagnostics) for an alarm onset."""
    if dominant == "valve":
        return "blowdown_valve_abnormality", "rule 1: valve-consistency residual dominates", {}
    if dominant == "cond":
        return "conductivity_deviation", "rule 2: conductivity residual dominates", {}
    if z_water is not None and np.isfinite(z_water) and z_water < 0:
        return "water_balance_anomaly", "rule 3: water-balance residual dominates and is negative", {}
    kind, diag = trend_or_step(list(water_history)[-TREND_WINDOW_H:])
    if kind == "trend":
        return "makeup_meter_drift", "rule 4: positive water residual, gradual (linear fit beats step fit over 48 h)", diag
    return "potential_cooling_water_leak", f"rule 5: positive water residual, step-like onset ({kind})", diag


def severity_for_score(score: float, threshold: float, category: str) -> str:
    r = score / threshold if threshold > 0 and np.isfinite(score) else 1.0
    sev = "high" if r >= 3 else "medium" if r >= 1.5 else "low"
    if category == "potential_cooling_water_leak" and sev == "low":
        sev = "medium"
    return sev


def severity_for_shortfall(k: float) -> str:
    return "high" if k >= 2.0 else "medium" if k >= 0.5 else "low"
