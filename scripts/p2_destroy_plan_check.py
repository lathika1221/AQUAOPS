"""Safety review of a saved Terraform DESTROY plan before scripts/p2_teardown.sh may apply it.

    terraform -chdir=infra/terraform/envs/dev show -json destroy.tfplan > destroy.plan.json
    python scripts/p2_destroy_plan_check.py destroy.plan.json --account 123456789012 --region us-east-1 --env dev

Refuses (exit 1) when the plan:
  * is not a pure destroy plan (any create, update or replace action);
  * would delete an account-wide shared resource: the DMS service roles that live in the separate
    account stack (infra/terraform/account), their policy attachments, or anything tagged
    shared=true or with another project/environment tag;
  * was made for a different AWS account or region than the approved ones (the plan's
    allowed_account_ids and region variables);
  * deletes nothing at all (wrong directory or state).
Prints a review summary (counts by type, untagged deletions) and writes it as JSON with --out.
Needs only the standard library, so it runs before any AWS SDK is installed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

# Account-wide DMS roles: owned by infra/terraform/account (prevent_destroy), never by an environment.
PROTECTED_ROLE_NAMES = frozenset({"dms-vpc-role", "dms-cloudwatch-logs-role", "dms-access-for-endpoint"})
PROTECTED_ADDRESS = re.compile(r"(^|\.)module\.account(\.|$)|aws_iam_service_linked_role")
TAGGED_TYPES_WITHOUT_TAGS = {
    # resource types that cannot carry tags; listed so their absence of tags is not reported as a finding
    "aws_iam_role_policy_attachment", "aws_iam_role_policy", "aws_s3_bucket_policy", "aws_s3_bucket_public_access_block",
    "aws_s3_bucket_versioning", "aws_s3_bucket_lifecycle_configuration", "aws_s3_bucket_server_side_encryption_configuration",
    "aws_s3_bucket_ownership_controls", "aws_lambda_event_source_mapping", "aws_sns_topic_subscription",
    "aws_cloudwatch_log_resource_policy", "aws_ecr_lifecycle_policy", "aws_ecr_repository_policy", "aws_route_table_association",
    "aws_vpc_endpoint_route_table_association", "aws_lambda_function_event_invoke_config", "aws_glue_catalog_table",
    "aws_lakeformation_permissions", "aws_redshiftserverless_usage_limit", "aws_iam_policy_document", "random_password",
    "random_id", "terraform_data", "null_resource", "time_sleep", "aws_secretsmanager_secret_version",
    "aws_appautoscaling_policy", "aws_appautoscaling_target", "aws_security_group_rule",
    "aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule", "aws_budgets_budget",
}


def _var(plan: dict, name: str):
    v = plan.get("variables", {}).get(name)
    return None if v is None else v.get("value")


def state_arns(plan: dict) -> set[str]:
    """ARNs of every resource in the plan's prior state (what Terraform owns before the destroy)."""
    out: set[str] = set()

    def walk(mod: dict) -> None:
        for r in mod.get("resources", []):
            arn = (r.get("values") or {}).get("arn")
            if isinstance(arn, str):
                out.add(arn)
        for c in mod.get("child_modules", []):
            walk(c)
    walk(plan.get("prior_state", {}).get("values", {}).get("root_module", {}))
    return out


