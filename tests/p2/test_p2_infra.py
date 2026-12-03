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


ACCOUNT_ROLES = {
    "dms-vpc-role": "arn:${local.partition}:iam::aws:policy/service-role/AmazonDMSVPCManagementRole",
    "dms-cloudwatch-logs-role": "arn:${local.partition}:iam::aws:policy/service-role/AmazonDMSCloudWatchLogsRole",
}


def _blocks(text: str, kind: str, rtype: str) -> dict[str, str]:
    """Top-level `<kind> "<rtype>" "<name>" { ... }` blocks by name (brace matching)."""
    out = {}
    for m in re.finditer(rf'^{kind} "{rtype}" "([^"]+)" {{', text, re.M):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out[m.group(1)] = text[m.start():i]
    return out


def test_environments_never_own_account_level_dms_roles():
    """Account-wide DMS roles must not be created (or destroyed) by an environment stack."""
    for p in [*(TF / "envs").rglob("*.tf"), *(TF / "modules").rglob("*.tf")]:
        text = p.read_text()
        for role in ACCOUNT_ROLES:
            assert not re.search(rf'resource "aws_iam_role" "[^"]+" {{[^}}]*name\s*=\s*"{role}"', text), (p, role)
    dms = (TF / "modules/dms/main.tf").read_text()
    lookup = _blocks(dms, "data", "aws_iam_role")["account"]
    assert all(f'"{r}"' in lookup for r in ACCOUNT_ROLES)
    assert "var.enabled ?" in lookup, "lookups must only run when DMS is enabled"
    assert "strcontains" not in dms, "trust policies are checked semantically, not by substring"
    check = re.search(r'module "account_role_trust" {.*?\n}', dms, re.S).group(0)
    assert '"../iam_trust_check"' in check and "data.aws_iam_role.account" in check
    assert "data.aws_caller_identity.current[0].account_id" in check
    subnet_group = _blocks(dms, "resource", "aws_dms_replication_subnet_group")["this"]
    assert "data.aws_iam_role.account" in subnet_group and "module.account_role_trust" in subnet_group
    assert '"EnableLogging": true' in (TF / "modules/dms/templates/task_settings.json.tftpl").read_text()


def test_account_stack_defines_dms_roles_safely():
    text = "\n".join(p.read_text() for p in (TF / "account").glob("*.tf"))
    roles = _blocks(text, "resource", "aws_iam_role")
    names = {re.search(r'name\s*=\s*"([^"]+)"', b).group(1): b for b in roles.values()}
    assert set(names) == set(ACCOUNT_ROLES)
    for name, block in names.items():
        assert "prevent_destroy = true" in block, name
        assert "data.aws_iam_policy_document.dms_trust.json" in block, name
        assert f'local.dms_roles["{name}"].policy_arn' in text and ACCOUNT_ROLES[name] in text
    for block in _blocks(text, "resource", "aws_iam_role_policy_attachment").values():
        assert "prevent_destroy = true" in block
    trust = _blocks(text, "data", "aws_iam_policy_document")["dms_trust"]
    assert '"dms.amazonaws.com"' in trust and trust.count("identifiers") == 1
    assert re.findall(r"actions\s*=\s*\[([^]]*)\]", trust) == ['"sts:AssumeRole"'], "AssumeRole only (no TagSession)"
    assert re.search(r'test\s*=\s*"StringEquals"\s*variable\s*=\s*"aws:SourceAccount"\s*values\s*=\s*\[local.account_id\]', trust)
    assert "data.aws_caller_identity.current.account_id" in text
    assert "allowed_account_ids = var.allowed_account_ids" in text
    assert len(re.findall(r"^import {", text, re.M)) == 4 and "var.adopt_existing_roles" in text
    assert text.count("condition     = module.dms_trust_check.valid") == 2, "both roles must pass the trust check"


def test_account_and_env_state_keys_are_distinct():
    """Each root has an S3 backend example with its own key; no real bucket is committed."""
    keys = {}
    for root in ("account", "envs/dev"):
        text = (TF / root / "backend.tf.example").read_text()
        keys[root] = re.search(r'key\s*=\s*"([^"]+)"', text).group(1)
        assert re.search(r'bucket\s*=\s*"REPLACE-[^"]*"', text), root
        # the organisation SCP allows regional requests only in ap-southeast-2, so the state bucket lives there
        assert re.search(r'region\s*=\s*"ap-southeast-2"', text) and re.search(r"encrypt\s*=\s*true", text), root
        assert "us-east-1" not in text, root
        assert re.search(r"use_lockfile\s*=\s*true", text), root
        assert not re.search(r"(access_key|secret_key|profile|dynamodb_table)\s*=", text), root
        assert not (TF / root / "backend.tf").exists() or "backend.tf" in (ROOT / ".gitignore").read_text()
    assert keys == {"account": "aquaops/account/terraform.tfstate", "envs/dev": "aquaops/dev/terraform.tfstate"}
    assert "infra/terraform/**/backend.tf" in (ROOT / ".gitignore").read_text()


@pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")
def test_trust_policy_check_terraform_tests(tmp_path):
    """Runs modules/iam_trust_check/tests (correct policy, wrong account, missing SourceAccount,
    wrong principal, missing AssumeRole, malformed JSON, extra unrestricted Allow, ...). No provider."""
    env = {**os.environ, "TF_DATA_DIR": str(tmp_path / ".tf"), "TF_IN_AUTOMATION": "1"}
    d = TF / "modules" / "iam_trust_check"
    subprocess.run(["terraform", f"-chdir={d}", "init", "-backend=false", "-input=false"], check=True, env=env,
                   capture_output=True)
    r = subprocess.run(["terraform", f"-chdir={d}", "test", "-no-color"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    passed = re.search(r"(\d+) passed, 0 failed", r.stdout)
    assert passed and int(passed.group(1)) >= 18, r.stdout


def test_teardown_never_touches_account_stack():
    script = (ROOT / "scripts/p2_teardown.sh").read_text()
    assert "infra/terraform/account" not in script and 'TFDIR="$ROOT/infra/terraform/envs/$ENV"' in script
    assert "iam delete-role" not in script and "dms-cloudwatch-logs-role" not in script


@pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")
@pytest.mark.parametrize("stack", ["envs/dev", "account"])
def test_terraform_fmt_and_validate(tmp_path, stack):
    env = {**os.environ, "TF_DATA_DIR": str(tmp_path / ".tf"), "TF_IN_AUTOMATION": "1"}
    subprocess.run(["terraform", "fmt", "-check", "-recursive", str(TF)], check=True, env=env)
    d = TF / stack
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
