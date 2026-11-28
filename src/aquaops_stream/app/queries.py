"""Dashboard data access (read-only, except recording a human incident acknowledgement).

Every function takes an open psycopg connection and returns a pandas DataFrame
or a dict, so the dashboard holds no SQL and these functions can be tested
against a real TimescaleDB. Times are UTC. All rows describe SIMULATED facilities.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg

from aquaops_stream.settings import ROOT

SIM_LABEL = ("SIMULATED FACILITY DATA: synthetic telemetry from the AQUAOPS P0 simulator driven by real ERA5 weather. "
             "These are not measurements from a real data centre. Monitoring and decision support only: "
             "AQUAOPS never controls cooling equipment.")


def _df(conn: psycopg.Connection, q: str, params: tuple | dict | None = None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(q, params)  # type: ignore[arg-type]
        cols = [d.name for d in cur.description] if cur.description else []
        rows = cur.fetchall()
    conn.rollback()            # read-only use: never leave a transaction open
    return pd.DataFrame(rows, columns=cols)


def streams(conn: psycopg.Connection) -> pd.DataFrame:
    """One row per monitored stream with its data range (from checkpoints, cheap)."""
    return _df(conn, """
        SELECT split_part(stream_key, '|', 1) AS facility_id, split_part(stream_key, '|', 2) AS cooling_mode,
               detector_version, events_applied, last_event_time, updated_at
        FROM pipeline_checkpoints ORDER BY 1, 2""")


def data_range(conn: psycopg.Connection) -> tuple[datetime | None, datetime | None]:
    d = _df(conn, "SELECT min(event_time) AS lo, max(event_time) AS hi FROM telemetry_events")
    return (d.lo.iloc[0], d.hi.iloc[0]) if len(d) else (None, None)


def overview(conn: psycopg.Connection, window_days: int = 30) -> pd.DataFrame:
    """Per stream KPIs over the last ``window_days`` of SIMULATED time before each stream's latest event."""
    return _df(conn, """
        WITH last AS (
            SELECT facility_id, cooling_mode, max(event_time) AS latest FROM telemetry_events GROUP BY 1, 2)
        SELECT t.facility_id, t.site, t.cooling_mode, l.latest AS latest_event_time,
               max(t.processed_time) AS latest_processed_time,
               sum(t.makeup_kg_h) / 1000.0 AS withdrawal_m3,
               sum(t.makeup_kg_h - t.blowdown_kg_h) / 1000.0 AS net_consumption_m3,
               sum(t.makeup_kg_h - t.blowdown_kg_h) / NULLIF(sum(t.p_it_kw), 0) AS consumptive_l_per_kwh_it,
               sum(t.makeup_kg_h) / NULLIF(sum(t.p_it_kw), 0) AS withdrawal_l_per_kwh_it,
               sum(t.cooling_power_kw) / 1000.0 AS cooling_energy_mwh,
               (sum(t.p_it_kw) + sum(t.cooling_power_kw)) / NULLIF(sum(t.p_it_kw), 0) AS cooling_pue_proxy,
               count(*) FILTER (WHERE t.thermal_feasible = false) AS thermal_violation_hours,
               count(*) AS hours
        FROM telemetry_events t JOIN last l USING (facility_id, cooling_mode)
        WHERE t.event_time > l.latest - make_interval(days => %s)
        GROUP BY t.facility_id, t.site, t.cooling_mode, l.latest
        ORDER BY t.site, t.cooling_mode, t.facility_id""", (window_days,))


def incident_counts(conn: psycopg.Connection) -> pd.DataFrame:
    return _df(conn, """
        SELECT status, category, severity, count(*) AS n FROM anomaly_incidents GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""")


def bucket_for(start: datetime, end: datetime) -> str:
    span = end - start
    if span <= timedelta(days=21):
        return "1 hour"
    if span <= timedelta(days=120):
        return "6 hours"
    return "1 day"


