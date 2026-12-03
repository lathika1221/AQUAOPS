#!/usr/bin/env bash
# Offline `terraform plan` against a Moto server, to check the wiring of every module
# (resource graph, counts, references) without an AWS account.
#   scripts/p2_tf_plan_offline.sh [-var ...]            # envs/dev
#   P2_TF_STACK=account scripts/p2_tf_plan_offline.sh   # infra/terraform/account
# DMS_ACCOUNT_ROLES=present (default) creates dms-vpc-role and dms-cloudwatch-logs-role in
# Moto first (what infra/terraform/account provides on AWS); =absent deletes them from Moto,
# so a dev plan with enable_dms=true must fail; =unrestricted-trust recreates them with a
# trust policy lacking aws:SourceAccount, which the dev plan must also reject. Only the local Moto server is touched; start
# it with MOTO_IAM_LOAD_MANAGED_POLICIES=true so the AWS managed policies exist there.
# A plan against Moto is NOT evidence that AWS would accept the resources: the AWS API
# validates many arguments only at apply time. Nothing is applied.
# P2_TF_SUMMARY_NAME=plan_summary_stage1.json writes the summary under that name instead
# (used for the staged plans in docs/P2_AWS_DEPLOYMENT_STAGES.md and docs/P2_SQS_MVP.md).
# P2_TF_PLAN_JSON_OUT=/tmp/x.json also keeps the full `terraform show -json` output there.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
MOTO=${MOTO_URL:-http://127.0.0.1:5055}
STACK=${P2_TF_STACK:-dev}
ROLES=${DMS_ACCOUNT_ROLES:-present}
PY=${PYTHON:-python3}
case "$MOTO" in http://127.0.0.1:*|http://localhost:*) ;; *) echo "MOTO_URL must be a local Moto server" >&2; exit 2 ;; esac
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
export AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing AWS_EC2_METADATA_DISABLED=true AWS_DEFAULT_REGION=us-east-1
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost

"$PY" - "$MOTO" "$ROLES" <<'SEED'
import json, sys, boto3
moto, want = sys.argv[1], sys.argv[2]
iam = boto3.client("iam", endpoint_url=moto, region_name="us-east-1")
trust = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
        "Principal": {"Service": "dms.amazonaws.com"}, "Condition": {"StringEquals": {"aws:SourceAccount": "123456789012"}}}]})
policies = {"dms-vpc-role": "arn:aws:iam::aws:policy/service-role/AmazonDMSVPCManagementRole",
            "dms-cloudwatch-logs-role": "arn:aws:iam::aws:policy/service-role/AmazonDMSCloudWatchLogsRole"}
if want == "unrestricted-trust":
    trust = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
            "Principal": {"Service": "dms.amazonaws.com"}}]})
existing = {r["RoleName"] for r in iam.list_roles()["Roles"]}
for name, arn in policies.items():
    if name in existing:  # always start from a clean role, so a previous mode leaves nothing behind
        for a in iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"]:
            iam.detach_role_policy(RoleName=name, PolicyArn=a["PolicyArn"])
        iam.delete_role(RoleName=name)
        existing.discard(name)
    if want in ("present", "unrestricted-trust") and name not in existing:
        iam.create_role(RoleName=name, AssumeRolePolicyDocument=trust)
    if want in ("present", "unrestricted-trust"):
        try:
            iam.attach_role_policy(RoleName=name, PolicyArn=arn)
        except iam.exceptions.NoSuchEntityException:
            sys.exit("Moto has no AWS managed policies: start it with MOTO_IAM_LOAD_MANAGED_POLICIES=true")
print(f"moto: DMS account roles {want}")
SEED

mkdir -p "$WORK/infra/terraform"
cp -r "$ROOT/infra/terraform/modules" "$WORK/infra/terraform/"
find "$WORK/infra/terraform/modules" -name .terraform -type d -prune -exec rm -rf {} +
if [[ "$STACK" == account ]]; then
  cp -r "$ROOT/infra/terraform/account" "$WORK/infra/terraform/account"
  rm -rf "$WORK/infra/terraform/account/.terraform" "$WORK/infra/terraform/account/terraform.tfstate"*
  cd "$WORK/infra/terraform/account"
  VARS=(-var 'allowed_account_ids=["123456789012"]' "$@")
