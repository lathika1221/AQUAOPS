"""Airflow task callables for the ``aws`` target (boto3 through the Airflow AWS connection).

NOT EXECUTED in this repository: no AWS account was available. The code is parsed and unit-tested
with stubbed clients only (tests/p2/airflow). Each function raises on a failed check so the
DAG run fails visibly; nothing here changes equipment or production systems.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

AWS_CONN = os.environ.get("AQUAOPS_AWS_CONN_ID", "aws_default")
ENV = os.environ.get("AQUAOPS_ENV", "dev")
PREFIX = f"aquaops-{ENV}"


def _client(svc: str):
    from airflow.providers.amazon.aws.hooks.base_aws import AwsBaseHook
    return AwsBaseHook(aws_conn_id=AWS_CONN, client_type=svc).get_conn()


def _metric(cw: Any, ns: str, name: str, dims: dict[str, str], stat: str, minutes: int = 60) -> float | None:
    end = datetime.now(timezone.utc)
    r = cw.get_metric_statistics(Namespace=ns, MetricName=name, Dimensions=[{"Name": k, "Value": v} for k, v in dims.items()],
                                 StartTime=end - timedelta(minutes=minutes), EndTime=end, Period=minutes * 60, Statistics=[stat])
    pts = r.get("Datapoints", [])
    return float(pts[0][stat]) if pts else None


def emr_job_driver(lake_root: str, start: str, end: str, cs: str, ce: str) -> dict[str, Any]:
    """Job driver for the EMR Serverless application. Python 3.12 and the P0/P1 dependencies
    come from the custom application image (docker/emr.Dockerfile); the repository code is
    shipped as a zip so a code change does not need an image rebuild."""
    art = os.environ.get("AQUAOPS_ARTIFACTS_URI", "s3://unset")
    return {"sparkSubmit": {
        "entryPoint": f"{art}/jobs/emr_backfill_reconcile.py",
        "entryPointArguments": ["--lake-root", lake_root, "--start", start, "--end", end, "--compare-start", cs,
                                "--compare-end", ce, "--runtime", "emr", "--table-format", "iceberg"],
        # resource configuration for the measured workload (see docs/p2/SPARK.md for the sizing)
        "sparkSubmitParameters": " ".join([
            f"--conf spark.submit.pyFiles={art}/pkg/aquaops_src.zip",
            "--conf spark.emr-serverless.driverEnv.PYSPARK_PYTHON=/usr/local/bin/python3.12",
            "--conf spark.executorEnv.PYSPARK_PYTHON=/usr/local/bin/python3.12",
            "--conf spark.driver.cores=2 --conf spark.driver.memory=4g",
            "--conf spark.executor.cores=4 --conf spark.executor.memory=8g",
            "--conf spark.dynamicAllocation.enabled=true --conf spark.dynamicAllocation.maxExecutors=4",
            "--conf spark.sql.shuffle.partitions=48",
            "--conf spark.jars=/usr/share/aws/iceberg/lib/iceberg-spark3-runtime.jar"])}}


def emr_configuration_overrides() -> dict[str, Any]:
    logs = os.environ.get("AQUAOPS_LOGS_URI", "s3://unset")
    return {"monitoringConfiguration": {"s3MonitoringConfiguration": {"logUri": f"{logs}/emr-serverless/"},
                                        "cloudWatchLoggingConfiguration": {"enabled": True, "logGroupName": f"/aquaops/{ENV}/emr"}}}


def _aurora_sql(sql: str) -> list[dict[str, Any]]:
    rds = _client("rds-data")
    r = rds.execute_statement(resourceArn=os.environ["AQUAOPS_AURORA_CLUSTER_ARN"], secretArn=os.environ["AQUAOPS_AURORA_SECRET_ARN"],
                              database=os.environ.get("AQUAOPS_AURORA_DATABASE", "aquaops"), sql=sql, formatRecordsAs="JSON")
    return json.loads(r.get("formattedRecords") or "[]")


def replay_or_ingest(**context) -> dict[str, Any]:
    """On AWS the producer is started separately for a measured test window. This task writes the
    run's CDC heartbeat (ops.cdc_beat()) so cdc_reconciliation can prove its input is from this run."""
    beat = _aurora_sql("SELECT ops.cdc_beat() AS beat_seq, clock_timestamp() AS beat_at")[0]
    return {"note": "producer runs outside the DAG on AWS (python -m aquaops_aws.ingest.kinesis_producer)",
            "heartbeat_seq": int(beat["beat_seq"]), "heartbeat_at": str(beat["beat_at"])}


def ingestion_health_check(**context) -> dict[str, Any]:
    cw = _client("cloudwatch")
    stream, f_proc = f"{PREFIX}-telemetry", f"{PREFIX}-stream-processor"
    m = {"kinesis_incoming_records": _metric(cw, "AWS/Kinesis", "IncomingRecords", {"StreamName": stream}, "Sum"),
         "kinesis_iterator_age_ms_max": _metric(cw, "AWS/Kinesis", "GetRecords.IteratorAgeMilliseconds", {"StreamName": stream}, "Maximum"),
         "lambda_errors": _metric(cw, "AWS/Lambda", "Errors", {"FunctionName": f_proc}, "Sum"),
         "lambda_duration_ms_avg": _metric(cw, "AWS/Lambda", "Duration", {"FunctionName": f_proc}, "Average")}
    if (m["lambda_errors"] or 0) > 0:
        raise RuntimeError(f"stream processor Lambda reported errors: {m}")
    if (m["kinesis_iterator_age_ms_max"] or 0) > 15 * 60 * 1000:
        raise RuntimeError(f"Kinesis consumers are more than 15 min behind: {m}")
    return m


