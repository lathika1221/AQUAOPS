"""Infrastructure definitions stay consistent with the code that uses them.

These are static checks (no AWS calls): Terraform declares the same tables, prefixes and
rules as the Python code, and the configuration passes `terraform validate` when the
terraform binary is available (CI installs it; the test skips otherwise).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TF = ROOT / "infra" / "terraform"


def _tf_default_list(path: Path, var: str) -> list[str]:
    m = re.search(rf'variable "{var}" {{.*?default\s*=\s*\[(.*?)\]', path.read_text(), re.S)
    return re.findall(r'"([^"]+)"', m.group(1))


def test_dqdl_is_generated_from_contract():
    pytest.importorskip("pyspark")
    from aquaops_aws.spark.quality import telemetry_dqdl
    assert (ROOT / "infra/glue/dq/silver_telemetry.dqdl").read_text() == telemetry_dqdl()


def test_glue_table_files_match_catalog_definitions():
    from aquaops_aws.catalog import definitions
    defs = definitions()
    files = {p.stem: json.loads(p.read_text()) for p in (ROOT / "infra/glue/tables").glob("*.json")}
    assert files == json.loads(json.dumps(defs))


def test_dms_tables_match_primary_keys():
    from aquaops_aws.cdc.tables import PRIMARY_KEYS
    tables = _tf_default_list(TF / "modules/dms/variables.tf", "tables")
    assert sorted(tables) == sorted(PRIMARY_KEYS)
    assert sorted(_tf_default_list(TF / "modules/glue/variables.tf", "cdc_tables")) == sorted(PRIMARY_KEYS)


def test_lake_retention_matches_code():
    from aquaops_aws.lake import RETENTION_DAYS
    text = (TF / "modules/lake/variables.tf").read_text()
    block = re.search(r'variable "retention_days" {.*?default = {(.*?)}', text, re.S).group(1)
    tf = {k: int(v) for k, v in re.findall(r'"([^"]+)"\s*=\s*(\d+)', block)}
    assert tf == RETENTION_DAYS


def test_resource_names_match_runtime_config():
    """Names the Lambdas, DAG and health checks derive from AQUAOPS_ENV must be the ones Terraform creates."""
    from aquaops_aws.config import PlatformConfig
    os.environ.pop("AQUAOPS_KINESIS_STREAM", None)
    cfg = PlatformConfig.from_env()
    prefix = f"aquaops-{cfg.env}"
    assert cfg.stream_name == f"{prefix}-telemetry"
    assert cfg.state_table == f"{prefix}-state" and cfg.ledger_table == f"{prefix}-event-ledger"
    mods = TF / "modules"
    assert '"${var.prefix}-telemetry"' in (mods / "kinesis/main.tf").read_text()
    assert '"${var.prefix}-state"' in (mods / "dynamodb/main.tf").read_text()
    assert '"${var.prefix}-event-ledger"' in (mods / "dynamodb/main.tf").read_text()
    assert '"${var.prefix}-ops-cdc"' in (mods / "dms/main.tf").read_text()
    assert '"${var.prefix}-telemetry-etl"' in (mods / "glue/main.tf").read_text()


def test_hourly_billed_services_are_off_by_default():
    text = (TF / "envs/dev/variables.tf").read_text()
    for flag in ("enable_aurora", "enable_dms", "enable_redshift"):
        assert re.search(rf'variable "{flag}" {{.*?default\s*=\s*false', text, re.S), flag
    assert "start_replication_task    = false" in (TF / "modules/dms/main.tf").read_text()


def test_no_credentials_in_infra():
    pat = re.compile(r"(AKIA[0-9A-Z]{16}|aws_secret_access_key\s*=|password\s*=\s*\"[^\"]+\")", re.I)
    hits = [str(p) for p in TF.rglob("*.tf") if pat.search(p.read_text())]
    assert not hits, hits


@pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")
def test_terraform_fmt_and_validate(tmp_path):
    env = {**os.environ, "TF_DATA_DIR": str(tmp_path / ".tf"), "TF_IN_AUTOMATION": "1"}
    subprocess.run(["terraform", "fmt", "-check", "-recursive", str(TF)], check=True, env=env)
    d = TF / "envs" / "dev"
    subprocess.run(["terraform", f"-chdir={d}", "init", "-backend=false", "-input=false"], check=True, env=env,
                   capture_output=True)
    r = subprocess.run(["terraform", f"-chdir={d}", "validate", "-json"], env=env, capture_output=True, text=True)
    out = json.loads(r.stdout)
    assert out["valid"], out["diagnostics"]


def test_catalog_schema_update_against_moto_glue(moto_aws):
    """Additive column: applied. Type change or removal: refused, table unchanged (Moto Glue, not AWS)."""
    import boto3

    from aquaops_aws.catalog import apply_update, definitions
    glue = boto3.client("glue", region_name="us-east-1")
    d = definitions()["bronze.telemetry"]
    glue.create_database(DatabaseInput={"Name": "aquaops_test_bronze"})
    glue.create_table(DatabaseName="aquaops_test_bronze", TableInput={
        "Name": "telemetry", "TableType": "EXTERNAL_TABLE", "PartitionKeys": d["partition_keys"],
        "StorageDescriptor": {"Columns": d["columns"], "Location": "s3://lake/bronze/telemetry/"}})
    added = d["columns"] + [{"Name": "new_optional_field", "Type": "double", "Comment": "test"}]
    assert apply_update(glue, "aquaops_test_bronze", "telemetry", added)["action"] == "add_columns"
    cols = glue.get_table(DatabaseName="aquaops_test_bronze", Name="telemetry")["Table"]["StorageDescriptor"]["Columns"]
    assert [c["Name"] for c in cols][-1] == "new_optional_field"
    retyped = [{**c, "Type": "string"} if c["Name"] == "p_it_kw" else c for c in added]
    with pytest.raises(RuntimeError, match="incompatible"):
        apply_update(glue, "aquaops_test_bronze", "telemetry", retyped)
    with pytest.raises(RuntimeError, match="incompatible"):
        apply_update(glue, "aquaops_test_bronze", "telemetry", added[1:])
    after = glue.get_table(DatabaseName="aquaops_test_bronze", Name="telemetry")["Table"]["StorageDescriptor"]["Columns"]
    assert after == cols
