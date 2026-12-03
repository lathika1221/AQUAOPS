"""Static checks on the staged P2 deployment files (docs/P2_AWS_DEPLOYMENT_STAGES.md).

Nothing here talks to AWS. The per-stage resource counts come from offline plans against Moto
(reports/p2/terraform/plan_summary_stage*.json, regenerated and diffed by p2-ci.yml).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "infra/terraform/envs/dev"
STAGES = sorted((DEV / "stages").glob("stage*.tfvars.example"))
TF_REPORTS = ROOT / "reports/p2/terraform"


def tfvars(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            k, v = (x.strip() for x in line.split("=", 1))
            out[k] = v
    return out


def declared_variables() -> set[str]:
    return set(re.findall(r'^variable\s+"([a-z_]+)"', (DEV / "variables.tf").read_text(), re.M))


def test_four_stage_files_exist():
    assert [p.name for p in STAGES] == ["stage1-foundation.tfvars.example", "stage2-lambda.tfvars.example",
                                        "stage3-batch.tfvars.example", "stage4-optional.tfvars.example"]


@pytest.mark.parametrize("path", STAGES, ids=lambda p: p.name)
def test_stage_files_set_only_declared_non_identifying_variables(path):
    vals = tfvars(path)
    assert set(vals) <= declared_variables(), set(vals) - declared_variables()
    # account ids, regions, alert recipients and image URIs are the owner's: never committed here
    for banned in ("allowed_account_ids", "region", "alert_emails", "allow_no_alert_recipients", "extra_tags"):
        assert banned not in vals, banned
    text = path.read_text()
    assert not re.search(r"\b\d{12}\b", text), "an account id is committed"
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), "an email address is committed"
    for k in ("lambda_image_uri", "emr_image_uri"):
        assert vals.get(k, '""') == '""', f"{k} must come from the command line, not this file"
    assert vals.get("disposable") == "true"
    assert vals.get("kinesis_shards") == "1"


@pytest.mark.parametrize("path", STAGES[:3], ids=lambda p: p.name)
def test_stages_1_to_3_keep_the_idle_billing_services_off(path):
    vals = tfvars(path)
    for flag in ("enable_aurora", "enable_dms", "enable_redshift"):
        assert vals.get(flag) == "false", (path.name, flag)


def test_stage4_is_the_only_stage_with_optional_services():
    vals = tfvars(STAGES[3])
    assert {vals.get(f) for f in ("enable_aurora", "enable_dms", "enable_redshift")} == {"true"}
    assert int(vals["aurora_max_acu"]) <= 2


def test_committed_stage_plans_match_the_documented_counts():
    want = {1: 77, 2: 83, 3: 83, 4: 104}
    doc = (ROOT / "docs/P2_AWS_DEPLOYMENT_STAGES.md").read_text()
    for n, count in want.items():
        s = json.loads((TF_REPORTS / f"plan_summary_stage{n}.json").read_text())
        assert s["resources_to_create"] == count, (n, s["resources_to_create"])
        assert s["actions"] == {"create": count}
        assert f"plan_summary_stage{n}.json" in doc
    s1 = json.loads((TF_REPORTS / "plan_summary_stage1.json").read_text())["by_type"]
    s2 = json.loads((TF_REPORTS / "plan_summary_stage2.json").read_text())["by_type"]
    assert "aws_lambda_function" not in s1 and s2["aws_lambda_function"] == 2
    assert "aws_rds_cluster" not in s2 and "aws_dms_replication_instance" not in s2
    # the Kinesis path is unchanged by the SQS MVP: stream + both Kinesis consumers, no SQS consumer
    for n in (1, 2, 3, 4):
        bt = json.loads((TF_REPORTS / f"plan_summary_stage{n}.json").read_text())["by_type"]
        assert bt["aws_kinesis_stream"] == 1 and bt["aws_sqs_queue"] == 1, n      # the Kinesis on-failure queue only
    assert s2["aws_lambda_event_source_mapping"] == 2


@pytest.mark.parametrize("path", STAGES, ids=lambda p: p.name)
def test_kinesis_stages_keep_kinesis_on_and_sqs_off(path):
    vals = tfvars(path)
    assert vals.get("enable_kinesis", "true") == "true" and vals.get("enable_kinesis_consumers", "true") == "true"
    assert vals["enable_sqs"] == "false" and vals["enable_sqs_consumer"] == "false"


def test_ci_regenerates_the_stage_plans_and_never_applies():
    wf = (ROOT / ".github/workflows/p2-ci.yml").read_text()
    for n in range(1, 5):
        assert f"P2_TF_SUMMARY_NAME=plan_summary_stage{n}.json" in wf
    assert "git diff --exit-code -- reports/p2/terraform/" in wf
    assert not re.search(r"terraform\s+(-chdir=\S+\s+)?(apply|destroy|import)\b", wf)


def test_stage_cost_lines_follow_the_stage_plans():
    est = json.loads((ROOT / "reports/p2/cost/cost_estimate.json").read_text())
    stages = est["stages"]
    for n, key in enumerate(sorted(stages), start=1):
        plan = json.loads((TF_REPORTS / f"plan_summary_stage{n}.json").read_text())["by_type"]
        assert stages[key]["alarms"] == plan.get("aws_cloudwatch_metric_alarm", 0), key
    assert stages["stage4_optional"]["test_window_4h_usd"] == est["per_test_run_total_usd"]
    # only stage 4 adds services that bill by the hour beyond the Kinesis shard
    assert [stages[k]["hourly_while_idle_usd"] for k in sorted(stages)][:3] == [0.015] * 3
    assert stages["stage4_optional"]["idle_month_usd"] > est["idle_month_total_usd_defaults"] * 4
