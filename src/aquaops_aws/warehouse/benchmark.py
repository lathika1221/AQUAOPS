"""Repeatable warehouse query benchmark on a documented sample workload.

    python -m aquaops_aws.warehouse.benchmark --dsn postgresql://... --schema analytics_marts --out reports/p2/...

Runs each query once to warm caches, then ``--repeat`` timed runs, and records rows and
latency (min / p50 / max, ms). The same SQL runs on Redshift (``--redshift`` uses the
Redshift Data API). Results are only comparable within the same engine, data volume and size.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from typing import Any, Callable

WORKLOAD = {
    "q1_monthly_water_intensity": """
        select l.site, d.cooling_mode_key, date_trunc('month', d.event_date) as month,
               sum(d.makeup_m3) as makeup_m3, sum(d.it_energy_mwh) as it_mwh,
               sum(d.makeup_m3) / nullif(sum(d.it_energy_mwh), 0) as m3_per_mwh
        from {s}.fct_facility_daily d join {s}.dim_location l on l.location_key = d.location_key
        group by 1, 2, 3 order by 1, 2, 3""",
    "q2_alarm_rate_by_hour_of_day": """
        select t.hour_of_day_utc, a.location_key, a.cooling_mode_key,
               avg(case when a.alarm then 1.0 else 0.0 end) as alarm_rate, count(*) as scored
        from {s}.fct_anomalies a join {s}.dim_time t on t.time_key = a.time_key
        where a.warmup_complete
        group by 1, 2, 3 order by 1, 2, 3""",
    "q3_top_scores_with_context": """
        select a.event_id, a.event_time, f.facility_id, a.cooling_mode_key, a.anomaly_score, a.dominant_residual,
               t.makeup_kg_h, t.blowdown_kg_h, t.conductivity_us_cm
        from {s}.fct_anomalies a
        join {s}.fct_telemetry t on t.event_id = a.event_id
        join {s}.dim_facility f on f.facility_key = a.facility_key
        where a.anomaly_score is not null
        order by a.anomaly_score desc limit 20""",
    "q4_incident_time_to_ack": """
        select category, severity, count(*) as incidents, avg(hours_to_first_ack) as mean_h_to_ack,
               sum(case when status = 'open' then 1 else 0 end) as open_now
        from {s}.fct_incidents group by 1, 2 order by 1, 2""",
    "q5_stream_last_day": """
        select t.event_time, t.makeup_kg_h, t.blowdown_kg_h, t.t_wb_c, a.anomaly_score, a.anomaly_status
        from {s}.fct_telemetry t
        left join {s}.fct_anomalies a on a.event_id = t.event_id
        where t.facility_key = (select facility_key from {s}.dim_facility where facility_id = 'sim-dublin-fault_injected')
          and t.cooling_mode_key = 'warm_water'
          and t.event_time > (select max(event_time) from {s}.fct_telemetry) - interval '24 hours'
        order by t.event_time""",
}


def run_workload(execute: Callable[[str], int], schema: str, repeat: int = 5) -> list[dict[str, Any]]:
    out = []
    for name, sql in WORKLOAD.items():
        q = sql.format(s=schema)
        rows = execute(q)                        # warm-up (plan + cache)
        times = []
        for _ in range(repeat):
            t0 = time.perf_counter()
            rows = execute(q)
            times.append((time.perf_counter() - t0) * 1000)
        out.append({"query": name, "rows": rows, "runs": repeat, "min_ms": round(min(times), 2),
                    "p50_ms": round(statistics.median(times), 2), "max_ms": round(max(times), 2)})
    return out


def pg_executor(conn: Any) -> Callable[[str], int]:
    def ex(q: str) -> int:
        with conn.cursor() as cur:
            cur.execute(q)
            n = len(cur.fetchall())
        conn.commit()
        return n
    return ex


def main() -> None:                                  # pragma: no cover - CLI
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--schema", default="analytics_marts")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--engine-label", default="postgresql-16-local (stand-in for Redshift; not Redshift)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    import psycopg
    with psycopg.connect(a.dsn) as c:
        res = run_workload(pg_executor(c), a.schema, a.repeat)
        counts = {t: pg_executor(c)(f"select 1 from {a.schema}.{t}") for t in ("fct_telemetry", "fct_anomalies", "fct_incidents")}
    rep = {"engine": a.engine_label, "measured_at": datetime.now(timezone.utc).isoformat(), "table_rows": counts, "queries": res}
    print(json.dumps(rep, indent=2))
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(rep, fh, indent=2)


if __name__ == "__main__":
    main()
