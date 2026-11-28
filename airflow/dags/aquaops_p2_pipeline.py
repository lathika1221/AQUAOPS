"""AQUAOPS P2 pipeline DAG.

    AQUAOPS_TARGET=local  -> every task calls aquaops_aws.orchestration.pipeline (Moto, local Spark,
                             PostgreSQL, DMS-format emulator). Runs in Airflow-in-Docker or `airflow dags test`.
    AQUAOPS_TARGET=aws    -> the same task ids use Amazon provider operators (Glue, EMR Serverless,
                             Redshift Data API) and boto3 hooks for the checks. Not executed in this repository.

Task order (both targets):
replay_or_ingest -> ingestion_health_check -> validate_raw -> glue_catalog_update -> glue_etl
-> decide_backfill -> (emr_backfill | skip_backfill) -> cdc_apply -> cdc_reconciliation -> dbt_build
-> warehouse_quality_checks -> final_pipeline_report

Advisory only: no task sends anything to equipment; outputs are data products and reports.
MWAA is not provisioned in P2; see docs/p2/ORCHESTRATION.md for the separate cost assessment.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.providers.standard.operators.python import BranchPythonOperator, PythonOperator
from airflow.sdk import DAG, Param

TARGET = os.environ.get("AQUAOPS_TARGET", "local")
ENV = os.environ.get("AQUAOPS_ENV", "dev")
AWS_CONN = os.environ.get("AQUAOPS_AWS_CONN_ID", "aws_default")

DEFAULT_ARGS = {"owner": "aquaops-data", "retries": 2, "retry_delay": timedelta(minutes=2), "retry_exponential_backoff": True,
                "max_retry_delay": timedelta(minutes=15), "execution_timeout": timedelta(hours=1)}


def _local(step: str):
    def run(**context):
        from aquaops_aws.orchestration.pipeline import REGISTRY, Ctx
        ctx = Ctx.from_env(os.environ.get("AQUAOPS_RUN_ID") or context["run_id"].replace(":", "-").replace("+", "_"))
        if os.environ.get("AQUAOPS_PIPELINE_DRY_RUN") == "1":        # orchestration test: record the call only
            os.makedirs(ctx.run_dir, exist_ok=True)
            with open(os.path.join(ctx.run_dir, "dry_run_order.txt"), "a") as fh:
                fh.write(step + "\n")
            return {"dry_run": True}
        out = REGISTRY[step](ctx)
        if out.get("passed") is False:
            raise RuntimeError(f"{step} failed its checks: see {ctx.run_dir}/{step}.json")
        return {k: v for k, v in out.items() if isinstance(v, (str, int, float, bool))}
    run.__name__ = f"local_{step}"
    return run


def _decide_backfill(**context) -> str:
    return "emr_backfill" if context["params"].get("run_backfill", True) else "skip_backfill"


def _aws_task(dag: DAG, task_id: str, **kw):                                   # pragma: no cover - AWS only
    from aquaops_aws.orchestration import aws_tasks as at
    from airflow.providers.amazon.aws.operators.emr import EmrServerlessStartJobOperator
    from airflow.providers.amazon.aws.operators.glue import GlueJobOperator
    prefix = f"aquaops-{ENV}"
    lake_root = os.environ.get("AQUAOPS_LAKE_ROOT", "")
    if task_id == "glue_etl":
        return GlueJobOperator(task_id=task_id, job_name=f"{prefix}-telemetry-etl", aws_conn_id=AWS_CONN,
                               script_args={"--ingest-dates": "{{ ds }}", "--lake-root": lake_root, "--runtime": "glue",
                                            "--table-format": "iceberg", "--run-id": "{{ run_id }}"},
                               wait_for_completion=True, verbose=True, stop_job_run_on_kill=True, **kw)
    if task_id == "cdc_apply":
        return GlueJobOperator(task_id=task_id, job_name=f"{prefix}-cdc-apply", aws_conn_id=AWS_CONN,
                               script_args={"--lake-root": lake_root, "--tables": "all", "--mode": "incremental",
                                            "--runtime": "glue", "--run-id": "{{ run_id }}"},
                               wait_for_completion=True, verbose=True, stop_job_run_on_kill=True, **kw)
    if task_id == "emr_backfill":
        return EmrServerlessStartJobOperator(
            task_id=task_id, aws_conn_id=AWS_CONN, application_id=os.environ.get("AQUAOPS_EMR_APP_ID", ""),
            execution_role_arn=os.environ.get("AQUAOPS_EMR_ROLE_ARN", ""), wait_for_completion=True,
            job_driver=at.emr_job_driver(lake_root, "{{ params.backfill_start }}", "{{ params.backfill_end }}",
                                         "{{ params.compare_start }}", "{{ params.compare_end }}"),
            configuration_overrides=at.emr_configuration_overrides(), name="aquaops-backfill-{{ ds_nodash }}", **kw)
    return PythonOperator(task_id=task_id, python_callable=getattr(at, task_id), **kw)


with DAG(
    dag_id="aquaops_p2_pipeline",
    description="AQUAOPS P2: ingestion checks -> lake ETL -> backfill -> CDC -> dbt -> warehouse checks (synthetic data)",
    start_date=datetime(2026, 11, 1),
    schedule=None if TARGET == "local" else "@daily",
    catchup=False,
    max_active_runs=1,                       # silver tables have one writer at a time (Glue then EMR)
    default_args=DEFAULT_ARGS,
    tags=["aquaops", "p2", TARGET, "synthetic"],
    params={"run_backfill": Param(True, type="boolean"),
            "backfill_start": Param("2023-12-01", type="string"), "backfill_end": Param("2024-01-31T23:00:00", type="string"),
            "compare_start": Param("2024-01-01", type="string"), "compare_end": Param("2024-01-31", type="string")},
    doc_md=__doc__,
) as dag:
    ids = ["replay_or_ingest", "ingestion_health_check", "validate_raw", "glue_catalog_update", "glue_etl"]
    local_step = {"replay_or_ingest": "replay_and_ingest", "ingestion_health_check": "ingestion_health",
                  "validate_raw": "validate_raw", "glue_catalog_update": "catalog_update", "glue_etl": "glue_etl",
                  "emr_backfill": "emr_backfill", "cdc_apply": "cdc_apply", "cdc_reconciliation": "cdc_reconcile",
                  "dbt_build": "dbt_build", "warehouse_quality_checks": "warehouse_checks",
                  "final_pipeline_report": "final_report"}

    def make(task_id: str, **kw):
        if TARGET == "local":
            return PythonOperator(task_id=task_id, python_callable=_local(local_step[task_id]), **kw)
        return _aws_task(dag, task_id, **kw)

    head = [make(t) for t in ids]
    for a, b in zip(head, head[1:]):
        a >> b
    decide = BranchPythonOperator(task_id="decide_backfill", python_callable=_decide_backfill)
    backfill = make("emr_backfill")
    skip = EmptyOperator(task_id="skip_backfill")
    cdc_apply = make("cdc_apply", trigger_rule="none_failed_min_one_success")
    tail = [cdc_apply] + [make(t) for t in ("cdc_reconciliation", "dbt_build", "warehouse_quality_checks")]
    final = make("final_pipeline_report", trigger_rule="all_done")       # always report, also after a failure
    head[-1] >> decide >> [backfill, skip] >> cdc_apply
    for a, b in zip(tail, tail[1:]):
        a >> b
    tail[-1] >> final
