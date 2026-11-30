-- Public read-only demonstration access (P1 public demo).
--
-- The public dashboard connects as a login user that is a member of aquaops_public_reader.
-- That role can only SELECT from views in the aquaops_public schema. It has no privilege on
-- any base table, so INSERT / UPDATE / DELETE / TRUNCATE / DDL fail in the database whatever
-- the dashboard does. The views expose only what the public dashboard shows: operator names and
-- notes, detector/incident state blobs, dataset file paths, raw rejected payloads and Kafka
-- positions of rejected messages are not exposed.
--
-- The view names equal the base table names, so the same dashboard queries run unchanged when
-- the login user's search_path is "aquaops_public, public" (set by
-- `aquaops_stream.storage.migrate --bootstrap-roles` for AQUAOPS_DB_PUBLIC_USER).
-- Every row behind these views describes SIMULATED facilities (synthetic = true).
-- The local dashboard role (aquaops_dashboard, incident acknowledgement) is unchanged.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_public_reader') THEN
        CREATE ROLE aquaops_public_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS aquaops_public;
REVOKE ALL ON SCHEMA aquaops_public FROM PUBLIC;
GRANT USAGE ON SCHEMA aquaops_public TO aquaops_public_reader;

-- Explicitly nothing on the operational tables, sequences or functions-owned objects in public.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM aquaops_public_reader;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM aquaops_public_reader;

CREATE VIEW aquaops_public.telemetry_events AS
SELECT event_id, event_time, ingestion_time, processed_time, schema_version, facility_id, site, cooling_mode,
       dataset_variant, replay_id, sequence_no, synthetic, weather_source, weather_model, p_it_kw, makeup_kg_h,
       blowdown_kg_h, blowdown_cmd_kg_h, conductivity_us_cm, t_db_c, t_wb_c, rh_pct, t_supply_c, supply_setpoint_c,
       supply_shortfall_c, thermal_feasible, q_cooling_kw, cop, w_compressor_kw, p_chw_pump_kw, p_cw_pump_kw,
       p_tower_fan_kw, p_dry_fan_kw, cooling_power_kw, arrival_status
FROM public.telemetry_events;

CREATE VIEW aquaops_public.anomaly_scores AS
SELECT event_id, event_time, detector_version, facility_id, site, cooling_mode, anomaly_score, calibrated_threshold,
       anomaly_status, alarm, warmup_complete, dominant_residual, residuals, e_hat_kg_h, d_hat_kg_h,
       data_quality_status, score_time, synthetic
FROM public.anomaly_scores;

-- Operator identity and free-text review notes are never public.
CREATE VIEW aquaops_public.anomaly_incidents AS
SELECT incident_id, facility_id, site, cooling_mode, category, title, severity, status, first_observed, last_observed,
       cleared_at, hours_active, peak_score, detector_version, evidence, recommendations, requires_human_approval,
       automated_action_taken, NULL::text AS acknowledged_by, acknowledged_at, NULL::text AS operator_note,
       synthetic, created_at, updated_at
FROM public.anomaly_incidents;

-- Progress per stream only; detector_state / incident_state / Kafka positions stay internal.
CREATE VIEW aquaops_public.pipeline_checkpoints AS
SELECT pipeline, stream_key, detector_version, events_applied, last_event_time, updated_at
FROM public.pipeline_checkpoints;

-- Replay parameters (sites, modes, speed, time range) but not the dataset file list.
CREATE VIEW aquaops_public.replay_runs AS
SELECT replay_id, started_at, finished_at, status, parameters, events_planned, events_published, publish_failures,
       first_event_time, last_event_time, producer_throughput_eps, synthetic
FROM public.replay_runs;

-- Category and reason only; no raw payload detail and no Kafka coordinates of rejected messages.
CREATE VIEW aquaops_public.data_quality_events AS
SELECT dq_id, observed_at, event_time, facility_id, cooling_mode, event_id, category, reason, sent_to_dlq
FROM public.data_quality_events;

CREATE VIEW aquaops_public.consumer_health AS
SELECT consumer_id, pipeline, reported_at, started_at, status, events_consumed, events_processed, events_rejected,
       events_dlq, duplicates, late_events, db_write_failures, batches_committed, last_batch_size, last_batch_db_ms,
       throughput_eps, consumer_lag, lag_by_partition, restarts_detected
FROM public.consumer_health;

CREATE VIEW aquaops_public.telemetry_daily AS
SELECT * FROM public.telemetry_daily;

GRANT SELECT ON ALL TABLES IN SCHEMA aquaops_public TO aquaops_public_reader;

-- Views added to aquaops_public later by the migration owner are readable (SELECT only) by the
-- public role. Nothing is granted by default on new objects in the operational schema.
ALTER DEFAULT PRIVILEGES IN SCHEMA aquaops_public GRANT SELECT ON TABLES TO aquaops_public_reader;
