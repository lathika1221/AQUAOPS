"""Airflow DAG parsing, structure, branching and task execution (Airflow 3.x).

Run in an environment with Airflow installed (CI job p2-airflow); skipped otherwise.
Task execution uses stub step functions, so it tests orchestration, not the steps
(the steps have their own tests and the local end-to-end run).
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("airflow.sdk")   # not just "airflow": the repo's airflow/ folder is importable as a namespace package

DAGS = Path(__file__).resolve().parents[3] / "airflow" / "dags"
ORDER = ["replay_or_ingest", "ingestion_health_check", "validate_raw", "glue_catalog_update", "glue_etl", "decide_backfill",
         "emr_backfill", "skip_backfill", "cdc_apply", "cdc_reconciliation", "dbt_build", "warehouse_quality_checks",
         "final_pipeline_report"]


def _load(target: str):
    os.environ["AQUAOPS_TARGET"] = target
    sys.path.insert(0, str(DAGS))
    if "aquaops_p2_pipeline" in sys.modules:
        del sys.modules["aquaops_p2_pipeline"]
    mod = importlib.import_module("aquaops_p2_pipeline")
    sys.path.remove(str(DAGS))
    return mod.dag


def _edges(dag) -> set[tuple[str, str]]:
    return {(t.task_id, d) for t in dag.tasks for d in t.downstream_task_ids}


def test_dagbag_has_no_import_errors():
    from airflow.models.dagbag import DagBag
    for target in ("local", "aws"):
        os.environ["AQUAOPS_TARGET"] = target
        bag = DagBag(dag_folder=str(DAGS), include_examples=False)
        assert bag.import_errors == {}, bag.import_errors
        assert "aquaops_p2_pipeline" in bag.dags


def test_both_targets_have_the_same_graph():
    local, aws = _load("local"), _load("aws")
    assert sorted(t.task_id for t in local.tasks) == sorted(ORDER) == sorted(t.task_id for t in aws.tasks)
    assert _edges(local) == _edges(aws)
    assert {type(t).__name__ for t in aws.tasks} >= {"GlueJobOperator", "EmrServerlessStartJobOperator"}
    assert local.max_active_runs == 1 and "synthetic" in local.tags


def test_dependency_order_and_trigger_rules():
    dag = _load("local")
    e = _edges(dag)
    chain = ["replay_or_ingest", "ingestion_health_check", "validate_raw", "glue_catalog_update", "glue_etl", "decide_backfill"]
    assert all((a, b) in e for a, b in zip(chain, chain[1:]))
    assert {("decide_backfill", "emr_backfill"), ("decide_backfill", "skip_backfill"), ("emr_backfill", "cdc_apply"),
            ("skip_backfill", "cdc_apply"), ("warehouse_quality_checks", "final_pipeline_report")} <= e
    assert dag.get_task("cdc_apply").trigger_rule == "none_failed_min_one_success"
    assert dag.get_task("final_pipeline_report").trigger_rule == "all_done"
    assert dag.default_args["retries"] == 2


def test_branch_callable():
    dag = _load("local")
    fn = dag.get_task("decide_backfill").python_callable
    assert fn(params={"run_backfill": True}) == "emr_backfill"
    assert fn(params={"run_backfill": False}) == "skip_backfill"


@pytest.fixture()
def airflow_db():
    """Migrates the metadata DB configured for this process (AIRFLOW_HOME / sql_alchemy_conn, set before pytest starts)."""
    import subprocess
    r = subprocess.run([sys.executable, "-m", "airflow", "db", "migrate"], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip(f"airflow db migrate failed: {r.stderr[-500:]}")
    yield


def test_dag_runs_in_dry_run_mode(airflow_db, tmp_path):
    """`airflow dags test` (real scheduler loop, real task execution) with steps in dry-run mode."""
    import subprocess
    run_dir = tmp_path / "run"
    env = {**os.environ, "AQUAOPS_TARGET": "local", "AQUAOPS_PIPELINE_DRY_RUN": "1", "AQUAOPS_RUN_DIR": str(run_dir),
           "AIRFLOW__CORE__DAGS_FOLDER": str(DAGS)}
    for conf, expect_backfill in (('{"run_backfill": false}', False), ('{"run_backfill": true}', True)):
        if run_dir.exists():
            import shutil
            shutil.rmtree(run_dir)
        r = subprocess.run([sys.executable, "-m", "airflow", "dags", "test", "aquaops_p2_pipeline", "-c", conf],
                           capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
        calls = (run_dir / "dry_run_order.txt").read_text().split()
        want = ["replay_and_ingest", "ingestion_health", "validate_raw", "catalog_update", "glue_etl",
                *(["emr_backfill"] if expect_backfill else []), "cdc_apply", "cdc_reconcile", "dbt_build", "warehouse_checks",
                "final_report"]
        assert calls == want
