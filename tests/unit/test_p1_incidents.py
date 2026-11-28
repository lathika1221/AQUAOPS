"""Incident classification rules and lifecycle."""
from __future__ import annotations

from datetime import timedelta

import numpy as np

from aquaops_stream.detection.streaming import ScoreResult
from aquaops_stream.incidents import rules
from aquaops_stream.incidents.manager import CLEAR_AFTER_H, IncidentManager, incident_id
from p1_helpers import T0, make_event


def sr(i, alarm, score=5.0, dominant="water", zw=5.0, water=1000.0):
    return ScoreResult(T0 + timedelta(hours=i), score, alarm, "alarm" if alarm else "normal", True, zw, 0.1, 0.1, water, 0.0,
                       water, dominant, i + 1, 0)


def test_classification_rules():
    step = [0.0] * 24 + [1000.0] * 24
    ramp = list(np.linspace(0, 1000, 48))
    assert rules.classify_detector_alarm("valve", 0.0, step)[0] == "blowdown_valve_abnormality"
    assert rules.classify_detector_alarm("cond", 0.0, step)[0] == "conductivity_deviation"
    assert rules.classify_detector_alarm("water", -4.0, step)[0] == "water_balance_anomaly"
    assert rules.classify_detector_alarm("water", 4.0, step)[0] == "potential_cooling_water_leak"
    assert rules.classify_detector_alarm("water", 4.0, ramp)[0] == "makeup_meter_drift"
    assert rules.classify_detector_alarm("water", 4.0, [1.0] * 5)[0] == "potential_cooling_water_leak"   # too little history


def test_recommendations_are_advisory():
    for cat in rules.CATEGORIES:
        r = rules.recommendations(cat)
        assert r["approval_required"] is True and r["approval_status"] == "pending_human_review"
        assert r["automated_action"].startswith("none")
        assert len(r["steps"]) >= 3
    assert "not a confirmed physical leak" in rules.INTERPRETATION["potential_cooling_water_leak"]


def test_incident_lifecycle_and_deterministic_id():
    m = IncidentManager("k", "sim-x", "chennai", "chiller_tower")
    ev = make_event(0)
    rows, alerts = [], []
    for i in range(5):
        r, a = m.on_score(ev, T0 + timedelta(hours=i), sr(i, True, score=5 + i), 3.0, "v1", 9000.0, 1.0, 3)
        rows += r
        alerts += a
    inc = rows[-1]
    assert inc["incident_id"] == incident_id("k", "potential_cooling_water_leak", T0)
    assert inc["status"] == "open" and inc["hours_active"] == 5 and inc["peak_score"] == 9.0
    assert inc["evidence"]["caveat"].startswith("Detector evidence is a physics residual")
    for i in range(5, 5 + CLEAR_AFTER_H["detector"]):
        r, a = m.on_score(ev, T0 + timedelta(hours=i), sr(i, False), 3.0, "v1", 9000.0, 1.0, 3)
        rows += r
        alerts += a
    assert rows[-1]["status"] == "cleared_pending_review"
    assert [a["alert_type"] for a in alerts].count("incident_opened") == 1
    assert alerts[-1]["alert_type"] == "incident_cleared" and alerts[-1]["automated_action_taken"] is False
    assert "detector" not in m.open


def test_state_roundtrip_mid_incident():
    m = IncidentManager("k", "sim-x", "chennai", "chiller_tower")
    m.on_score(make_event(0), T0, sr(0, True), 3.0, "v1", 9000.0, 1.0, 3)
    m2 = IncidentManager("k", "sim-x", "chennai", "chiller_tower", m.to_json())
    rows, alerts = m2.on_score(make_event(1), T0 + timedelta(hours=1), sr(1, True), 3.0, "v1", 9000.0, 1.0, 3)
    assert rows[0]["hours_active"] == 2 and not alerts          # continues the same incident, no new "opened" alert


def test_thermal_violation_incident():
    m = IncidentManager("k", "sim-x", "phoenix", "warm_water")
    ev = make_event(0, site="phoenix", mode="warm_water", thermal_feasible=False, supply_shortfall_c=2.5, t_supply_c=34.5,
                    supply_setpoint_c=32.0)
    rows, alerts = m.on_score(ev, T0, sr(0, False), 3.0, "v1", 9000.0, 1.0, 3)
    assert rows[0]["category"] == "thermal_supply_violation" and rows[0]["severity"] == "high"
    assert alerts[0]["alert_type"] == "incident_opened"
