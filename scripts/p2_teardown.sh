#!/usr/bin/env bash
# Tear down the AQUAOPS P2 AWS environment in two reviewed steps, and prove nothing billable is left.
#
#   1. REVIEW (default; changes nothing in AWS):
#      scripts/p2_teardown.sh --account 123456789012 --region us-east-1 [--env dev] [--review-dir DIR]
#        - checks the credentials belong to exactly the approved 12-digit account
#        - saves `terraform plan -destroy` to DIR/destroy.tfplan and its JSON, and records its sha256
#        - runs scripts/p2_destroy_plan_check.py: refuses non-delete actions, the shared account-level
#          DMS roles or the account stack, foreign project/environment tags, a wrong account or region
#        - lists resources tagged for this environment that Terraform does NOT own (never deleted)
#        - prints what steps 1-6 below would do
#   2. APPLY the reviewed plan (only after a person has read DIR/review.txt):
#      scripts/p2_teardown.sh --account 123456789012 --region us-east-1 [--env dev] --apply-reviewed DIR --yes
#        - re-checks account, region, plan sha256, plan age (< AQUAOPS_TEARDOWN_MAX_PLAN_AGE_H, default 24 h)
#          and the safety review; any mismatch refuses
#        - pauses consumers, stops DMS, cancels EMR jobs, applies EXACTLY the saved plan (no re-plan)
#        - verifies the Terraform state is empty and lists anything still tagged for this environment
#        - deletes environment-named log groups only with --sweep-logs (each one printed); shared groups never
#
# The account-level stack (separate state; shared DMS roles with prevent_destroy) is never planned,
# applied or deleted by this script. See docs/p2/TEARDOWN.md. Never run by CI.
set -euo pipefail
ACCOUNT="" REGION_ARG="" ENV=dev REVIEW_DIR="" APPLY_DIR="" YES=0 SWEEP=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --account) ACCOUNT=${2:-}; shift 2 ;;
    --region) REGION_ARG=${2:-}; shift 2 ;;
    --env) ENV=${2:-}; shift 2 ;;
    --review-dir) REVIEW_DIR=${2:-}; shift 2 ;;
    --apply-reviewed) APPLY_DIR=${2:-}; shift 2 ;;
    --yes) YES=1; shift ;;
    --dry-run) shift ;;                       # the default; kept for compatibility
    --sweep-logs) SWEEP=1; shift ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
die() { echo "REFUSED: $*" >&2; exit 1; }
[[ "$ACCOUNT" =~ ^[0-9]{12}$ ]] || die "--account must be the approved 12-digit AWS account id"
[[ "$REGION_ARG" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]$ ]] || die "--region is required (for example us-east-1)"
[[ "$ENV" =~ ^[a-z0-9]+$ ]] || die "--env must be lowercase letters/digits"
if [[ $YES == 1 && -z "$APPLY_DIR" ]]; then
  die "--yes needs --apply-reviewed <dir> from a previous review run; a destroy is never planned and applied in one step"
fi
if [[ -n "$APPLY_DIR" && $YES != 1 ]]; then die "--apply-reviewed also needs --yes"; fi
MODE=review; [[ -n "$APPLY_DIR" ]] && MODE=apply
DRY=1; [[ $MODE == apply ]] && DRY=0

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TFDIR="$ROOT/infra/terraform/envs/$ENV"
[[ -d "$TFDIR" ]] || die "no Terraform environment at $TFDIR"
PREFIX="aquaops-$ENV"
REGION="$REGION_ARG"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
PY=${PYTHON:-python3}
run() { echo "+ $*"; [[ $DRY == 1 ]] || "$@"; }

ACTUAL=$(aws sts get-caller-identity --query Account --output text)
[[ "$ACTUAL" == "$ACCOUNT" ]] || die "credentials are for account $ACTUAL, not the approved $ACCOUNT"
echo "== account $ACCOUNT, region $REGION, environment $ENV, mode $MODE"

tagged_arns() {
  aws resourcegroupstaggingapi get-resources --region "$REGION" \
    --tag-filters Key=project,Values=aquaops Key=environment,Values="$ENV" \
    --query 'ResourceTagMappingList[].ResourceARN' --output text | tr '\t' '\n' | sed '/^$/d'
}

if [[ $MODE == review ]]; then
  REVIEW_DIR=${REVIEW_DIR:-$ROOT/.p2/teardown/$ENV-$(date -u +%Y%m%dT%H%M%SZ)}
  mkdir -p "$REVIEW_DIR"
  echo "== saving the destroy plan to $REVIEW_DIR"
  terraform -chdir="$TFDIR" plan -destroy -input=false -no-color -out="$REVIEW_DIR/destroy.tfplan" >"$REVIEW_DIR/plan.txt"
  terraform -chdir="$TFDIR" show -json "$REVIEW_DIR/destroy.tfplan" >"$REVIEW_DIR/destroy.plan.json"
  tagged_arns >"$REVIEW_DIR/tagged_before.txt" || true
  set +e
  "$PY" "$ROOT/scripts/p2_destroy_plan_check.py" "$REVIEW_DIR/destroy.plan.json" --account "$ACCOUNT" --region "$REGION" \
    --env "$ENV" --tagged-arns "$REVIEW_DIR/tagged_before.txt" --out "$REVIEW_DIR/review.json" >"$REVIEW_DIR/review.txt" 2>&1
  rc=$?
  set -e
  cat "$REVIEW_DIR/review.txt"
  {
    echo "account=$ACCOUNT"; echo "region=$REGION"; echo "env=$ENV"
    echo "created_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"; echo "created_epoch=$(date -u +%s)"
    echo "plan_sha256=$(sha256sum "$REVIEW_DIR/destroy.tfplan" | cut -d' ' -f1)"
  } >"$REVIEW_DIR/review.env"
  grep -E "will be destroyed|^Plan:" "$REVIEW_DIR/plan.txt" || true
  [[ $rc == 0 ]] || die "the destroy plan failed the safety review (see $REVIEW_DIR/review.txt); nothing was applied"
  echo "== the apply step would then do (shown, not executed):"
