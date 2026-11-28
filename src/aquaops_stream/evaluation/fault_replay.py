"""Offline evaluation of a completed replay, read back from TimescaleDB.

    python -m aquaops_stream.evaluation.fault_replay

Ground-truth labels (events_<site>_<mode>.csv) are read HERE ONLY, after the
stream has been processed; the consumer never sees them. Outputs (reports/p1/):

* stream_db_vs_batch.csv       stored streaming scores vs the P0 batch detector on the same rows
* fault_replay_by_event.csv    per injected event: detected / delay (P1 stream) next to P0 batch results
* fault_replay_summary.csv     detection rate, mean delay, false alarms per 30 d (P1 vs P0)
* incident_classification.csv  incident category vs injected fault type
* thresholds_p1_vs_p0.csv      calibrated thresholds
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from aquaops_stream import p0
from aquaops_stream.contracts.telemetry import facility_id
from aquaops_stream.detection.equivalence import ABS_TOL, REL_TOL, batch_scores
from aquaops_stream.detection.model import load_model
from aquaops_stream.processing.features import EVENT_TO_P0, features_from_columns
from aquaops_stream.replay.datasets import MEAS_MAP, StreamSpec, load_frame, load_labels
from aquaops_stream.settings import MODES, ROOT, SITES, DbSettings
from aquaops_stream.storage.db import connect

OUT = ROOT / "reports" / "p1"


def _stored(conn: Any, fid: str, mode: str, version: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("SELECT event_time, anomaly_score, alarm, anomaly_status FROM anomaly_scores "
                    "WHERE facility_id=%s AND cooling_mode=%s AND detector_version=%s ORDER BY event_time", (fid, mode, version))
        rows = cur.fetchall()
    conn.rollback()
    df = pd.DataFrame(rows, columns=["event_time", "score", "alarm", "status"])
    df["score"] = df.score.astype(float)
    return df


def _incidents(conn: Any, fid: str, mode: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute("SELECT incident_id, category, severity, first_observed, last_observed FROM anomaly_incidents "
                    "WHERE facility_id=%s AND cooling_mode=%s ORDER BY first_observed", (fid, mode))
        rows = cur.fetchall()
    conn.rollback()
    return pd.DataFrame(rows, columns=["incident_id", "category", "severity", "first_observed", "last_observed"])


def evaluate(conn: Any, start: str, end: str) -> dict[str, pd.DataFrame]:
    cfg = p0.load_cfg()
    fac = p0.facility(cfg)
    grace = int(cfg["detection"]["event_grace_h"])
    t0 = pd.Timestamp(start, tz="UTC")
    hours = pd.date_range(t0, pd.Timestamp(end, tz="UTC"), freq="h")
    p0_events = pd.read_csv(ROOT / "reports" / "detection_by_event.csv")
    p0_events = p0_events[p0_events.detector == "physics_residual"]
    p0_fa = pd.read_csv(ROOT / "reports" / "false_alarms_clean_test.csv")
    p0_fa = p0_fa[(p0_fa.detector == "physics_residual") & (p0_fa.scenario == "typical") & (p0_fa.rep == 0)]
    p0_pm = pd.read_csv(ROOT / "reports" / "detection_point_metrics.csv")
    p0_pm = p0_pm[p0_pm.detector == "physics_residual"]
    eq_rows, ev_rows, sum_rows, cls_rows, thr_rows = [], [], [], [], []
    for site in SITES:
        for mode in MODES:
            model = load_model(site, mode)
            meta = dict(model.metadata)
            thr_rows.append({"site": site, "mode": mode, "p1_threshold": model.threshold,
                             "p0_threshold": meta.get("p0_batch_threshold_reference"), "detector_version": model.detector_version})
            alarms: dict[str, np.ndarray] = {}
            for variant in ("clean", "fault_injected"):
                fid = facility_id(site, variant)
                st = _stored(conn, fid, mode, model.detector_version)
                if st.empty:
                    continue
                # equivalence of stored scores with the batch detector on the same dataset rows
                df = load_frame(StreamSpec(site, mode, variant), start, end)
                cols = {k: df[v].to_numpy(float) for k, v in MEAS_MAP.items() if k in EVENT_TO_P0}
                bs, ba, _ = batch_scores(model, features_from_columns(cols, mode, fac))
                bt = pd.DatetimeIndex(df.time_utc).tz_localize("UTC")
                m = pd.DataFrame({"event_time": bt, "b_score": bs, "b_alarm": ba}).merge(st, on="event_time", how="left")
                both = m.b_score.notna() & m.score.notna()
                diff = (m.b_score - m.score).abs()[both]
                tol = ABS_TOL + REL_TOL * m.b_score.abs()[both]
                eq_rows.append({"site": site, "mode": mode, "variant": variant, "rows_in_dataset": len(m), "rows_stored": len(st),
                                "rows_scored_both": int(both.sum()), "max_abs_score_diff": float(diff.max()) if len(diff) else np.nan,
                                "n_outside_tolerance": int((diff > tol).sum()),
                                "alarm_mismatches": int((m.b_alarm != m.alarm.fillna(False).astype(bool)).sum()),
                                "undefined_positions_identical": bool((m.b_score.isna() == m.score.isna()).all()),
                                "complete_stream": len(st) == len(m)})
                a = pd.Series(False, index=hours)
                a.loc[pd.DatetimeIndex(st.event_time[st.alarm.astype(bool)])] = True
                alarms[variant] = a.to_numpy()
            if "fault_injected" not in alarms:
                continue
            labels = load_labels(site, mode)
            te0 = int(labels.start_idx.min() - (labels.start_time_utc.min() - pd.Timestamp(start)).total_seconds() // 3600)
            evs = [p0.FaultEvent(r.event_id, r.fault_type, int(r.start_idx) - te0, int(r.end_idx) - te0, float(r.severity), bool(r.is_fault))
                   for r in labels.itertuples()]
            er, summ = p0.p0_metrics.event_metrics(alarms["fault_injected"], evs, grace)
            ref = p0_events[(p0_events.site == site) & (p0_events["mode"] == mode)].set_index("event_id")
            for r in er.itertuples():
                pr = ref.loc[r.event_id] if r.event_id in ref.index else None
                ev_rows.append({"site": site, "mode": mode, "event_id": r.event_id, "fault_type": r.fault_type, "is_fault": r.is_fault,
                                "severity": r.severity, "severity_units": r.severity_units, "duration_h": r.duration_h,
                                "detected_p1": r.detected, "delay_h_p1": r.delay_h, "alarm_during_event_p1": r.alarm_during_event,
                                "detected_p0": bool(pr.detected) if pr is not None else None,
                                "delay_h_p0": float(pr.delay_h) if pr is not None else None})
            faults = er[er.is_fault]
            pm = p0_pm[(p0_pm.site == site) & (p0_pm["mode"] == mode)]
            fa_clean = p0.p0_metrics.false_alarms_per_30d(alarms["clean"]) if "clean" in alarms else np.nan
            p0f = p0_fa[(p0_fa.site == site) & (p0_fa["mode"] == mode)]
            sub = [e for e in ev_rows if e["site"] == site and e["mode"] == mode and e["is_fault"]]
            sum_rows.append({
                "site": site, "mode": mode, "n_faults": len(faults),
                "detected_p1": int(faults.detected.sum()), "detected_p0": int(sum(bool(e["detected_p0"]) for e in sub)),
                "mean_delay_h_p1": float(faults.delay_h.mean()), "mean_delay_h_p0": float(np.nanmean([e["delay_h_p0"] for e in sub])),
                "false_alarms_per_30d_eval_p1": summ["false_alarms_per_30d"],
                "false_alarms_per_30d_eval_p0": float(pm.false_alarms_per_30d.iloc[0]) if len(pm) else np.nan,
                "false_alarms_per_30d_clean_p1": fa_clean,
                "false_alarms_per_30d_clean_p0": float(p0f.false_alarms_per_30d_clean_test.iloc[0]) if len(p0f) else np.nan,
            })
            inc = _incidents(conn, facility_id(site, "fault_injected"), mode)
            inc = inc[inc.category.isin(["potential_cooling_water_leak", "makeup_meter_drift", "water_balance_anomaly",
                                         "blowdown_valve_abnormality", "conductivity_deviation"])]
            used = set()
            for r in labels.itertuples():
                s = pd.Timestamp(r.start_time_utc, tz="UTC")
                e = pd.Timestamp(r.end_time_utc, tz="UTC") + pd.Timedelta(hours=grace)
                hit = inc[(inc.first_observed >= s) & (inc.first_observed < e)]
                used |= set(hit.incident_id)
                cls_rows.append({"site": site, "mode": mode, "event_id": r.event_id, "injected_type": r.fault_type,
                                 "is_fault": r.is_fault, "first_incident_category": hit.category.iloc[0] if len(hit) else "none",
                                 "n_incidents_started": len(hit)})
            for r in inc[~inc.incident_id.isin(used)].itertuples():
                cls_rows.append({"site": site, "mode": mode, "event_id": None, "injected_type": "no_injected_event",
                                 "is_fault": False, "first_incident_category": r.category, "n_incidents_started": 1})
    eq = pd.DataFrame(eq_rows)
    return {"stream_db_vs_batch": eq, "fault_replay_by_event": pd.DataFrame(ev_rows), "fault_replay_summary": pd.DataFrame(sum_rows),
            "incident_classification_detail": pd.DataFrame(cls_rows), "thresholds_p1_vs_p0": pd.DataFrame(thr_rows)}


def main() -> None:
    cfg = p0.load_cfg()
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.evaluation.fault_replay")
    ap.add_argument("--start", default=cfg["splits"]["test"][0])
    ap.add_argument("--end", default=cfg["splits"]["test"][1])
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    conn = connect(DbSettings.from_env("app"))
    res = evaluate(conn, a.start, a.end)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in res.items():
        df.to_csv(out / f"{name}.csv", index=False)
    d = res["incident_classification_detail"]
    if len(d):
        ct = pd.crosstab(d.injected_type, d.first_incident_category).reset_index()
        ct.to_csv(out / "incident_classification.csv", index=False)
        print(ct.to_string(index=False))
    s = res["fault_replay_summary"]
    print(s.to_string(index=False))
    print(res["stream_db_vs_batch"].to_string(index=False))
    totals = {"faults": int(s.n_faults.sum()), "detected_p1": int(s.detected_p1.sum()), "detected_p0": int(s.detected_p0.sum())} if len(s) else {}
    (out / "fault_replay_totals.json").write_text(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