def validate_raw(**context) -> dict[str, Any]:
    s3 = _client("s3")
    bucket = os.environ["AQUAOPS_LAKE_BUCKET"]
    prefix = f"raw/telemetry/ingest_date={context['ds']}/"
    n = size = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            n += 1
            size += o["Size"]
    if n == 0:
        raise RuntimeError(f"no raw objects under s3://{bucket}/{prefix}")
    return {"objects": n, "bytes": size}


def glue_catalog_update(**context) -> dict[str, Any]:
    from aquaops_aws.catalog import apply_update, definitions
    glue = _client("glue")
    out = {}
    for name, d in definitions().items():
        zone, table = name.split(".")
        out[name] = apply_update(glue, f"aquaops_{ENV}_{zone}", table, d["columns"])
    return out


def _metric_points(cw: Any, ns: str, name: str, dims: dict[str, str], minutes: int = 30) -> list[tuple[datetime, float]]:
    end = datetime.now(timezone.utc)
    r = cw.get_metric_statistics(Namespace=ns, MetricName=name, Dimensions=[{"Name": k, "Value": v} for k, v in dims.items()],
                                 StartTime=end - timedelta(minutes=minutes), EndTime=end, Period=60, Statistics=["Maximum"])
    return [(p["Timestamp"], float(p["Maximum"])) for p in r.get("Datapoints", [])]


def cdc_reconciliation(**context) -> dict[str, Any]:
    """Fails unless the CDC input is current (cdc.freshness.gate), then reconciles Aurora (Data API)
    with the lake snapshot (Athena) row by row."""
    import awswrangler as wr

    from aquaops_aws.cdc.freshness import gate
    from aquaops_aws.orchestration.aws_reconcile import reconcile_all
    dms = _client("dms")
    tasks = dms.describe_replication_tasks(Filters=[{"Name": "replication-task-id", "Values": [f"{PREFIX}-ops-cdc"]}])["ReplicationTasks"]
    if not tasks:
        raise RuntimeError(f"DMS task {PREFIX}-ops-cdc does not exist (enable_dms = false?)")
    task = tasks[0]
    cw = _client("cloudwatch")
    dims = {"ReplicationInstanceIdentifier": f"{PREFIX}-dms", "ReplicationTaskIdentifier": task["ReplicationTaskArn"].rsplit(":", 1)[-1]}
    beat = (context["ti"].xcom_pull(task_ids="replay_or_ingest") or {}).get("heartbeat_seq")
    lake = wr.athena.read_sql_query("SELECT max(beat_seq) AS s FROM ops_cdc_heartbeat WHERE NOT _deleted",
                                    database=f"aquaops_{ENV}_silver")
    lake_seq = None if lake.empty or lake["s"].isna().all() else int(lake["s"].iloc[0])
    fresh = gate(task["Status"], _metric_points(cw, "AWS/DMS", "CDCLatencyTarget", dims), beat, lake_seq, datetime.now(timezone.utc))
    fresh["cdc_latency_source_s_max"] = _metric(cw, "AWS/DMS", "CDCLatencySource", dims, "Maximum")
    rec = reconcile_all()
    if not all(r["passed"] for r in rec):
        raise RuntimeError(f"CDC reconciliation failed: {[r for r in rec if not r['passed']]}")
    return {"freshness": fresh, "tables": len(rec)}


def dbt_build(**context) -> dict[str, Any]:
    proj = os.environ.get("AQUAOPS_DBT_PROJECT", "/opt/aquaops/dbt/aquaops_warehouse")
    env = {**os.environ, "AQUAOPS_DBT_TARGET": "redshift"}
    for cmd in (["build"], ["source", "freshness"]):
        p = subprocess.run(["dbt", *cmd, "--project-dir", proj, "--profiles-dir", proj], env=env, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stdout[-3000:])
    return json.loads(open(f"{proj}/target/run_results.json").read())["elapsed_time"]


def warehouse_quality_checks(**context) -> dict[str, Any]:
    from aquaops_aws.warehouse.redshift import data_api_executor
    from aquaops_aws.warehouse.benchmark import run_workload
    ex = data_api_executor(_client("redshift-data"), os.environ["AQUAOPS_REDSHIFT_WORKGROUP"], os.environ.get("AQUAOPS_REDSHIFT_DB", "aquaops"))
    return {"benchmark": run_workload(ex, "analytics_marts", repeat=3)}


def final_pipeline_report(**context) -> dict[str, Any]:
    s3 = _client("s3")
    ti = context["ti"]
    rep = {"run_id": context["run_id"], "target": "aws", "generated_at": datetime.now(timezone.utc).isoformat(), "synthetic": True,
           "dag_state": {t.task_id: t.state for t in context["dag_run"].get_task_instances()} if "dag_run" in context else {}}
    s3.put_object(Bucket=os.environ["AQUAOPS_LAKE_BUCKET"], Key=f"reports/pipeline/run_id={context['run_id']}/report.json",
                  Body=json.dumps(rep, default=str).encode())
    ti.xcom_push(key="report", value=rep)
    return rep