def site_timeseries(conn: psycopg.Connection, facility_id: str, mode: str, start: datetime, end: datetime,
                    bucket: str | None = None) -> pd.DataFrame:
    """Telemetry joined with detector output, bucketed for long ranges (averages of hourly rates)."""
    b = bucket or bucket_for(start, end)
    return _df(conn, """
        SELECT time_bucket(%s::interval, t.event_time) AS time,
               avg(t.t_db_c) AS t_db_c, avg(t.t_wb_c) AS t_wb_c, avg(t.rh_pct) AS rh_pct,
               avg(t.t_supply_c) AS t_supply_c, avg(t.supply_setpoint_c) AS supply_setpoint_c,
               max(t.supply_shortfall_c) AS supply_shortfall_c, bool_and(t.thermal_feasible) AS thermal_feasible,
               avg(t.p_it_kw) AS p_it_kw, avg(t.makeup_kg_h) AS makeup_kg_h, avg(t.blowdown_kg_h) AS blowdown_kg_h,
               avg(t.blowdown_cmd_kg_h) AS blowdown_cmd_kg_h, avg(t.conductivity_us_cm) AS conductivity_us_cm,
               avg(t.makeup_kg_h - t.blowdown_kg_h) AS net_consumption_kg_h,
               avg(t.cooling_power_kw) AS cooling_power_kw, avg(t.w_compressor_kw) AS w_compressor_kw,
               avg(coalesce(t.p_tower_fan_kw, 0) + coalesce(t.p_dry_fan_kw, 0)) AS fan_kw,
               avg(coalesce(t.p_chw_pump_kw, 0) + coalesce(t.p_cw_pump_kw, 0)) AS pump_kw,
               avg(s.e_hat_kg_h) AS evaporation_model_kg_h, avg(s.d_hat_kg_h) AS drift_model_kg_h,
               max(s.anomaly_score) AS anomaly_score, max(s.calibrated_threshold) AS threshold,
               bool_or(s.alarm) AS alarm, count(*) AS n
        FROM telemetry_events t
        LEFT JOIN anomaly_scores s ON s.event_id = t.event_id AND s.event_time = t.event_time
        WHERE t.facility_id = %s AND t.cooling_mode = %s AND t.event_time >= %s AND t.event_time <= %s
        GROUP BY 1 ORDER BY 1""", (b, facility_id, mode, start, end))


def scores(conn: psycopg.Connection, facility_id: str, mode: str, start: datetime, end: datetime) -> pd.DataFrame:
    return _df(conn, """
        SELECT event_time, anomaly_score, calibrated_threshold, anomaly_status, alarm, dominant_residual,
               (residuals->>'z_water')::float AS z_water, (residuals->>'z_valve')::float AS z_valve,
               (residuals->>'z_cond')::float AS z_cond, data_quality_status, detector_version
        FROM anomaly_scores WHERE facility_id = %s AND cooling_mode = %s AND event_time BETWEEN %s AND %s
        ORDER BY event_time""", (facility_id, mode, start, end))


def incidents(conn: psycopg.Connection, statuses: list[str] | None = None, site: str | None = None, mode: str | None = None,
              facility_id: str | None = None, limit: int = 500) -> pd.DataFrame:
    where, params = ["true"], []
    if statuses:
        where.append("status = ANY(%s)")
        params.append(statuses)
    if site:
        where.append("site = %s")
        params.append(site)
    if mode:
        where.append("cooling_mode = %s")
        params.append(mode)
    if facility_id:
        where.append("facility_id = %s")
        params.append(facility_id)
    params.append(limit)
    return _df(conn, f"""
        SELECT incident_id, facility_id, site, cooling_mode, category, title, severity, status, first_observed, last_observed,
               cleared_at, hours_active, peak_score, detector_version, acknowledged_by, acknowledged_at, synthetic
        FROM anomaly_incidents WHERE {' AND '.join(where)} ORDER BY first_observed DESC LIMIT %s""", tuple(params))


def incident(conn: psycopg.Connection, incident_id: str) -> dict[str, Any] | None:
    d = _df(conn, "SELECT * FROM anomaly_incidents WHERE incident_id = %s", (incident_id,))
    return d.iloc[0].to_dict() if len(d) else None


def acknowledge_incident(conn: psycopg.Connection, incident_id: str, operator: str, note: str, close: bool = False) -> bool:
    """Record a human review. This changes only the incident record; it triggers no equipment action."""
    if not operator.strip():
        raise ValueError("operator name is required")
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("""UPDATE anomaly_incidents SET status = %s, acknowledged_by = %s, acknowledged_at = now(),
                       operator_note = %s, updated_at = now() WHERE incident_id = %s""",
                    ("closed" if close else "acknowledged", operator.strip()[:80], note.strip()[:2000], incident_id))
        return cur.rowcount == 1


