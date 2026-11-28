-- AQUAOPS P1 core schema. All timestamps are timestamptz and are written in UTC.
-- Raw telemetry and detector outputs are stored in separate tables.
-- Every row in this database describes SIMULATED facilities (synthetic = true).

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- --------------------------------------------------------------------------- raw telemetry
CREATE TABLE telemetry_events (
    event_id            text        NOT NULL,
    event_time          timestamptz NOT NULL,
    ingestion_time      timestamptz NOT NULL,      -- stamped by the producer
    processed_time      timestamptz NOT NULL DEFAULT now(),  -- database commit time of the consumer batch
    schema_version      text        NOT NULL,
    facility_id         text        NOT NULL,
    site                text        NOT NULL,
    cooling_mode        text        NOT NULL,
    dataset_variant     text        NOT NULL,
    replay_id           text        NOT NULL,      -- replay that first delivered this event
    sequence_no         integer     NOT NULL,
    synthetic           boolean     NOT NULL CHECK (synthetic),
    weather_source      text        NOT NULL,
    weather_model       text        NOT NULL,
    p_it_kw             double precision NOT NULL,
    makeup_kg_h         double precision NOT NULL,
    blowdown_kg_h       double precision NOT NULL,
    blowdown_cmd_kg_h   double precision NOT NULL,
    conductivity_us_cm  double precision NOT NULL,
    t_db_c              double precision NOT NULL,
    t_wb_c              double precision NOT NULL,
    rh_pct              double precision NOT NULL,
    t_supply_c          double precision,
    supply_setpoint_c   double precision,
    supply_shortfall_c  double precision,
    thermal_feasible    boolean,
    q_cooling_kw        double precision,
    cop                 double precision,
    w_compressor_kw     double precision,
    p_chw_pump_kw       double precision,
    p_cw_pump_kw        double precision,
    p_tower_fan_kw      double precision,
    p_dry_fan_kw        double precision,
    cooling_power_kw    double precision,
    arrival_status      text        NOT NULL,      -- next | gap | late (late events are stored, not scored)
    kafka_partition     integer     NOT NULL,
    kafka_offset        bigint      NOT NULL,
    -- event_id is derived from (facility, mode, event_time), so this key is the logical identity
    CONSTRAINT telemetry_events_pk PRIMARY KEY (event_id, event_time)
);
SELECT create_hypertable('telemetry_events', by_range('event_time', INTERVAL '30 days'));
CREATE INDEX telemetry_stream_time_idx ON telemetry_events (facility_id, cooling_mode, event_time DESC);
CREATE INDEX telemetry_site_time_idx ON telemetry_events (site, cooling_mode, event_time DESC);
CREATE INDEX telemetry_processed_idx ON telemetry_events (processed_time DESC);

-- --------------------------------------------------------------------------- detector outputs
CREATE TABLE anomaly_scores (
    event_id            text        NOT NULL,
    event_time          timestamptz NOT NULL,
    detector_version    text        NOT NULL,
    facility_id         text        NOT NULL,
    site                text        NOT NULL,
    cooling_mode        text        NOT NULL,
    anomaly_score       double precision,          -- NULL when no score component is defined yet
    calibrated_threshold double precision NOT NULL,
    anomaly_status      text        NOT NULL CHECK (anomaly_status IN ('warming_up','normal','elevated','alarm')),
    alarm               boolean     NOT NULL,
    warmup_complete     boolean     NOT NULL,
    dominant_residual   text,
    residuals           jsonb       NOT NULL,      -- contributing residuals (z-scores and kg/h components)
    e_hat_kg_h          double precision,          -- modelled evaporation (nominal P0 model on measured inputs)
    d_hat_kg_h          double precision,          -- modelled drift
    data_quality_status text        NOT NULL,      -- ok | gap_before | partial_warmup
    score_time          timestamptz NOT NULL DEFAULT now(),
    synthetic           boolean     NOT NULL DEFAULT true CHECK (synthetic),
    CONSTRAINT anomaly_scores_pk PRIMARY KEY (event_id, detector_version, event_time)
);
SELECT create_hypertable('anomaly_scores', by_range('event_time', INTERVAL '30 days'));
CREATE INDEX anomaly_scores_stream_time_idx ON anomaly_scores (facility_id, cooling_mode, event_time DESC);
CREATE INDEX anomaly_scores_alarm_idx ON anomaly_scores (event_time DESC) WHERE alarm;