else
  mkdir -p "$WORK/infra/terraform/envs"
  cp -r "$ROOT/infra/terraform/envs/dev" "$WORK/infra/terraform/envs/dev"
  rm -rf "$WORK/infra/terraform/envs/dev/.terraform" "$WORK/infra/terraform/envs/dev/terraform.tfstate"*
  cp -r "$ROOT/infra/glue" "$WORK/infra/glue"
  cd "$WORK/infra/terraform/envs/dev"
  VARS=(-var 'allowed_account_ids=["123456789012"]' -var 'alert_emails=["alerts@example.com"]' "$@")
fi
cat > moto_override.tf <<HCL
provider "aws" {
  access_key                  = "testing"
  secret_key                  = "testing"
  skip_credentials_validation = true
  skip_requesting_account_id  = false
  skip_metadata_api_check     = true
  endpoints {
    sts            = "$MOTO"
    ec2            = "$MOTO"
    iam            = "$MOTO"
    s3             = "$MOTO"
    dynamodb       = "$MOTO"
    kinesis        = "$MOTO"
  }
  s3_use_path_style = true
}
HCL
terraform init -backend=false -input=false -no-color >/dev/null
terraform plan -input=false -no-color -lock=false -refresh=false "${VARS[@]}" -out=plan.bin > plan.txt
terraform show -json plan.bin > plan.json
if [[ -n "${P2_TF_PLAN_JSON_OUT:-}" ]]; then cp plan.json "$P2_TF_PLAN_JSON_OUT"; fi   # for inspection; never committed
"$PY" - "$ROOT/reports/p2/terraform" "$*" "$STACK" "${P2_TF_SUMMARY_NAME:-}" <<'PY'
import collections, json, re, sys, pathlib
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
flags, stack, override = sys.argv[2], sys.argv[3], sys.argv[4]
p = json.load(open("plan.json"))
rc = [r for r in p["resource_changes"] if r["mode"] == "managed" and r["change"]["actions"] != ["no-op"]]
imports = [r["address"] for r in p["resource_changes"] if r["mode"] == "managed" and r["change"].get("importing")]
by_type = collections.Counter(r["type"] for r in rc)
by_mod = collections.Counter((r.get("module_address") or "root").split(".")[1].split("[")[0] if r.get("module_address") else "root" for r in rc)
if stack == "account":
    name = "plan_summary_account_adopt.json" if "adopt_existing_roles" in flags else "plan_summary_account.json"
else:
    name = "plan_summary_all_flags.json" if "enable_dms" in flags else "plan_summary_default.json"
if override:
    if not re.fullmatch(r"plan_summary_[a-z0-9_]+\.json", override):
        sys.exit(f"P2_TF_SUMMARY_NAME must look like plan_summary_<name>.json, got {override!r}")
    name = override
summary = {"note": "terraform plan against a Moto server (no AWS account); validates wiring only, not AWS acceptance",
           "terraform_version": p["terraform_version"], "stack": stack, "flags": flags or "(defaults)",
           "resources_to_create": sum(r["change"]["actions"] == ["create"] for r in rc), "resources_to_change": len(rc), "actions": dict(collections.Counter(a for r in rc for a in r["change"]["actions"])),
           "by_module": dict(sorted(by_mod.items())), "by_type": dict(sorted(by_type.items())), "imports": imports,
           "updated_attributes": {r["address"]: sorted(k for k in set(r["change"]["before"] or {}) | set(r["change"]["after"] or {})
                                                       if (r["change"]["before"] or {}).get(k) != (r["change"]["after"] or {}).get(k))
                                  for r in rc if r["change"]["actions"] == ["update"]}}
(out / name).write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps({k: summary[k] for k in ("stack", "flags", "resources_to_create", "resources_to_change", "actions", "by_module", "imports", "updated_attributes")}, indent=2))
PY
