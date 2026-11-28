# Spark jobs: Glue ETL and the EMR Serverless backfill

Both jobs are PySpark 3.5 and share `aquaops_aws.spark` (schemas, transforms, quality).
Locally they run on PySpark 3.5.8 with Java 17 and write Parquet; on AWS they write
Iceberg tables in the Glue Data Catalog. **Neither has run on AWS** (no account), and
the Iceberg write branch has only been exercised up to the point where it needs the
Iceberg runtime.

## Why both services exist

| | Glue ETL (`glue_telemetry_etl`, `glue_cdc_apply`) | EMR Serverless (`emr_backfill_reconcile`) |
|---|---|---|
| Workload | Small, frequent, incremental: one or a few ingest dates per run | Rare, large, history-wide: rebuild months of silver from landing exports and reconcile |
| Why this service | Native catalog integration, Glue Data Quality, job bookmarks/triggers, per-second DPU billing with a 1-minute minimum, no cluster to size | Full control of Spark configuration (executor shape, shuffle partitions, AQE, custom image with Python 3.12 + pinned scientific stack), larger capacity cap, no 1-DPU granularity |
| Cost behaviour | 2 G.1X workers minimum: $0.44/DPU-h (Glue 5.0) | vCPU-h + GB-h + disk, nothing while stopped (auto-stop after 5 idle min) |
| Failure handling | `max_retries = 1`; reruns overwrite the same partitions (dynamic overwrite) | Idempotent MERGE on `event_id`; `--fail-after <stage>` test hook proves a rerun converges |

Running the backfill on Glue would work for this synthetic volume; the split is about the
shape of the work (a configurable, occasionally large reprocessing job versus a small
scheduled one), not about a capability Glue lacks.

## What the backfill does

1. Reads historical P0 exports from `landing/historical/` (predicate on the date range
   pushed down; partition pruning on `event_date`).
2. Maps them to the telemetry contract with the same functions as the replay producer, and
   MERGEs into silver on `event_id` (Iceberg on AWS; dedup + dynamic partition overwrite locally).
3. Scores every stream with the P0 batch detector (`applyInPandas` per facility and mode).
4. Reconciles three ways:
   * telemetry: backfill rows vs streaming rows: same keys, measured fields exact, derived
     `cooling_power_kw` within 1e-12 (Python 3.12's compensated `sum` changes the last bit);
   * scores: batch vs streaming detector, compared only after the stream has enough history
     (`baseline_lag + baseline_window + persistence` = 603 h) for the two to be defined the same way;
   * gold: Glue `facility_daily` vs the same aggregate recomputed by EMR.

### Local results (synthetic data, PySpark local[*], 4 vCPU sandbox)

From `reports/p2/local_run/emr_backfill.json` (Airflow run `airflow-local-1`):

| Check | Result |
|---|---|
| Telemetry rows in both paths | 8,928; 0 only-in-one-path; 0 value mismatches |
| Scores compared (after 603 h) | 1,692; max abs difference 3.39e-13; 0 alarm mismatches; 7,236 excluded as pre-history |
| Gold, Glue vs EMR | 372 rows, 0 mismatched |
| Dimension join unmatched rows | 0 |
| Wall time | 28.8 s (stages: backfill rows 5.2 s, merge 9.1 s, score 8.9 s, reconcile 5.6 s) |

These are timings of local Spark on synthetic data; they are not EMR Serverless benchmarks.

## Optimisations, and how they were checked

Each is asserted from the physical plan (`df._jdf.queryExecution().executedPlan()`), and
recorded in the job report under `plans`:

| Technique | Where | Evidence in the local plan |
|---|---|---|
| Partition pruning | silver reads filtered on `event_date` | `PartitionFilters` non-empty (`silver_read.partition_filters = true`) |
| Predicate pushdown | Parquet filters on `facility_id` / time | `PushedFilters` non-empty (`silver_read.pushed_filters = true`) |
| Broadcast join | facility dimension (12 rows) joined to telemetry | `BroadcastHashJoin` (`dimension_join.broadcast_hash_join = true`) |
| AQE | coalescing post-shuffle partitions, skew join | `AdaptiveSparkPlan` (`spark.sql.adaptive.enabled = true`) |
| Shuffle sizing | `spark.sql.shuffle.partitions` = 24 locally, 48 on EMR | set per runtime in `aquaops_aws.spark.session` |
| Dynamic partition overwrite | bronze, gold, local silver | `spark.sql.sources.partitionOverwriteMode = dynamic` |

## EMR resource configuration (not yet measured on AWS)

`aquaops_aws.orchestration.aws_tasks.emr_job_driver`: driver 2 vCPU / 4 GB, executors
4 vCPU / 8 GB, dynamic allocation up to 4 executors, 48 shuffle partitions, application
cap 16 vCPU / 64 GB. The sizing targets the synthetic volume (tens of MB); it should be
revisited with the Spark UI from the first real run. Retries: the Airflow task retries
once; the job itself is idempotent, so a retry after a partial MERGE converges
(`tests/p2/test_p2_emr_backfill.py::test_backfill_reconciles_with_streaming_path` injects a failure after scoring, retries, and checks the result).