def review(plan: dict, account: str, region: str, env: str, tagged_arns: list[str] | None = None) -> dict:
    problems: list[str] = []
    notes: list[str] = []
    if not re.fullmatch(r"\d{12}", account or ""):
        problems.append(f"approved account id must be 12 digits, got {account!r}")

    allowed = _var(plan, "allowed_account_ids")
    if not allowed or account not in [str(a) for a in allowed]:
        problems.append(f"plan variable allowed_account_ids={allowed!r} does not contain the approved account {account}")
    plan_region = _var(plan, "region") or _var(plan, "aws_region")
    if plan_region != region:
        problems.append(f"plan region {plan_region!r} differs from the approved region {region!r}")
    plan_env = _var(plan, "environment") or _var(plan, "env")
    if plan_env is not None and plan_env != env:
        problems.append(f"plan environment {plan_env!r} differs from --env {env!r}")

    deletes, untagged = [], []
    by_type: Counter[str] = Counter()
    for rc in plan.get("resource_changes", []):
        if rc.get("mode") == "data":
            continue
        actions = rc.get("change", {}).get("actions", [])
        addr = rc.get("address", "?")
        if actions in (["no-op"], ["read"]):
            continue
        if actions != ["delete"]:
            problems.append(f"{addr}: action {actions} is not a pure delete (a destroy plan must only delete)")
            continue
        before = rc.get("change", {}).get("before") or {}
        rtype = rc.get("type", "")
        name = str(before.get("name") or before.get("role") or "")
        if PROTECTED_ADDRESS.search(addr):
            problems.append(f"{addr}: belongs to the account-level stack and must never be destroyed by an environment teardown")
        if rtype in ("aws_iam_role", "aws_iam_role_policy_attachment", "aws_iam_role_policy") and name in PROTECTED_ROLE_NAMES:
            problems.append(f"{addr}: would delete the shared account-wide DMS role {name!r}")
        tags = before.get("tags_all") or before.get("tags") or {}
        if str(tags.get("shared", "")).lower() == "true":
            problems.append(f"{addr}: tagged shared=true")
        if tags.get("project") not in (None, "aquaops"):
            problems.append(f"{addr}: tagged project={tags.get('project')!r}, not aquaops")
        if tags.get("environment") not in (None, env):
            problems.append(f"{addr}: tagged environment={tags.get('environment')!r}, not {env!r}")
        if not tags and rtype not in TAGGED_TYPES_WITHOUT_TAGS:
            untagged.append(addr)
        deletes.append(addr)
        by_type[rtype] += 1

    if not deletes:
        problems.append("the plan deletes nothing: wrong directory, empty state, or not a destroy plan")
    if untagged:
        notes.append(f"{len(untagged)} deletions carry no project/environment tag (review them by address)")
    outside: list[str] = []
    if tagged_arns is not None:
        owned = state_arns(plan)
        outside = sorted(a for a in tagged_arns if a and a not in owned)
        if outside:
            notes.append(f"{len(outside)} resources tagged project=aquaops,environment={env} are NOT owned by this "
                         "Terraform state; teardown will not delete them (listed for manual review)")
    return {"outside_terraform": outside, "ok": not problems, "account": account, "region": region, "environment": env,
            "terraform_version": plan.get("terraform_version"), "deletes": len(deletes),
            "deletes_by_type": dict(sorted(by_type.items())), "untagged_deletes": untagged,
            "problems": problems, "notes": notes}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan_json", type=Path)
    ap.add_argument("--account", required=True)
    ap.add_argument("--region", required=True)
    ap.add_argument("--env", default="dev")
    ap.add_argument("--tagged-arns", type=Path, help="file with one ARN per line (resource groups tagging API)")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    tagged = None
    if a.tagged_arns:
        tagged = [x.strip() for x in a.tagged_arns.read_text().split() if x.strip()]
    rep = review(json.loads(a.plan_json.read_text()), a.account, a.region, a.env, tagged)
    if a.out:
        a.out.write_text(json.dumps(rep, indent=2) + "\n")
    print(f"destroy plan review: {rep['deletes']} resources to delete in account {a.account}, region {a.region}, env {a.env}")
    for t, n in rep["deletes_by_type"].items():
        print(f"  {n:3d}  {t}")
    for n in rep["notes"]:
        print(f"note: {n}")
    for arn in rep["outside_terraform"]:
        print(f"  outside Terraform (not deleted): {arn}")
    for p in rep["problems"]:
        print(f"REFUSED: {p}", file=sys.stderr)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
