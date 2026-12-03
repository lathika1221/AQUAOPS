"""Static checks on the SQS-first MVP (docs/P2_SQS_MVP.md). Nothing here talks to AWS.

Resource sets come from the committed offline plans against Moto
(reports/p2/terraform/plan_summary_mvp_sqs_only*.json, regenerated and diffed by p2-ci.yml),
and the IAM/queue/Lambda settings are read from the Terraform source.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TF = ROOT / "infra/terraform"
DEV = TF / "envs/dev"
MVP = DEV / "stages/mvp-sqs-only.tfvars.example"
REPORTS = ROOT / "reports/p2/terraform"
COST = ROOT / "reports/p2/cost"

FORBIDDEN_IN_MVP = ("aws_kinesis_", "aws_vpc", "aws_subnet", "aws_nat_gateway", "aws_route_table", "aws_eip",
                    "aws_security_group", "aws_vpc_endpoint", "aws_glue_", "aws_emrserverless_", "aws_rds_",
                    "aws_db_", "aws_dms_", "aws_redshift", "aws_secretsmanager_")


def tfvars(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            k, v = (x.strip() for x in line.split("=", 1))
            out[k] = v
    return out


def plan(name: str) -> dict:
    return json.loads((REPORTS / name).read_text())


def block(text: str, header: str) -> str:
    i = text.index(header)
    depth, j = 0, text.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        j += 1
        if depth == 0:
            return text[i:j]


# ---------- stage file ----------

def test_mvp_stage_turns_off_kinesis_and_every_idle_billed_or_unused_service():
    v = tfvars(MVP)
    assert v["enable_kinesis"] == v["enable_kinesis_consumers"] == "false"
    assert v["enable_sqs"] == v["enable_sqs_consumer"] == "true"
    for flag in ("enable_network", "enable_glue", "enable_emr", "enable_aurora", "enable_dms", "enable_redshift"):
        assert v[flag] == "false", flag
    assert v["sqs_event_source_enabled"] == "false", "no polling (billed empty receives) outside a test window"
    assert float(v["monthly_budget_usd"]) <= 10


def test_mvp_stage_commits_nothing_identifying():
    text = MVP.read_text()
    v = tfvars(MVP)
    declared = set(re.findall(r'^variable\s+"([a-z_]+)"', (DEV / "variables.tf").read_text(), re.M))
    assert set(v) <= declared, set(v) - declared
    for banned in ("allowed_account_ids", "region", "alert_emails", "allow_no_alert_recipients"):
        assert banned not in v
    assert not re.search(r"\b\d{12}\b", text) and not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    for k in ("lambda_image_uri", "kinesis_lambda_image_uri", "sqs_lambda_image_uri", "emr_image_uri"):
        assert v[k] == '""', k


def test_default_region_is_sydney():
    text = (DEV / "variables.tf").read_text()
    assert re.search(r'variable "region" {[^}]*default\s*=\s*"ap-southeast-2"', text, re.S)


# ---------- committed offline plans ----------

@pytest.mark.parametrize("name", ["plan_summary_mvp_sqs_only.json", "plan_summary_mvp_sqs_only_window.json"])
def test_mvp_plans_create_no_kinesis_network_or_batch_resources(name):
    s = plan(name)
    assert s["actions"] == {"create": s["resources_to_create"]}
    bad = [t for t in s["by_type"] if t.startswith(FORBIDDEN_IN_MVP)]
    assert not bad, bad
    assert s["by_type"]["aws_sqs_queue"] == 2                 # telemetry FIFO + its FIFO DLQ; no Kinesis on-failure queue
    assert s["by_type"]["aws_sqs_queue_redrive_allow_policy"] == 1 and s["by_type"]["aws_sqs_queue_policy"] == 2
    assert s["by_type"]["aws_dynamodb_table"] == 2
    assert s["by_type"]["aws_iam_role"] == 1                  # the SQS consumer's execution role only
    assert set(s["by_module"]) <= {"dynamodb", "iam", "lake", "lambda", "observability", "sqs", "root"}


def test_mvp_idle_plan_has_no_function_and_window_plan_has_exactly_the_sqs_consumer():
    idle, window = plan("plan_summary_mvp_sqs_only.json"), plan("plan_summary_mvp_sqs_only_window.json")
    assert "aws_lambda_function" not in idle["by_type"]
    assert window["by_type"]["aws_lambda_function"] == 1
    assert window["by_type"]["aws_lambda_event_source_mapping"] == 1
    assert window["resources_to_create"] - idle["resources_to_create"] == 4   # function, mapping, log group, errors alarm
    assert "-var sqs_event_source_enabled=true" in window["flags"]


def test_ci_regenerates_the_mvp_plans():
    wf = (ROOT / ".github/workflows/p2-ci.yml").read_text()
    assert "P2_TF_SUMMARY_NAME=plan_summary_mvp_sqs_only.json" in wf
    assert "P2_TF_SUMMARY_NAME=plan_summary_mvp_sqs_only_window.json" in wf
    assert "stages/mvp-sqs-only.tfvars.example" in wf


# ---------- Terraform source: independence of the two paths ----------

def test_transports_and_consumers_are_independently_switchable():
    main = (DEV / "main.tf").read_text()
    assert re.search(r'module "kinesis" {\s*count\s*=\s*var.enable_kinesis \? 1 : 0', main)
    assert re.search(r'module "sqs" {\s*count\s*=\s*var.enable_sqs \? 1 : 0', main)
    assert re.search(r'module "network" {\s*count\s*=\s*local.network_enabled \? 1 : 0', main)
    assert re.search(r'module "glue" {\s*count\s*=\s*var.enable_glue \? 1 : 0', main)
    assert re.search(r'module "emr_serverless" {\s*count\s*=\s*var.enable_emr \? 1 : 0', main)
    assert "kinesis_consumers_enabled = var.enable_kinesis && var.enable_kinesis_consumers" in main
    assert "sqs_consumer_enabled      = var.enable_sqs && var.enable_sqs_consumer" in main
    # separate images, with the old shared variable as a fallback for the existing Kinesis stages
    assert 'var.kinesis_lambda_image_uri != "" ? var.kinesis_lambda_image_uri : var.lambda_image_uri' in main
    assert 'var.sqs_lambda_image_uri != "" ? var.sqs_lambda_image_uri : var.lambda_image_uri' in main
    for mod in ("network", "kinesis", "sqs", "glue", "emr_serverless"):
        assert f"from = module.{mod}\n  to   = module.{mod}[0]" in main, mod


def test_lambda_module_deploys_each_path_on_its_own_image():
    text = (TF / "modules/lambda/main.tf").read_text()
    assert 'deploy_kinesis = var.kinesis_consumers_enabled && var.kinesis_image_uri != ""' in text
    assert 'deploy_sqs     = var.sqs_consumer_enabled && var.sqs_image_uri != ""' in text
    fn = block(text, 'resource "aws_lambda_function" "sqs_processor"')
    assert "image_uri     = var.sqs_image_uri" in fn
    # unreserved: reserving any concurrency must leave 100 units unreserved, impossible on a quota of 10
    assert "reserved_concurrent_executions = -1" in fn
    assert "var.sqs_visibility_timeout_seconds >= 6 * var.sqs_timeout_seconds" in fn
    kfn = block(text, 'resource "aws_lambda_function" "fn"')
    assert "image_uri     = var.kinesis_image_uri" in kfn
    esm = block(text, 'resource "aws_lambda_event_source_mapping" "sqs"')
    assert 'function_response_types = ["ReportBatchItemFailures"]' in esm
    assert "batch_size              = 10" in esm and "enabled                 = var.sqs_event_source_enabled" in esm
    assert "maximum_concurrency = var.sqs_max_concurrency" in esm, "the mapping is the only SQS concurrency cap"
    # the Kinesis consumers keep their own reserved concurrency setting (not changed by the SQS fix)
    assert "reserved_concurrent_executions = var.reserved_concurrency" in kfn
    assert "provisioned_poller_config" not in text, "provisioned mode bills for event pollers"
    assert re.search(r'resource "aws_sqs_queue" "on_failure" {\s*count\s*=\s*var.kinesis_consumers_enabled', text)


def test_sqs_max_concurrency_defaults_to_the_sqs_minimum():
    text = (TF / "modules/lambda/variables.tf").read_text()
    var = block(text, 'variable "sqs_max_concurrency"')
    assert re.search(r"default\s*=\s*2\s", var)
    assert "var.sqs_max_concurrency >= 2 && var.sqs_max_concurrency <= 10" in var


def test_sqs_queue_keeps_fifo_sse_and_redrive():
    text = (TF / "modules/sqs/main.tf").read_text()
    for name in ("dead_letter", "telemetry"):
        q = block(text, f'resource "aws_sqs_queue" "{name}"')
        assert "fifo_queue                  = true" in q and "sqs_managed_sse_enabled     = true" in q, name
        assert "content_based_deduplication = false" in q, "dedup ids come from the producer (event_id)"
        assert "kms_master_key_id" not in q, "SSE-SQS, not a KMS key (no key fee, no kms permission)"
    tq = block(text, 'resource "aws_sqs_queue" "telemetry"')
    assert "deadLetterTargetArn = aws_sqs_queue.dead_letter.arn" in tq and "maxReceiveCount     = var.max_receive_count" in tq
    allow = block(text, 'resource "aws_sqs_queue_redrive_allow_policy" "dead_letter"')
    assert '"byQueue"' in allow and "aws_sqs_queue.telemetry.arn" in allow
    tls = block(text, 'data "aws_iam_policy_document" "tls_only"')
    assert '"aws:SecureTransport"' in tls and 'effect    = "Deny"' in tls
    dev = (DEV / "main.tf").read_text()
    assert "max_receive_count          = 5" in dev
    assert "sqs_visibility_timeout    = 720" in dev and "timeout       = var.sqs_timeout_seconds" in (TF / "modules/lambda/main.tf").read_text()


# ---------- IAM: least privilege for the SQS consumer ----------

def _sqs_policy() -> str:
    return block((TF / "modules/iam/main.tf").read_text(), 'data "aws_iam_policy_document" "sqs_stream_processor"')


def test_sqs_consumer_policy_is_least_privilege():
    pol = _sqs_policy()
    actions = set(re.findall(r'"((?:sqs|s3|dynamodb|logs|kinesis|kms|rds-data|secretsmanager):[A-Za-z*]+)"', pol))
    assert {a for a in actions if a.startswith("sqs:")} == {"sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"}
    assert {a for a in actions if a.startswith("s3:")} == {"s3:PutObject"}
    assert {a for a in actions if a.startswith("logs:")} == {"logs:CreateLogStream", "logs:PutLogEvents"}
    ddb = {a for a in actions if a.startswith("dynamodb:")}
    assert ddb and not ddb & {"dynamodb:Scan", "dynamodb:DeleteItem", "dynamodb:DeleteTable", "dynamodb:*"}
    assert not any(a.startswith(("kinesis:", "kms:")) for a in actions)
    assert "*" not in re.findall(r'resources\s*=\s*\[\s*"([^"]*)"', pol)
    assert "resources = [var.sqs_queue_arn]" in pol
    assert '"${local.lake}/raw/telemetry/*"' in pol and '"${local.lake}/processed/stream/*"' in pol
    assert "/aws/lambda/${var.prefix}-sqs-stream-processor:*" in pol


def test_sqs_consumer_policy_covers_every_dynamodb_call_the_code_makes():
    """The state store calls are the contract between the Python code and the IAM policy."""
    src = (ROOT / "src/aquaops_aws/state/dynamo.py").read_text()
    calls = set(re.findall(r"\.(get_item|batch_get_item|query|put_item|update_item|transact_write_items|batch_writer|"
                           r"delete_item|scan)\(", src))
    need = {"get_item": "GetItem", "batch_get_item": "BatchGetItem", "query": "Query", "put_item": "PutItem",
            "update_item": "UpdateItem", "transact_write_items": "TransactWriteItems", "batch_writer": "BatchWriteItem"}
    pol = _sqs_policy()
    missing = [need[c] for c in calls if c in need and f'"dynamodb:{need[c]}"' not in pol]
    # batch_writer is used only by record_ledger (Kinesis path); the SQS path commits the ledger in commit_sqs
    assert missing in ([], ["BatchWriteItem"]), missing
    assert "delete_item" not in calls and "scan" not in calls


def test_roles_exist_only_for_enabled_paths_and_trust_lambda_only():
    text = (TF / "modules/iam/main.tf").read_text()
    assert 'var.kinesis_consumers_enabled ? ["raw-archiver", "stream-processor"] : []' in text
    assert 'var.sqs_consumer_enabled ? ["sqs-stream-processor"] : []' in text
    for role in ("glue", "emr", "dms_s3", "redshift"):
        assert re.search(rf'resource "aws_iam_role" "{role}" {{\s*count\s*=\s*var\.\w+_enabled \? 1 : 0', text), role
    assume = block(text, 'data "aws_iam_policy_document" "assume"')
    assert 'lambda   = "lambda.amazonaws.com"' in assume and 'actions = ["sts:AssumeRole"]' in assume
    assert '"aws:SourceAccount"' in assume and "lambda_trust_require_source_account" in assume


def test_no_nat_gateway_or_always_on_interface_endpoint_anywhere():
    for p in TF.rglob("*.tf"):
        t = p.read_text()
        assert 'resource "aws_nat_gateway"' not in t, p
        assert 'resource "aws_eip"' not in t, p
    net = (TF / "modules/network/main.tf").read_text()
    sm = block(net, 'resource "aws_vpc_endpoint" "secretsmanager"')
    assert "count               = var.enable_secretsmanager_endpoint ? 1 : 0" in sm


# ---------- cost model ----------

def test_cost_estimate_is_sydney_priced_without_free_tier_and_within_the_ceiling():
    snap = json.loads((COST / "pricing_snapshot_ap-southeast-2.json").read_text())
    est = json.loads((COST / "sqs_mvp_cost_estimate.json").read_text())
    assert snap["region"] == est["region"] == "ap-southeast-2"
    assert all(v["usagetype"].startswith(("APS2-", "ap-southeast-2-")) for v in snap["prices"].values())
    assert all(v["usd"] > 0 for v in snap["prices"].values()), "a free-tier row was used"
    assert snap["prices"]["dynamodb_storage_gb_month"]["tier_begin"] > 0       # the free 25 GB row is skipped
    assert est["ceiling_usd"] == 10 and est["within_ceiling"] is True
    assert est["month_worst_case_polling_on_plus_4_windows_usd"] <= 10
    assert est["idle_month_lines_usd"]["sqs requests (mapping disabled)"] == 0
    # the Terraform state bucket (ap-southeast-2) is priced, small, and part of the idle month
    state = {k: v for k, v in est["idle_month_lines_usd"].items() if "terraform state" in k}
    assert len(state) == 2 and all(0 < v < 0.01 for v in state.values()), state
    assert len(est["not_strictly_cappable"]) >= 6
    assert any("Budgets" in x and "never stops" in x for x in est["not_strictly_cappable"])
    # the estimate's resource basis is the committed plans
    assert est["offline_plans"]["plan_summary_mvp_sqs_only.json"]["resources_to_create"] == \
        plan("plan_summary_mvp_sqs_only.json")["resources_to_create"]


def test_cost_estimate_is_reproducible_from_the_snapshot():
    import importlib.util
    spec = importlib.util.spec_from_file_location("p2_sqs_mvp_cost", ROOT / "scripts/p2_sqs_mvp_cost.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    snap = json.loads((COST / "pricing_snapshot_ap-southeast-2.json").read_text())
    assert mod.estimate(snap) == json.loads((COST / "sqs_mvp_cost_estimate.json").read_text())
