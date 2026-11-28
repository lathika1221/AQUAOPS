# P2 architecture: AWS-native data platform

P2 moves the P1 pipeline (replay producer, stateful physics detector, incidents) onto AWS
managed services and adds a lake, a warehouse and batch reprocessing. All facility data
remain simulated (`synthetic = true`); weather keeps its Open-Meteo/ERA5 provenance. The
platform monitors and advises only: nothing writes to equipment, and the Aurora schema
rejects any non-human or automated action (CHECK constraints and triggers).

```
 P0 datasets ──replay──► Kinesis (key = facility_id|cooling_mode)
                           │                    │
                 Lambda raw_archiver    Lambda stream_processor ──► DynamoDB (latest state,
                           │                    │                     status, health, checkpoints)
                   S3 raw/telemetry     S3 processed/stream/{scores,dq,dlq}
                           │                    │          └──────► Aurora ops.incidents (Data API)
                           └──── Glue ETL ──────┘                          │
                     bronze → quarantine → silver (Iceberg) → gold         │ DMS full load + CDC
                                 ▲                                         ▼
          landing/historical ── EMR Serverless backfill + reconciliation   S3 cdc/aurora → Glue CDC apply → silver/ops_*
                                 │
                 Glue Data Catalog ──► Redshift Serverless (Spectrum) ──► dbt staging → intermediate → marts
                                 Airflow DAG orchestrates the batch steps; CloudWatch + SNS + Budget observe
```

## Components and the code that implements them

| Concern | Code | Notes |
|---|---|---|
| Event contract | `aquaops_stream.contracts.telemetry` (P1) | Unchanged. `event_id` = sha256(version, facility, mode, hour)[:32]; P2 adds nothing to the payload |
| Producer | `aquaops_aws.ingest.kinesis_producer` | PutRecords with at most one record per stream key per call, so a partial-failure retry cannot reorder a stream; exponential backoff; metrics per shard |
| Raw archive | `aquaops_aws.lambdas.raw_archiver` | Object key = shard + first/last sequence number (56-digit zero-padded): a retried batch overwrites the same object |
| Stream processing | `aquaops_aws.lambdas.stream_processor` | Reuses the P1 `Processor` with a DynamoDB `StateStore`. Duplicate events are dropped by an event ledger; redelivered batches are skipped by the shard watermark; checkpoint and watermark commit in one transaction guarded by `revision` |
| Operational state | `aquaops_aws.state.dynamo` | Single table: `FACILITY#<id>/STREAM#<mode>` (latest, conditional on newer `event_time`), `PIPELINE#.../CHECKPOINT#`, `SHARD#`, `HEALTH#`; GSI `by_site`; separate ledger table with TTL |
| Lake layout | `aquaops_aws.lake` | Zones have a single writer each. Bronze partitioned by ingest date (reprocessing a day replaces it), silver by event date/site/mode and deduplicated on `event_id` |
| Glue ETL | `aquaops_aws.spark.jobs.glue_telemetry_etl` | Incremental by `--ingest-dates`; contract validation reuses the P1 validator inside `mapInPandas`; rejects go to quarantine with a reason |
| EMR backfill | `aquaops_aws.spark.jobs.emr_backfill_reconcile` | See [SPARK.md](SPARK.md) |
| Operational DB | `db/aurora/migrations/A00*.sql` | Facilities, cooling configuration, incidents, human acknowledgements, generic audit trigger |
| CDC | `aquaops_aws.cdc.*`, `spark/jobs/glue_cdc_apply.py` | See [CDC.md](CDC.md) |
| Warehouse | `dbt/aquaops_warehouse` | Facts: telemetry, anomalies, incidents, facility-daily; dimensions: facility, location, cooling mode, time |
| Orchestration | `airflow/dags/aquaops_p2_pipeline.py` | See [ORCHESTRATION.md](ORCHESTRATION.md) |
| Infrastructure | `infra/terraform` | Modules per service + `envs/dev`, and `account` for account-wide DMS roles; see [COST.md](COST.md) for what bills when idle |

## Small files

Raw objects are one per Lambda batch (about 40 KB locally); bronze is coalesced per
ingest-date partition. Silver is one file per event-date/site/mode partition, which at the
synthetic volume (24 rows per stream per day) is about 19 KB per file: the partitioning,
not the writer, sets the floor. For production volumes the same layout yields larger
files; at this volume, monthly partitions or Iceberg `rewrite_data_files` (scheduled
after the ETL) would be the fix. This has not been measured on AWS.

## Why each managed service (and what it costs to keep)

* **Kinesis, not MSK**: per-shard pricing with no brokers to run. A provisioned shard
  accepts up to 1,000 records/s or 1 MB/s of writes. The local producer reached about
  1.9k records/s, but against Moto, which enforces no limits, so it says nothing about
  AWS throughput. With the default single shard a full-speed replay would be throttled;
  the producer retries throttled records with backoff and never reorders a key, so the
  effect is a slower replay, not data loss. Shard count is a variable.
* **Lambda consumers**: the event-source mapping provides retries, bisection on error and
  an on-failure destination; `parallelization_factor = 1` keeps per-key order.
* **DynamoDB** for the hot state the dashboard and health checks read, **Aurora** for
  relational, audited operational records, **Redshift** for analytical queries over history.
* **Glue and EMR Serverless both exist** for different jobs; see [SPARK.md](SPARK.md).