-- --------------------------------------------------------------------------- incidents
CREATE TABLE anomaly_incidents (
    incident_id         text PRIMARY KEY,          -- deterministic: hash(stream, category, first_observed)
    facility_id         text        NOT NULL,
    site                text        NOT NULL,
    cooling_mode        text        NOT NULL,
    category            text        NOT NULL,
    title               text        NOT NULL,
    severity            text        NOT NULL CHECK (severity IN ('low','medium','high')),
    status              text        NOT NULL CHECK (status IN ('open','cleared_pending_review','acknowledged','closed')),
    first_observed      timestamptz NOT NULL,
    last_observed       timestamptz NOT NULL,
    cleared_at          timestamptz,
    hours_active        integer     NOT NULL,
    peak_score          double precision,
    detector_version    text,
    evidence            jsonb       NOT NULL,      -- detector evidence and supporting measurements
    recommendations     jsonb       NOT NULL,      -- advisory investigation steps; each needs human approval
    requires_human_approval boolean NOT NULL DEFAULT true CHECK (requires_human_approval),
    automated_action_taken  boolean NOT NULL DEFAULT false CHECK (NOT automated_action_taken),
    acknowledged_by     text,
    acknowledged_at     timestamptz,
    operator_note       text,
    synthetic           boolean     NOT NULL DEFAULT true CHECK (synthetic),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX incidents_status_idx ON anomaly_incidents (status, last_observed DESC);
CREATE INDEX incidents_stream_idx ON anomaly_incidents (facility_id, cooling_mode, first_observed DESC);

-- --------------------------------------------------------------------------- pipeline state
CREATE TABLE pipeline_checkpoints (
    pipeline            text        NOT NULL,      -- consumer group
    stream_key          text        NOT NULL,      -- facility_id|cooling_mode
    detector_version    text        NOT NULL,
    model_sha256        text        NOT NULL,
    last_event_time     timestamptz,
    last_event_id       text,
    events_applied      bigint      NOT NULL,
    kafka_partition     integer,
    kafka_offset        bigint,                    -- last offset whose effects are in this transaction
    detector_state      jsonb       NOT NULL,
    incident_state      jsonb       NOT NULL,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (pipeline, stream_key)
);

CREATE TABLE replay_runs (
    replay_id           text PRIMARY KEY,
    started_at          timestamptz NOT NULL,
    finished_at         timestamptz,
    status              text        NOT NULL,      -- running | completed | failed | interrupted
    parameters          jsonb       NOT NULL,      -- sites, modes, variant, speed, start/end, seed
    streams             jsonb       NOT NULL,      -- dataset files and sha256
    events_planned      bigint,
    events_published    bigint      NOT NULL DEFAULT 0,
    publish_failures    bigint      NOT NULL DEFAULT 0,
    first_event_time    timestamptz,
    last_event_time     timestamptz,
    producer_throughput_eps double precision,
    synthetic           boolean     NOT NULL DEFAULT true CHECK (synthetic)
);

CREATE TABLE data_quality_events (
    dq_id               text PRIMARY KEY,          -- deterministic, so reprocessing does not duplicate rows
    observed_at         timestamptz NOT NULL DEFAULT now(),
    event_time          timestamptz,
    facility_id         text,
    cooling_mode        text,
    event_id            text,
    category            text        NOT NULL,      -- rejected | duplicate | late | gap | dlq_publish
    reason              text        NOT NULL,
    detail              text,
    kafka_topic         text,
    kafka_partition     integer,
    kafka_offset        bigint,
    sent_to_dlq         boolean     NOT NULL DEFAULT false
);
CREATE INDEX dq_observed_idx ON data_quality_events (observed_at DESC);
CREATE INDEX dq_category_idx ON data_quality_events (category, observed_at DESC);

CREATE TABLE consumer_health (
    consumer_id         text        NOT NULL,
    pipeline            text        NOT NULL,
    reported_at         timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz NOT NULL,
    status              text        NOT NULL,      -- running | db_unavailable | stopping
    events_consumed     bigint      NOT NULL,
    events_processed    bigint      NOT NULL,
    events_rejected     bigint      NOT NULL,
    events_dlq          bigint      NOT NULL,
    duplicates          bigint      NOT NULL,
    late_events         bigint      NOT NULL,
    db_write_failures   bigint      NOT NULL,
    batches_committed   bigint      NOT NULL,
    last_batch_size     integer,
    last_batch_db_ms    double precision,
    throughput_eps      double precision,
    consumer_lag        bigint,
    lag_by_partition    jsonb,
    restarts_detected   integer     NOT NULL DEFAULT 0,
    PRIMARY KEY (consumer_id, reported_at)
);
CREATE INDEX consumer_health_time_idx ON consumer_health (reported_at DESC);