fi

if [[ $MODE == apply ]]; then
  [[ -f "$APPLY_DIR/review.env" && -f "$APPLY_DIR/destroy.tfplan" ]] || die "$APPLY_DIR is not a review directory"
  # read the review record as data (never sourced, so a tampered file cannot run code)
  rv() { sed -n "s/^$1=//p" "$APPLY_DIR/review.env" | head -n 1; }
  account=$(rv account); region=$(rv region); env=$(rv env); created_epoch=$(rv created_epoch); plan_sha256=$(rv plan_sha256)
  [[ "$created_epoch" =~ ^[0-9]+$ && "$plan_sha256" =~ ^[0-9a-f]{64}$ ]] || die "$APPLY_DIR/review.env is malformed"
  [[ "$account" == "$ACCOUNT" && "$region" == "$REGION" && "$env" == "$ENV" ]] \
    || die "review was made for $account/$region/$env, not $ACCOUNT/$REGION/$ENV"
  now=$(date -u +%s); max_h=${AQUAOPS_TEARDOWN_MAX_PLAN_AGE_H:-24}
  (( now - created_epoch <= max_h * 3600 )) || die "the reviewed plan is older than ${max_h} h; run a new review"
  got=$(sha256sum "$APPLY_DIR/destroy.tfplan" | cut -d' ' -f1)
  [[ "$got" == "$plan_sha256" ]] || die "destroy.tfplan changed after the review (sha256 $got != $plan_sha256)"
  terraform -chdir="$TFDIR" show -json "$APPLY_DIR/destroy.tfplan" >"$APPLY_DIR/destroy.plan.recheck.json"
  "$PY" "$ROOT/scripts/p2_destroy_plan_check.py" "$APPLY_DIR/destroy.plan.recheck.json" --account "$ACCOUNT" \
    --region "$REGION" --env "$ENV" >/dev/null || die "the saved plan no longer passes the safety review"
fi

echo "== 1. pause stream consumers (Kinesis and SQS event source mappings)"
for f in raw-archiver stream-processor sqs-stream-processor; do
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

echo "== 4. apply exactly the reviewed destroy plan (no re-plan, no interactive prompt)"
if [[ $MODE == review ]]; then
  echo "+ terraform apply $REVIEW_DIR/destroy.tfplan   (not executed: review mode)"
  echo
  echo "Review $REVIEW_DIR/review.txt and $REVIEW_DIR/plan.txt. Then, within ${AQUAOPS_TEARDOWN_MAX_PLAN_AGE_H:-24} h:"
  echo "  scripts/p2_teardown.sh --account $ACCOUNT --region $REGION --env $ENV --apply-reviewed $REVIEW_DIR --yes"
  exit 0
fi
terraform -chdir="$TFDIR" apply -input=false "$APPLY_DIR/destroy.tfplan"

echo "== 5. verify the Terraform state is empty"
LEFT_STATE=$(terraform -chdir="$TFDIR" state list 2>/dev/null | grep -v '^data\.' || true)
if [[ -n "$LEFT_STATE" ]]; then echo "STILL IN STATE:"; echo "$LEFT_STATE"; fi

echo "== 6. log groups this environment's services created outside Terraform"
# Only groups named for this environment (containing "<prefix>-" or under /aquaops/<env>/). Shared
# defaults such as /aws-glue/jobs/output, /aws-glue/jobs/error and /aws-glue/crawlers are never touched.
for g in $(aws logs describe-log-groups --region "$REGION" --query "logGroups[?contains(logGroupName, '$PREFIX-') || starts_with(logGroupName, '/aquaops/$ENV/')].logGroupName" --output text); do
  if [[ $SWEEP == 1 ]]; then
    echo "+ aws logs delete-log-group --log-group-name $g"; aws logs delete-log-group --region "$REGION" --log-group-name "$g"
  else
    echo "environment log group left (delete with --sweep-logs, or by hand): $g"
  fi
done
for s in $(aws rds describe-db-cluster-snapshots --region "$REGION" --snapshot-type manual --query "DBClusterSnapshots[?starts_with(DBClusterSnapshotIdentifier, '$PREFIX')].DBClusterSnapshotIdentifier" --output text); do
  echo "manual Aurora snapshot left (bills storage; not deleted by this script): $s"
done

echo "== 7. anything still tagged project=aquaops, environment=$ENV"
LEFT=$(tagged_arns || true)
if [[ -n "$LEFT" ]]; then
  echo "STILL PRESENT (not deleted by this script; resources outside Terraform were listed in the review):"
  echo "$LEFT"
fi
if [[ -n "$LEFT" || -n "$LEFT_STATE" ]]; then exit 1; fi
echo "no tagged resources remain (the tagging API can lag by a few minutes; re-run the review to confirm)"
