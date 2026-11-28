# Database design (TimescaleDB 2.30 on PostgreSQL 17)

Migrations: `db/migrations/V###__name.sql`, applied in order by
`python -m aquaops_stream.storage.migrate` (each in its own transaction, recorded with a
SHA-256 in `schema_migrations`; a changed, already-applied file is refused). All timestamps are
`timestamptz`, sessions run with `TIME ZONE 'UTC'`.

| migration | content |
|---|---|
| V001 core schema | tables below, hypertables, indexes |
| V002 roles and dashboard views | `aquaops_writer` / `aquaops_dashboard` group roles and grants, `telemetry_daily` continuous aggregate + refresh policy |
| V003 consumer health DB latency | DB batch-latency percentiles on `consumer_health` |
| V004 checkpoint revision and advisory check | `pipeline_checkpoints.revision` concurrency token; `recommendations_advisory_only` check on incidents |

## Tables

| table | kind | identity / key | purpose |
|---|---|---|---|
| `telemetry_events` | hypertable, 30-day chunks on `event_time` | `(event_id, event_time)` | raw validated telemetry, exactly as received (+ `ingestion_time`, `processed_time`, `arrival_status`, Kafka partition/offset) |
| `anomaly_scores` | hypertable, 30-day chunks | `(event_id, detector_version, event_time)` | detector output per event: score, threshold, status, alarm, warm-up flag, contributing residuals (JSONB), modelled evaporation and drift, data-quality status |
| `anomaly_incidents` | table | `incident_id` (deterministic) | incidents with evidence and recommendations (JSONB); `requires_human_approval` is constrained `true`, `automated_action_taken` constrained `false`, and `recommendations` must be an object with `approval_required: true` and an `automated_action` starting with `none` (V004) |
| `pipeline_checkpoints` | table | `(pipeline, stream_key)` | serialised detector and incident state per stream, model hash, last event, Kafka position |
| `replay_runs` | table | `replay_id` | replay parameters, dataset files and SHA-256, publish counts and throughput |
| `data_quality_events` | table | `dq_id` (deterministic) | rejections (DLQ), duplicates, late events, gaps |
| `consumer_health` | table | `(consumer_id, reported_at)` | counters, throughput, lag by partition, DB latency, restarts |

Raw telemetry and detector outputs are separate tables; event time and ingestion time are
separate columns (`processed_time` is the consumer's commit time). `synthetic` is a
`CHECK (synthetic)` column on telemetry, scores, incidents and replay runs.

Timescale requires unique indexes on a hypertable to include the time column, hence the
`(event_id, event_time)` keys. Because `event_id` is derived from `(facility, mode, event_time)`,
this is still the logical identity of an event.

## Idempotency and transaction boundary

`Repository.write_batch` is the only write path for the stream. One call = one transaction:

1. lock this consumer's checkpoint rows (`SELECT ... FOR UPDATE`) and check that `revision`
   equals the value the consumer loaded (optimistic concurrency; otherwise `StaleStateError`
   and the batch is reprocessed from the stored state). `revision` increases on every
   checkpoint write; `events_applied` alone is not enough because late-only batches change
   incident state and the Kafka position without applying events to the detector;
2. `INSERT ... ON CONFLICT DO NOTHING` telemetry, scores and data-quality rows;
3. upsert incidents (`ON CONFLICT (incident_id) DO UPDATE`), never overwriting a human
   `acknowledged`/`closed` status;
4. update the checkpoints.

Kafka offsets are committed after this transaction commits.

## Indexes for dashboard workloads

* `telemetry_stream_time_idx (facility_id, cooling_mode, event_time DESC)` and the matching index
  on `anomaly_scores`: site/stream time-range views and the score/telemetry join.
* `telemetry_site_time_idx (site, cooling_mode, event_time DESC)`: site filters.
* `telemetry_processed_idx (processed_time DESC)`: pipeline latency and "latest processed".
* `anomaly_scores_alarm_idx` (partial, `WHERE alarm`): alarm timelines.
* `incidents_status_idx (status, last_observed DESC)`: incident centre.
* `telemetry_daily`: continuous aggregate (1-day buckets, real-time aggregation) for long ranges.
  The site views bucket raw hourly data with `time_bucket` (1 h up to 21 days, 6 h up to 120 days,
  1 day beyond).

## Roles (least privilege)

| login (from env) | group role | rights |
|---|---|---|
| `AQUAOPS_DB_OWNER_USER` | owner | migrations only |
| `AQUAOPS_DB_APP_USER` | `aquaops_writer` | SELECT/INSERT on telemetry, scores, DQ, health; SELECT/INSERT/UPDATE on incidents, checkpoints, replay runs; DELETE only on checkpoints (explicit state reset); no DDL, no DELETE of telemetry |
| `AQUAOPS_DB_READER_USER` | `aquaops_dashboard` | SELECT on all tables; UPDATE of `status, acknowledged_by, acknowledged_at, operator_note, updated_at` on incidents |

Passwords come from environment variables; no credential is stored in migrations or code.
The dashboard logs only a redacted DSN.

## Retention policy (documented, not enabled by default)

The simulated datasets are small (105,408 telemetry rows per full replay). For a long-running
deployment the intended policy is:

| data | keep | mechanism |
|---|---|---|
| `telemetry_events` raw hourly | 13 months (seasonal baselines need > 1 year) | `SELECT add_retention_policy('telemetry_events', INTERVAL '13 months');` |
| `telemetry_events` compressed after | 30 days | `ALTER TABLE telemetry_events SET (timescaledb.compress, timescaledb.compress_segmentby = 'facility_id, cooling_mode'); SELECT add_compression_policy('telemetry_events', INTERVAL '30 days');` |
| `anomaly_scores` | same as telemetry | same commands on `anomaly_scores` |
| `telemetry_daily` | indefinitely | continuous aggregate survives raw-chunk retention |
| `anomaly_incidents` | indefinitely (audit trail of human reviews) | none |
| `data_quality_events`, `consumer_health` | 90 days | scheduled `DELETE ... WHERE observed_at/reported_at < now() - INTERVAL '90 days'` |
| Kafka topics | raw 7 days, DLQ and alerts 30 days | topic `retention.ms` set by `ensure_topics` |

Note: retention is based on **event time**. The replayed data are from 2022-2024, so enabling a
retention policy against `now()` would immediately drop them; that is why it is off for P1.
