-- AQUAOPS P2: Aurora PostgreSQL operational database (system of record for facility metadata,
-- cooling-system configuration, incidents, human acknowledgements and the audit trail).
-- Every facility here is SIMULATED (synthetic = true). Locations are real cities whose real
-- historical weather (ERA5 via Open-Meteo) drives the simulation.
-- ADVISORY ONLY: nothing in this database commands equipment; constraints below enforce it.
-- Every table has a primary key: AWS DMS needs one to replicate UPDATE and DELETE changes.

CREATE SCHEMA IF NOT EXISTS ops;

CREATE TABLE ops.locations (
    site            text PRIMARY KEY CHECK (site IN ('phoenix', 'dublin', 'chennai')),
    display_name    text NOT NULL,
    latitude        double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude       double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    local_tz        text NOT NULL,
    climate         text NOT NULL,
    weather_source  text NOT NULL,             -- provenance of the REAL weather used by the simulator
    weather_model   text NOT NULL,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ops.facilities (
    facility_id     text PRIMARY KEY,
    site            text NOT NULL REFERENCES ops.locations (site),
    dataset_variant text NOT NULL CHECK (dataset_variant IN ('clean', 'fault_injected')),
    display_name    text NOT NULL,
    it_design_kw    double precision NOT NULL CHECK (it_design_kw > 0),
    synthetic       boolean NOT NULL DEFAULT true CHECK (synthetic),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ops.cooling_systems (
    facility_id       text NOT NULL REFERENCES ops.facilities (facility_id),
    cooling_mode      text NOT NULL CHECK (cooling_mode IN ('chiller_tower', 'warm_water')),
    supply_setpoint_c double precision NOT NULL,
    design            jsonb NOT NULL DEFAULT '{}'::jsonb,
    detector_version  text,
    control_mode      text NOT NULL DEFAULT 'advisory_only' CHECK (control_mode = 'advisory_only'),
    config_version    integer NOT NULL DEFAULT 1 CHECK (config_version > 0),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (facility_id, cooling_mode)
);

CREATE TABLE ops.incidents (
    incident_id             text PRIMARY KEY,
    facility_id             text NOT NULL,
    site                    text NOT NULL,
    cooling_mode            text NOT NULL,
    category                text NOT NULL,
    title                   text NOT NULL,
    severity                text NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    status                  text NOT NULL CHECK (status IN ('open', 'cleared_pending_review', 'acknowledged', 'closed')),
    first_observed          timestamptz NOT NULL,
    last_observed           timestamptz NOT NULL,
    cleared_at              timestamptz,
    hours_active            integer NOT NULL,
    peak_score              double precision,
    detector_version        text,
    evidence                jsonb NOT NULL,
    recommendations         jsonb NOT NULL,
    requires_human_approval boolean NOT NULL DEFAULT true CHECK (requires_human_approval),
    automated_action_taken  boolean NOT NULL DEFAULT false CHECK (NOT automated_action_taken),
    acknowledged_by         text,
    acknowledged_at         timestamptz,
    synthetic               boolean NOT NULL DEFAULT true CHECK (synthetic),
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (facility_id, cooling_mode) REFERENCES ops.cooling_systems (facility_id, cooling_mode),
    CONSTRAINT recommendations_advisory_only CHECK ((
        jsonb_typeof(recommendations) = 'object'
        AND recommendations -> 'approval_required' = 'true'::jsonb
        AND recommendations ->> 'automated_action' LIKE 'none%'
    ) IS TRUE)
);
CREATE INDEX incidents_status_idx ON ops.incidents (status, last_observed DESC);
CREATE INDEX incidents_stream_idx ON ops.incidents (facility_id, cooling_mode, first_observed DESC);

-- Human decisions on incidents. actor_type is fixed to 'human': software cannot acknowledge.
CREATE TABLE ops.incident_actions (
    action_id   text PRIMARY KEY DEFAULT md5(random()::text || clock_timestamp()::text),
    incident_id text NOT NULL REFERENCES ops.incidents (incident_id),
    action      text NOT NULL CHECK (action IN ('acknowledge', 'close', 'comment', 'reopen')),
    actor       text NOT NULL CHECK (length(btrim(actor)) > 0),
    actor_type  text NOT NULL DEFAULT 'human' CHECK (actor_type = 'human'),
    note        text,
    acted_at    timestamptz NOT NULL DEFAULT now(),
    synthetic   boolean NOT NULL DEFAULT true CHECK (synthetic)
);
CREATE INDEX incident_actions_incident_idx ON ops.incident_actions (incident_id, acted_at);

CREATE TABLE ops.audit_log (
    audit_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor       text NOT NULL,
    entity      text NOT NULL,
    entity_id   text NOT NULL,
    action      text NOT NULL CHECK (action IN ('INSERT', 'UPDATE', 'DELETE')),
    old_row     jsonb,
    new_row     jsonb
);

-- One-row table updated on a schedule; its CDC records measure end-to-end replication lag.
CREATE TABLE ops.cdc_heartbeat (
    heartbeat_id smallint PRIMARY KEY CHECK (heartbeat_id = 1),
    beat_seq     bigint NOT NULL,
    beat_at      timestamptz NOT NULL
);
INSERT INTO ops.cdc_heartbeat VALUES (1, 0, now());
