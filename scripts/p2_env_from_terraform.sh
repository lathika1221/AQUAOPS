#!/usr/bin/env bash
# Print `export AQUAOPS_*=...` lines from the dev environment's Terraform outputs:
#   eval "$(scripts/p2_env_from_terraform.sh)"
# Only resource names and ARNs are exported; no secrets (those stay in Secrets Manager).
# Disabled services (null outputs, e.g. Kinesis/Glue/EMR in the SQS-only MVP) are skipped.
set -euo pipefail
DIR=${1:-$(cd "$(dirname "$0")/.." && pwd)/infra/terraform/envs/dev}
terraform -chdir="$DIR" output -json | python3 -c '
import json, sys
o = {k: v["value"] for k, v in json.load(sys.stdin).items()}
glue = o.get("glue_databases") or {}
env = {
  "AQUAOPS_ENV": o["env"], "AWS_REGION": o["region"], "AQUAOPS_TARGET": "aws",
  "AQUAOPS_LAKE_BUCKET": o["lake_bucket"], "AQUAOPS_LAKE_ROOT": "s3://" + o["lake_bucket"],
  "AQUAOPS_ARTIFACTS_URI": "s3://" + o["artifacts_bucket"], "AQUAOPS_LOGS_URI": "s3://" + o["logs_bucket"],
  "AQUAOPS_KINESIS_STREAM": o.get("kinesis_stream"), "AQUAOPS_STATE_TABLE": o["state_table"],
  "AQUAOPS_LEDGER_TABLE": o["ledger_table"],
  "AQUAOPS_GLUE_DB_PREFIX": glue["silver"].rsplit("_", 1)[0] if "silver" in glue else None,
  "AQUAOPS_EMR_APP_ID": o.get("emr_application_id"), "AQUAOPS_EMR_ROLE_ARN": o.get("emr_runtime_role_arn"),
  "AQUAOPS_SQS_QUEUE_URL": o.get("sqs_queue_url"), "AQUAOPS_SQS_QUEUE_NAME": o.get("sqs_queue_name"),
  "AQUAOPS_AURORA_CLUSTER_ARN": o.get("aurora_cluster_arn"), "AQUAOPS_AURORA_SECRET_ARN": o.get("aurora_secret_arn"),
  "AQUAOPS_REDSHIFT_WORKGROUP": o.get("redshift_workgroup"),
}
for k, v in env.items():
    if v:
        print(f"export {k}={v}")
'