def pipeline_summary(conn: psycopg.Connection) -> dict[str, Any]:
    tel = _df(conn, "SELECT count(*) AS n, max(processed_time) AS last_processed FROM telemetry_events")
    sc = _df(conn, "SELECT count(*) AS n FROM anomaly_scores")
    dq = _df(conn, "SELECT category, count(*) AS n, count(*) FILTER (WHERE sent_to_dlq) AS dlq FROM data_quality_events GROUP BY 1")
    rr = _df(conn, "SELECT coalesce(sum(events_published), 0) AS published, coalesce(sum(publish_failures), 0) AS failed "
                   "FROM replay_runs")
    h = latest_health(conn)
    cat = dict(zip(dq.category, dq.n)) if len(dq) else {}
    return {"events_published": int(rr.published.iloc[0]), "publish_failures": int(rr.failed.iloc[0]),
            "telemetry_rows": int(tel.n.iloc[0]), "last_processed": tel.last_processed.iloc[0], "scores": int(sc.n.iloc[0]),
            "rejected": int(cat.get("rejected", 0)), "dlq": int(dq.dlq.sum()) if len(dq) else 0,
            "duplicates": int(cat.get("duplicate", 0)), "late": int(cat.get("late", 0)), "gaps": int(cat.get("gap", 0)),
            "health": h}


def latest_health(conn: psycopg.Connection) -> pd.DataFrame:
    return _df(conn, """
        SELECT DISTINCT ON (consumer_id) consumer_id, pipeline, started_at, reported_at, status, events_consumed,
               events_processed, events_rejected, events_dlq, duplicates, late_events, db_write_failures, batches_committed,
               last_batch_size, last_batch_db_ms, throughput_eps, consumer_lag, lag_by_partition, restarts_detected
        FROM consumer_health ORDER BY consumer_id, reported_at DESC""")


def health_history(conn: psycopg.Connection, since: datetime) -> pd.DataFrame:
    return _df(conn, """
        SELECT reported_at, consumer_id, status, events_processed, throughput_eps, consumer_lag, db_write_failures,
               last_batch_db_ms
        FROM consumer_health WHERE reported_at >= %s ORDER BY reported_at""", (since,))


def consumer_starts(conn: psycopg.Connection) -> pd.DataFrame:
    return _df(conn, """
        SELECT consumer_id, started_at, max(reported_at) AS last_report, max(events_processed) AS events_processed,
               max(db_write_failures) AS db_write_failures
        FROM consumer_health GROUP BY 1, 2 ORDER BY started_at DESC LIMIT 50""")


def dq_breakdown(conn: psycopg.Connection) -> pd.DataFrame:
    return _df(conn, """SELECT category, reason, count(*) AS n, count(*) FILTER (WHERE sent_to_dlq) AS sent_to_dlq,
                               max(observed_at) AS last_seen
                        FROM data_quality_events GROUP BY 1, 2 ORDER BY n DESC""")


def replay_runs(conn: psycopg.Connection) -> pd.DataFrame:
    return _df(conn, """SELECT replay_id, status, started_at, finished_at, events_planned, events_published, publish_failures,
                               producer_throughput_eps, first_event_time, last_event_time, parameters
                        FROM replay_runs ORDER BY started_at DESC LIMIT 50""")


def latency(conn: psycopg.Connection, limit: int = 20000) -> pd.DataFrame:
    """End-to-end latency (producer publish -> database commit) of the most recently processed events."""
    return _df(conn, """SELECT processed_time, (extract(epoch FROM processed_time - ingestion_time) * 1000.0)::float8 AS latency_ms
                        FROM telemetry_events ORDER BY processed_time DESC LIMIT %s""", (limit,))


# ------------------------------------------------------------------------- research files (P0 + P1 results)
def research_tables() -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    for name, rel in {
        "p0_minimum_detectable_leak": "reports/minimum_detectable_leak.csv",
        "p0_detection_by_fault": "reports/detection_by_fault.csv",
        "p0_false_alarms_summary": "reports/false_alarms_summary.csv",
        "p0_forecast_performance": "reports/forecast_performance.csv",
        "p0_detector_thresholds": "reports/detector_thresholds.csv",
        "p1_equivalence": "reports/p1/batch_stream_equivalence.csv",
        "p1_equivalence_db": "reports/p1/stream_db_vs_batch.csv",
        "p1_fault_replay_by_event": "reports/p1/fault_replay_by_event.csv",
        "p1_fault_replay_summary": "reports/p1/fault_replay_summary.csv",
        "p1_incident_classification": "reports/p1/incident_classification.csv",
        "p1_thresholds": "reports/p1/thresholds_p1_vs_p0.csv",
    }.items():
        p = Path(ROOT) / rel
        if p.exists():
            out[name] = pd.read_csv(p)
    return out
