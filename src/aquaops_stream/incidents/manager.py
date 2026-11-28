"""Stateful incident generation for one stream (facility + cooling system).

Three independent incident slots per stream:

* ``detector``      opened when the P0 detector alarm starts, classified by ``rules``;
* ``thermal``       opened while the reported supply temperature exceeds its setpoint;
* ``data_quality``  opened on gaps, late events or rejected messages for the stream.

An incident is ``open`` while its condition holds and becomes
``cleared_pending_review`` after ``CLEAR_AFTER_H`` consecutive hours without it.
Only a person can move it to ``acknowledged`` or ``closed`` (dashboard). The state
is JSON and is checkpointed with the detector state, so a restart neither loses
nor duplicates incidents; incident ids are deterministic.
"""
from __future__ import annotations

import hashlib
from collections import deque
from datetime import datetime
from typing import Any, Mapping

from aquaops_stream.contracts.telemetry import iso
from aquaops_stream.detection.streaming import ScoreResult
from aquaops_stream.incidents import rules

CLEAR_AFTER_H = {"detector": 6, "thermal": 3, "data_quality": 24}
WATER_HISTORY_H = rules.TREND_WINDOW_H
SUPPORT_FIELDS = ("p_it_kw", "makeup_kg_h", "blowdown_kg_h", "blowdown_cmd_kg_h", "conductivity_us_cm", "t_db_c", "t_wb_c",
                  "rh_pct", "t_supply_c", "supply_setpoint_c", "supply_shortfall_c")


def incident_id(stream_key: str, category: str, first: datetime) -> str:
    return "INC-" + hashlib.sha256(f"{stream_key}|{category}|{iso(first)}".encode()).hexdigest()[:20]


def _support(ev: Mapping[str, Any]) -> dict[str, Any]:
    return {k: ev.get(k) for k in SUPPORT_FIELDS}


