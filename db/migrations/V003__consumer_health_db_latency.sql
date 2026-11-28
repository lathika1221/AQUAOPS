-- Database write latency percentiles over the consumer's recent batches (milliseconds per batch transaction).
ALTER TABLE consumer_health
    ADD COLUMN db_ms_p50 double precision,
    ADD COLUMN db_ms_p95 double precision,
    ADD COLUMN db_ms_max double precision;
