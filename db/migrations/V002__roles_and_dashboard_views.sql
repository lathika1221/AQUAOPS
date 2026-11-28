-- Least-privilege group roles (NOLOGIN; no passwords in migrations).
-- Login users are created from environment variables by `aquaops_stream.storage.migrate --bootstrap-roles`
-- and granted membership in one of these roles.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_writer') THEN
        CREATE ROLE aquaops_writer NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_dashboard') THEN
        CREATE ROLE aquaops_dashboard NOLOGIN;
    END IF;
END $$;

-- pipeline (consumer, producer): DML on operational tables, no DDL, no DELETE of telemetry
GRANT USAGE ON SCHEMA public TO aquaops_writer, aquaops_dashboard;
GRANT SELECT, INSERT ON telemetry_events, anomaly_scores, data_quality_events, consumer_health TO aquaops_writer;
GRANT SELECT, INSERT, UPDATE ON anomaly_incidents, pipeline_checkpoints, replay_runs TO aquaops_writer;
GRANT DELETE ON pipeline_checkpoints TO aquaops_writer;   -- explicit state reset for a new evaluation

-- dashboard: read everything, and only record a human acknowledgement on incidents
GRANT SELECT ON ALL TABLES IN SCHEMA public TO aquaops_dashboard;
GRANT UPDATE (status, acknowledged_by, acknowledged_at, operator_note, updated_at) ON anomaly_incidents TO aquaops_dashboard;

-- Daily roll-up for long dashboard time ranges (continuous aggregate with real-time aggregation).
CREATE MATERIALIZED VIEW telemetry_daily
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 day', event_time) AS day,
       facility_id, site, cooling_mode,
       count(*)                               AS hours,
       sum(makeup_kg_h)                       AS makeup_kg,
       sum(blowdown_kg_h)                     AS blowdown_kg,
       sum(p_it_kw)                           AS it_kwh,
       sum(cooling_power_kw)                  AS cooling_kwh,
       avg(t_db_c)                            AS t_db_mean_c,
       max(t_db_c)                            AS t_db_max_c,
       avg(t_wb_c)                            AS t_wb_mean_c,
       max(t_wb_c)                            AS t_wb_max_c,
       count(*) FILTER (WHERE thermal_feasible = false) AS infeasible_hours,
       max(supply_shortfall_c)                AS shortfall_max_k
FROM telemetry_events
GROUP BY day, facility_id, site, cooling_mode
WITH NO DATA;

SELECT add_continuous_aggregate_policy('telemetry_daily',
    start_offset => NULL, end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '5 minutes');

GRANT SELECT ON telemetry_daily TO aquaops_writer, aquaops_dashboard;