class IncidentManager:
    def __init__(self, stream_key: str, facility_id: str, site: str, mode: str, state: dict[str, Any] | None = None):
        self.key, self.facility_id, self.site, self.mode = stream_key, facility_id, site, mode
        st = state or {}
        self.open: dict[str, dict[str, Any]] = st.get("open", {})
        self.water_hist: deque = deque(st.get("water_hist", []), maxlen=WATER_HISTORY_H)

    def to_json(self) -> dict[str, Any]:
        return {"open": self.open, "water_hist": list(self.water_hist)}

    # ------------------------------------------------------------------ helpers
    def _new(self, slot: str, category: str, t: datetime, severity: str, evidence: dict[str, Any],
             detector_version: str | None, peak: float | None) -> dict[str, Any]:
        inc = {"incident_id": incident_id(self.key, category, t), "slot": slot, "facility_id": self.facility_id, "site": self.site,
               "cooling_mode": self.mode, "category": category, "title": rules.CATEGORIES[category], "severity": severity,
               "status": "open", "first_observed": iso(t), "last_observed": iso(t), "cleared_at": None, "hours_active": 1,
               "quiet_h": 0, "peak_score": peak, "detector_version": detector_version, "evidence": evidence,
               "recommendations": rules.recommendations(category)}
        self.open[slot] = inc
        return inc

    def _row(self, inc: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in inc.items() if k not in ("slot", "quiet_h")}

    def _tick_quiet(self, slot: str, t: datetime, out: list[dict[str, Any]], alerts: list[dict[str, Any]]) -> None:
        inc = self.open.get(slot)
        if not inc:
            return
        inc["quiet_h"] += 1
        if inc["quiet_h"] >= CLEAR_AFTER_H[slot]:
            inc["status"] = "cleared_pending_review"
            inc["cleared_at"] = iso(t)
            out.append(self._row(inc))
            alerts.append(self._alert(inc, "cleared"))
            del self.open[slot]

    def _alert(self, inc: dict[str, Any], action: str) -> dict[str, Any]:
        return {"alert_type": f"incident_{action}", "incident_id": inc["incident_id"], "category": inc["category"],
                "title": inc["title"], "severity": inc["severity"], "status": inc["status"], "facility_id": inc["facility_id"],
                "site": inc["site"], "cooling_mode": inc["cooling_mode"], "first_observed": inc["first_observed"],
                "last_observed": inc["last_observed"], "synthetic": True, "requires_human_approval": True,
                "automated_action_taken": False}

    # ------------------------------------------------------------------ inputs
    def on_score(self, ev: Mapping[str, Any], t: datetime, r: ScoreResult, threshold: float, detector_version: str,
                 e_hat: float, d_hat: float, persistence_h: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Update detector and thermal slots with one scored, in-order event. Returns (incident rows, alerts)."""
        out: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        self.water_hist.append(r.water_component_kg_h if r.water_component_kg_h == r.water_component_kg_h else None)
        # detector slot
        inc = self.open.get("detector")
        if r.alarm:
            if inc is None:
                cat, rule, diag = rules.classify_detector_alarm(r.dominant, r.z_water, list(self.water_hist))
                evidence = {
                    "classification_rule": rule, "classification_diagnostics": diag, "dominant_residual": r.dominant,
                    "calibrated_threshold": threshold, "persistence_h": persistence_h, "onset_score": r.score,
                    "onset_residuals": r.residuals(), "peak_residuals": r.residuals(),
                    "modelled_evaporation_kg_h": e_hat, "modelled_drift_kg_h": d_hat,
                    "onset_measurements": _support(ev), "peak_measurements": _support(ev),
                    "caveat": "Detector evidence is a physics residual on simulated telemetry, not a confirmed physical fault.",
                }
                inc = self._new("detector", cat, t, rules.severity_for_score(r.score, threshold, cat), evidence, detector_version, r.score)
                out.append(self._row(inc))
                alerts.append(self._alert(inc, "opened"))
            else:
                inc["last_observed"], inc["quiet_h"] = iso(t), 0
                inc["hours_active"] += 1
                if r.score > (inc["peak_score"] or 0):
                    inc["peak_score"] = r.score
                    inc["evidence"]["peak_residuals"] = r.residuals()
                    inc["evidence"]["peak_measurements"] = _support(ev)
                    sev = rules.severity_for_score(r.score, threshold, inc["category"])
                    if sev != inc["severity"] and ["low", "medium", "high"].index(sev) > ["low", "medium", "high"].index(inc["severity"]):
                        inc["severity"] = sev
                        alerts.append(self._alert(inc, "escalated"))
                out.append(self._row(inc))
        else:
            self._tick_quiet("detector", t, out, alerts)
        # thermal slot (reported BMS values)
        short = ev.get("supply_shortfall_c") or 0.0
        infeasible = ev.get("thermal_feasible") is False or short > 0
        inc = self.open.get("thermal")
        if infeasible:
            if inc is None:
                evidence = {"onset_shortfall_k": short, "peak_shortfall_k": short, "onset_measurements": _support(ev),
                            "source": "reported supply temperature versus setpoint (simulated BMS values)"}
                inc = self._new("thermal", "thermal_supply_violation", t, rules.severity_for_shortfall(short), evidence, None, short)
                out.append(self._row(inc))
                alerts.append(self._alert(inc, "opened"))
            else:
                inc["last_observed"], inc["quiet_h"] = iso(t), 0
                inc["hours_active"] += 1
                if short > (inc["peak_score"] or 0):
                    inc["peak_score"] = short
                    inc["evidence"]["peak_shortfall_k"] = short
                    inc["severity"] = max(inc["severity"], rules.severity_for_shortfall(short), key=["low", "medium", "high"].index)
                out.append(self._row(inc))
        else:
            self._tick_quiet("thermal", t, out, alerts)
        # data-quality signals for this hour arrive before the score, so a clean hour advances the quiet count
        self._tick_quiet("data_quality", t, out, alerts)
        return out, alerts

    def on_data_quality(self, t: datetime, category: str, reason: str, detail: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        out: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        inc = self.open.get("data_quality")
        if inc is None:
            evidence = {"signals": {f"{category}:{reason}": 1}, "first_detail": detail[:300]}
            inc = self._new("data_quality", "data_quality", t, "medium" if category in ("gap", "rejected") else "low",
                            evidence, None, None)
            alerts.append(self._alert(inc, "opened"))
        else:
            sig = inc["evidence"]["signals"]
            sig[f"{category}:{reason}"] = sig.get(f"{category}:{reason}", 0) + 1
            inc["last_observed"] = max(inc["last_observed"], iso(t))
            inc["hours_active"] += 1
            inc["quiet_h"] = 0
        out.append(self._row(inc))
        return out, alerts
