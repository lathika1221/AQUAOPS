#!/usr/bin/env bash
# Tear down the AQUAOPS P2 AWS environment and check that nothing billable is left.
#   scripts/p2_teardown.sh --account 123456789012 [--env dev]          # dry run: shows what would happen, changes nothing
#   scripts/p2_teardown.sh --account 123456789012 [--env dev] --yes    # does it (after you have read the dry run)
# Order matters: stop producers/consumers first, then DMS (it holds a replication slot on
# Aurora), then terraform destroy, then sweep what Terraform does not own (log groups that
# services create themselves, snapshots) and list any resource still tagged project=aquaops.
# See docs/p2/TEARDOWN.md. Requires credentials for exactly the account given.
set -euo pipefail
ACCOUNT="" ENV=dev DRY=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --account) ACCOUNT=$2; shift 2 ;;
    --env) ENV=$2; shift 2 ;;
    --yes) DRY=0; shift ;;
    --dry-run) DRY=1; shift ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
[[ -n "$ACCOUNT" ]] || { echo "--account is required" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TFDIR="$ROOT/infra/terraform/envs/$ENV"
PREFIX="aquaops-$ENV"
REGION=${AWS_REGION:-$(terraform -chdir="$TFDIR" output -raw region 2>/dev/null || echo us-east-1)}
run() { echo "+ $*"; [[ $DRY == 1 ]] || "$@"; }

ACTUAL=$(aws sts get-caller-identity --query Account --output text)
[[ "$ACTUAL" == "$ACCOUNT" ]] || { echo "credentials are for $ACTUAL, not $ACCOUNT; refusing" >&2; exit 1; }

echo "== 1. pause stream consumers (event source mappings)"
for f in raw-archiver stream-processor; do
  for u in $(aws lambda list-event-source-mappings --region "$REGION" --function-name "$PREFIX-$f" --query 'EventSourceMappings[].UUID' --output text 2>/dev/null || true); do
    run aws lambda update-event-source-mapping --region "$REGION" --uuid "$u" --no-enabled >/dev/null
  done
done

echo "== 2. stop the DMS task (releases the Aurora replication slot on delete)"
TASK=$(aws dms describe-replication-tasks --region "$REGION" --filters Name=replication-task-id,Values="$PREFIX-ops-cdc" \
       --query 'ReplicationTasks[0].ReplicationTaskArn' --output text 2>/dev/null || echo None)
if [[ "$TASK" != "None" && -n "$TASK" ]]; then
  STATUS=$(aws dms describe-replication-tasks --region "$REGION" --filters Name=replication-task-arn,Values="$TASK" --query 'ReplicationTasks[0].Status' --output text)
  if [[ "$STATUS" == "running" || "$STATUS" == "starting" ]]; then
    run aws dms stop-replication-task --region "$REGION" --replication-task-arn "$TASK" >/dev/null
    [[ $DRY == 1 ]] || aws dms wait replication-task-stopped --region "$REGION" --filters Name=replication-task-arn,Values="$TASK"
  fi
fi

echo "== 3. cancel running EMR Serverless jobs"
APP=$(terraform -chdir="$TFDIR" output -raw emr_application_id 2>/dev/null || true)
if [[ -n "$APP" ]]; then
  for j in $(aws emr-serverless list-job-runs --region "$REGION" --application-id "$APP" --states RUNNING SCHEDULED PENDING SUBMITTED --query 'jobRuns[].id' --output text); do
    run aws emr-serverless cancel-job-run --region "$REGION" --application-id "$APP" --job-run-id "$j" >/dev/null
  done
fi

echo "== 4. terraform destroy (same variables as the apply)"
# The destroy plan is shown and saved, and exactly that plan is applied: applying a saved
# plan needs no interactive confirmation, and nothing outside the displayed plan is touched.
PLAN=$(mktemp -d)/destroy.tfplan
terraform -chdir="$TFDIR" plan -destroy -input=false -no-color -out="$PLAN" | grep -E "will be destroyed|^Plan:" || true
if [[ $DRY == 1 ]]; then
  echo "dry run: nothing destroyed. Re-run with --yes to apply this destroy plan."
else
  terraform -chdir="$TFDIR" apply -input=false "$PLAN"
fi

echo "== 5. sweep log groups this environment's services created outside Terraform"
# Only groups named for this environment: dms-tasks-<prefix>-dms, /aws/rds/cluster/<prefix>-ops/...,
# anything else containing "<prefix>-" or under /aquaops/<env>/. Shared defaults such as
# /aws-glue/jobs/output, /aws-glue/jobs/error and /aws-glue/crawlers are NEVER deleted:
# other jobs in the account write there (our Glue jobs log continuously to /aquaops/<env>/glue).
for g in $(aws logs describe-log-groups --region "$REGION" --query "logGroups[?contains(logGroupName, '$PREFIX-') || starts_with(logGroupName, '/aquaops/$ENV/')].logGroupName" --output text); do
  run aws logs delete-log-group --region "$REGION" --log-group-name "$g"
done
echo "left untouched (shared): $(aws logs describe-log-groups --region "$REGION" --log-group-name-prefix /aws-glue/ --query 'logGroups[].logGroupName' --output text)"
for s in $(aws rds describe-db-cluster-snapshots --region "$REGION" --snapshot-type manual --query "DBClusterSnapshots[?starts_with(DBClusterSnapshotIdentifier, '$PREFIX')].DBClusterSnapshotIdentifier" --output text); do
  echo "manual Aurora snapshot left (bills storage): $s  -> delete with: aws rds delete-db-cluster-snapshot --db-cluster-snapshot-identifier $s"
done

echo "== 6. anything still tagged project=aquaops, environment=$ENV"
LEFT=$(aws resourcegroupstaggingapi get-resources --region "$REGION" --tag-filters Key=project,Values=aquaops Key=environment,Values="$ENV" \
       --query 'ResourceTagMappingList[].ResourceARN' --output text)
if [[ -n "$LEFT" ]]; then echo "STILL PRESENT:"; echo "$LEFT" | tr '\t' '\n'; exit 1; fi
echo "no tagged resources remain (the tagging API can lag by a few minutes; re-run to confirm)"
