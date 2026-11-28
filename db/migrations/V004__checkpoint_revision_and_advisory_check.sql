-- Optimistic concurrency token for checkpoints.
-- events_applied does not advance for late-only batches, which still change incident_state and the
-- Kafka position, so it cannot detect a stale writer on its own. Every checkpoint write now
-- increments revision, and write_batch compares the revision the processor loaded.
ALTER TABLE pipeline_checkpoints ADD COLUMN revision bigint NOT NULL DEFAULT 1;

-- Advisory-only invariant on every stored recommendation (in addition to the incident-level
-- requires_human_approval / automated_action_taken constraints).
-- IS TRUE: a missing key yields NULL, which a plain CHECK would accept.
ALTER TABLE anomaly_incidents ADD CONSTRAINT recommendations_advisory_only CHECK ((
    jsonb_typeof(recommendations) = 'object'
    AND recommendations -> 'approval_required' = 'true'::jsonb
    AND recommendations ->> 'automated_action' LIKE 'none%'
) IS TRUE);
