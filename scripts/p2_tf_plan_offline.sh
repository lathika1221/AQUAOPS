#!/usr/bin/env bash
# Offline `terraform plan` of infra/terraform/envs/dev against a Moto server, to check the
# wiring of every module (resource graph, counts, references) without an AWS account.
# A plan against Moto is NOT evidence that AWS would accept the resources: the AWS API
# validates many arguments only at apply time. Nothing is applied.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
MOTO=${MOTO_URL:-http://127.0.0.1:5055}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/infra/terraform"
cp -r "$ROOT/infra/terraform/modules" "$WORK/infra/terraform/"
mkdir -p "$WORK/infra/terraform/envs"
cp -r "$ROOT/infra/terraform/envs/dev" "$WORK/infra/terraform/envs/dev"
rm -rf "$WORK/infra/terraform/envs/dev/.terraform" "$WORK/infra/terraform/envs/dev/terraform.tfstate"*
cp -r "$ROOT/infra/glue" "$WORK/infra/glue"
cd "$WORK/infra/terraform/envs/dev"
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
export AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing AWS_EC2_METADATA_DISABLED=true
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
VARS=(-var 'allowed_account_ids=["123456789012"]' -var 'alert_emails=["alerts@example.com"]' "$@")
terraform init -backend=false -input=false -no-color >/dev/null
terraform plan -input=false -no-color -lock=false -refresh=false "${VARS[@]}" -out=plan.bin > plan.txt
terraform show -json plan.bin > plan.json
python3 - "$ROOT/reports/p2/terraform" "$*" <<'PY'
import collections, json, sys, pathlib
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
flags = sys.argv[2]
p = json.load(open("plan.json"))
rc = [r for r in p["resource_changes"] if r["mode"] == "managed"]
by_type = collections.Counter(r["type"] for r in rc)
by_mod = collections.Counter((r.get("module_address") or "root").split(".")[1] if r.get("module_address") else "root" for r in rc)
name = "plan_summary_all_flags.json" if "enable_dms" in flags else "plan_summary_default.json"
summary = {"note": "terraform plan against a Moto server (no AWS account); validates wiring only, not AWS acceptance",
           "terraform_version": p["terraform_version"], "flags": flags or "(defaults)",
           "resources_to_create": len(rc), "actions": dict(collections.Counter(a for r in rc for a in r["change"]["actions"])),
           "by_module": dict(sorted(by_mod.items())), "by_type": dict(sorted(by_type.items()))}
(out / name).write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps({k: summary[k] for k in ("flags", "resources_to_create", "actions", "by_module")}, indent=2))
PY
