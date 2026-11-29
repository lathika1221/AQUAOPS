# P2 reports

All runs are local (Moto, local PySpark, PostgreSQL 16, a DMS-format emulator) on
synthetic facility data. Nothing here was measured on AWS. See `docs/p2/STATUS.md`.

| Folder | Contents |
|---|---|
| `local_run/` | Per-step JSON reports of the Airflow run `airflow-local-1` (host virtualenv, 133 s) |
| `airflow_compose/` | The same DAG inside Docker Compose, run `compose-1` (149 s) |
| `lambda_image/` | Lambda container image size and its smoke test against Moto |
| `terraform/` | Offline plan summaries (Moto endpoints): resource counts by module and type |
| `cost/` | AWS public price-list snapshot (us-east-1, 2026-11-25) and the cost estimate |

Headline numbers (`local_run/`):

* Ingest: 8,928 events, 744 PutRecords calls, 0 failures, 0 duplicates, 0 rejected.
* Glue ETL (local Spark): 8,928 silver rows, 0 quarantined, 372 gold rows, 37 s.
* EMR backfill (local Spark): telemetry 8,928 rows in both paths, 0 mismatches; scores
  1,692 compared, max abs difference 3.4e-13, 0 alarm mismatches; gold Glue vs EMR 372 rows, 0 mismatches.
* CDC (emulator): 7 of 7 tables reconcile; emulator delay p50 0.64 s (not DMS lag).
* dbt on PostgreSQL (not Redshift): 18 models and 45 tests pass, sources fresh.
* Warehouse benchmark on PostgreSQL (not Redshift), p50 of 5 runs: q1 0.8 ms, q2 27.5 ms,
  q3 34.7 ms, q4 0.3 ms, q5 7.6 ms.
