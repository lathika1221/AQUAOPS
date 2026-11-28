# Orchestration: Airflow locally, MWAA only as a future option

DAG: `airflow/dags/aquaops_p2_pipeline.py` (Airflow 3.1.8, Amazon provider 9.22.0).

```
replay_or_ingest → ingestion_health_check → validate_raw → glue_catalog_update → glue_etl
→ decide_backfill → (emr_backfill | skip_backfill) → cdc_apply → cdc_reconciliation
→ dbt_build → warehouse_quality_checks → final_pipeline_report
```

* Same task ids and dependencies for `AQUAOPS_TARGET=local` and `aws` (a test asserts it).
  Locally each task calls `aquaops_aws.orchestration.pipeline`; on AWS the Glue tasks are
  `GlueJobOperator`, the backfill is `EmrServerlessStartJobOperator`, and checks use boto3
  through Airflow's AWS hook. **The AWS variant has never run.**
* `decide_backfill` branches on the `run_backfill` param; `cdc_apply` runs after either
  branch (`none_failed_min_one_success`); `final_pipeline_report` always runs (`all_done`)
  so a failed run still leaves a report.
* Retries 2 with exponential backoff (2 → 15 min), 1 h task timeout, `max_active_runs = 1`
  because silver has one writer at a time. Every step is idempotent, so a retry is safe.
* Advisory only: no task sends anything to equipment.

## Running it

```bash
# directly (virtualenv with requirements-p2.txt + requirements-p2-airflow.txt, Java 17):
AIRFLOW_HOME=/tmp/afhome airflow db migrate
AIRFLOW_HOME=/tmp/afhome AIRFLOW__CORE__DAGS_FOLDER=$PWD/airflow/dags AQUAOPS_TARGET=local \
  airflow dags test aquaops_p2_pipeline -c '{"run_backfill": true}'

# in Docker (Airflow + PostgreSQL 16 with logical decoding + Moto):
make p2-compose-test          # builds the image, runs the whole DAG once, exits with its status
docker compose -f compose.p2.yaml up -d airflow   # standalone Airflow UI on :8080
```

| Run | Where | Duration | Result |
|---|---|---|---|
| `airflow-local-1` | `airflow dags test`, host virtualenv | 133 s | all 12 tasks succeeded |
| `compose-1` | `airflow dags test` inside `compose.p2.yaml` | 149 s | all 12 tasks succeeded |

Reports: `reports/p2/local_run/`, `reports/p2/airflow_compose/`.

The Airflow image (`docker/airflow.Dockerfile`) adds the P2 stack on top of the official
image. pip reports version conflicts for providers the DAG does not use (Google, Azure,
Kubernetes, `db-dtypes` wants pandas < 3); the P0 pins require pandas 3, and the DAG run
above is the check that the providers it does use work.

## MWAA assessment (not provisioned)

From the AWS price list (us-east-1, published 2026-11-25), an MWAA environment bills by the
hour for as long as it exists, whether or not a DAG runs:

| Environment class | Price | Always-on month (730 h) |
|---|---|---|
| mw1.micro | $0.29/h | $211.70 |
| mw1.small | $0.49/h | $357.70 |

plus workers above the minimum, metadata storage and the NAT/VPC endpoints it needs. For a
pipeline that runs once a day for a few minutes this is two orders of magnitude more than
the jobs it orchestrates (about $2 per run, see [COST.md](COST.md)). Cheaper ways to run
the same DAG on AWS would be a scheduled ECS/Fargate task running `airflow dags test`, or
translating the 12 steps to Step Functions; neither is built. MWAA becomes reasonable when
several teams share the environment or the DAG count grows.
