# P2 staged AWS deployment

Status on 10 December 2026:

| Stage | Status |
|---|---|
| 0. Account and access checklist | DONE for the SQS-first MVP (account ending 5839, ap-southeast-2, `aquaops-terraform` profile, state bucket, alert e-mail confirmed, budget), except root user security: **NOT VERIFIED**, deferred by the owner |
| 1. Foundation (network, lake, Kinesis, DynamoDB, ECR, catalog, alarms, budget) | READY FOR OWNER CONFIGURATION · NOT DEPLOYED |
| 2. Lambda consumers on Kinesis | READY FOR OWNER CONFIGURATION · NOT DEPLOYED (needs a Lambda concurrency quota of at least 104 or the unreserved change; see [P2_SQS_MVP.md section 7](P2_SQS_MVP.md#7-account-readiness-checked-2026-12-03-read-only)) |
| 3. Glue ETL / Data Quality and the EMR Serverless backfill | BLOCKED BY OWNER INPUT · NOT DEPLOYED (the EMR image could not be built from this sandbox) |
| 4. Optional Aurora, DMS and Redshift | READY FOR OWNER CONFIGURATION · NOT DEPLOYED |
| 5. Cloud validation and teardown | Teardown **review** ran on AWS for the SQS-first MVP on 2026-12-10 (42 to destroy, checker ok, no foreign resources); **not applied**. Stage-gated cloud tests for stages 1-4 not run |
| SQS-first MVP (separate path, [P2_SQS_MVP.md](P2_SQS_MVP.md)) | **DEPLOYED AND ACCEPTED · IDLE**: 42 managed resources, Lambda Active on the approved digest, polling Disabled, queues empty; mandatory acceptance passed 2026-12-10 ([section 8](P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026)) |

The only P2 resources on AWS are the SQS-first MVP's. The "Stage 4" SQS smoke test of
2026-12-10 in the project's deployment threads is a step of that MVP, not Stage 4 below.

**Nothing in stages 1-4 of this document has been run against AWS.** When they were written
there was no AWS account, no credentials, no state bucket and no image in any registry; all
three now exist for the SQS-first MVP only. Every resource count below comes
from an offline `terraform plan` against a local Moto server, which checks wiring only: AWS
validates many arguments only at apply time. Every cost is an estimate from the public price
list, not a bill ([DEPLOYMENT_COST_MODEL.md](DEPLOYMENT_COST_MODEL.md)). Local PySpark runs
do **not** validate AWS Glue or EMR Serverless execution.

The stage files in `infra/terraform/envs/dev/stages/` end in `.example` only because the
repository forbids tracking any `*.tfvars`; they hold flags, no owner data, and are passed
directly with `-var-file` (no copy needed).

Each stage is a separate, owner-approved step. Before each one the owner approves the account
id, the region, the saved plan's resource list, the cost line for that stage and the teardown
procedure. Nothing here applies Terraform automatically: CI only runs `fmt`, `validate` and the
offline plans, and a test fails if any workflow contains `terraform apply`, `destroy`,
`import`, an ECR login or an image push.

## Stage 0: account and access checklist (owner)

| # | Item | Why |
|---|---|---|
| 0.1 | An AWS account used only for AQUAOPS (or a sandbox account in an organisation), with MFA on the root user and the root user's access keys deleted | blast radius; the teardown lists everything tagged `project=aquaops` |
| 0.2 | Human access through IAM Identity Center (SSO) or an IAM role with MFA, used as an AWS CLI **profile**; no long-lived access keys in files, environment files or the repository | credentials never enter the repository or CI |
| 0.3 | The 12-digit account id and the region (the Terraform default is now ap-southeast-2; the stage 1-4 cost lines are us-east-1 prices, the SQS MVP is priced for ap-southeast-2) written into the owner's git-ignored `infra/terraform/envs/dev/terraform.tfvars` (`allowed_account_ids`, `region`) | Terraform refuses any other account; the teardown checks both |
| 0.4 | An alert email address in `alert_emails` (same file), and the SNS subscription confirmed after Stage 1 | budget and alarm notifications; the plan refuses an empty list |
| 0.5 | An AWS Budget in the Billing console as a second guard, independent of Terraform (the Terraform one is created in Stage 1) | a budget alerts, it does not stop spending |
| 0.6 | Cost Explorer enabled (Billing console); cost-allocation tags `project` and `environment` activated | per-stage actual costs replace these estimates |
| 0.7 | A Terraform state bucket created by hand: versioning on, SSE, Block Public Access, a policy limited to the operators ([p2/TERRAFORM_STATE.md](p2/TERRAFORM_STATE.md)); `backend.tf` copied from `backend.tf.example` with the bucket name (git-ignored) | state outside the laptop, with locking |
| 0.8 | Local tools: Terraform 1.17.2, AWS CLI v2, Docker with buildx (linux/amd64), Python 3.12 | same versions as CI |
| 0.9 | Service quotas checked in the region: Lambda concurrency, EMR Serverless vCPU (16 needed), Kinesis shards | a fresh account can have lower quotas |
| 0.10 | Written approval of the stage, its plan file and its cost line, recorded in `docs/PROJECT_LEDGER.md` | the standing rule: no paid resource without explicit approval |

Check (read-only, free): `aws sts get-caller-identity --profile <profile>` shows the approved account.

## Stage 1: foundation

Resources: **77** (`reports/p2/terraform/plan_summary_stage1.json`): VPC with three private
subnets and an S3 gateway endpoint (no NAT gateway), three S3 buckets (lake, artifacts, logs)
with Block Public Access, encryption and lifecycle rules, one Kinesis stream with one
provisioned shard, two DynamoDB on-demand tables, two ECR repositories (IMMUTABLE tags, scan
on push), the Glue Data Catalog databases, tables, crawlers, Data Quality ruleset and job
definitions, the EMR Serverless application (no image, no pre-initialised capacity), IAM roles (the DMS
and Redshift roles only when those services are enabled),
the Lambda on-failure SQS queue, three CloudWatch alarms, an SNS topic and the AWS Budget.
**No Lambda function is created** while `lambda_image_uri` is empty.

Created resources versus executable workloads: after Stage 1 nothing runs. The Glue jobs and
the EMR application exist as definitions; they cannot run until the code is uploaded (Stage 3)
and, for EMR, until the custom image exists.

Bills while idle: the Kinesis shard, $0.015 per hour (≈ $10.95 per month). Stage 1 idle ≈
**$11.27 per month**; a 4-hour window ≈ **$0.06**.

```bash
export AWS_PROFILE=<approved profile> AWS_REGION=<approved region>
cd infra/terraform/envs/dev
terraform init                                   # with the owner's backend.tf
terraform plan -var-file=terraform.tfvars -var-file=stages/stage1-foundation.tfvars.example -out=stage1.tfplan
terraform show stage1.tfplan | less              # owner reviews: 77 to add, 0 to change, 0 to destroy
terraform apply stage1.tfplan                    # ONLY after written approval of this plan
cd ../../../.. && eval "$(scripts/p2_env_from_terraform.sh)"
AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> AQUAOPS_CLOUD_STAGE=1 python -m pytest -q tests/p2/cloud/test_cloud_stages.py -rs
```

Then confirm the SNS email subscription from the inbox.

## Stage 2: Lambda consumers on Kinesis

Resources: **83** (+2 Lambda functions, +2 event-source mappings, +2 alarms;
`plan_summary_stage2.json`). The mappings use batch bisection on error, bounded retries and
the SQS on-failure destination.

Image: built from `docker/lambda.Dockerfile` for linux/amd64 and tagged with the 12-character
commit SHA. `scripts/p2_build_image.sh` refuses a dirty tree, checks the AWS account before
pushing, and prints the digest URI. **Locally** the image builds
(`aquaops-lambda:d8363974749c`, 850 MB, 43 s on 2026-11-30) and the earlier Moto smoke test
passes; it has never been pushed.

Bills while idle: the same Kinesis shard plus ≈ $0.09 per month of ECR storage. Stage 2 idle ≈
**$11.56 per month**; a 4-hour window with one replay of 8,928 events ≈ **$0.20**.

```bash
REPO=$(terraform -chdir=infra/terraform/envs/dev output -raw ecr_repository_url)       # .../aquaops-dev-lambda
aws ecr get-login-password | docker login --username AWS --password-stdin "${REPO%%/*}"
scripts/p2_build_image.sh lambda --push "$REPO"          # prints  image digest URI: $REPO@sha256:...
cd infra/terraform/envs/dev
terraform plan -var-file=terraform.tfvars -var-file=stages/stage2-lambda.tfvars.example \
  -var "lambda_image_uri=$REPO@sha256:<digest>" -out=stage2.tfplan   # review: 6 to add
terraform apply stage2.tfplan
cd ../../../.. && eval "$(scripts/p2_env_from_terraform.sh)"
python -m aquaops_aws.ingest.kinesis_producer --summary-out reports/p2/cloud/stage2_producer.json
AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> AQUAOPS_CLOUD_STAGE=2 \
  AQUAOPS_EXPECTED_LAMBDA_IMAGE="$REPO@sha256:<digest>" python -m pytest -q tests/p2/cloud -rs
```

## Stage 3: Glue ETL, Data Quality and the EMR Serverless backfill

Resources: **83**, the same set as Stage 2; setting `emr_image_uri` changes the EMR
application in place (`plan_summary_stage3.json`). The job code is uploaded to the artifacts
bucket by `scripts/p2_package_artifacts.sh --upload`.

**Blocker:** the EMR image (`docker/emr.Dockerfile`) starts from
`public.ecr.aws/emr-serverless/spark/emr-7.5.0`. In this sandbox the registry's layer host was
refused by the network proxy (2026-11-30: "Forbidden ... no rule or network setting allows
this host"), so the image has **not been built**. The owner builds it on a machine that can
reach `public.ecr.aws`. Until then the EMR backfill cannot run on AWS; the Glue jobs do not
need it.

Bills while idle: as Stage 2 plus ≈ $0.15 per month of ECR storage (≈ **$11.71 per month**).
Glue and EMR Serverless bill only while a job runs (EMR auto-stops after 5 idle minutes). A
4-hour window with one Glue ETL run, one crawler run and one backfill ≈ **$0.79**.

```bash
scripts/p2_package_artifacts.sh --upload "$AQUAOPS_ARTIFACTS_URI"
EMR_REPO=$(terraform -chdir=infra/terraform/envs/dev output -raw emr_ecr_repository_url)
scripts/p2_build_image.sh emr --push "$EMR_REPO"         # on a machine that can pull public.ecr.aws
cd infra/terraform/envs/dev
terraform plan -var-file=terraform.tfvars -var-file=stages/stage3-batch.tfvars.example \
  -var "lambda_image_uri=<stage 2 digest URI>" -var "emr_image_uri=$EMR_REPO@sha256:<digest>" -out=stage3.tfplan  # 1 to change
terraform apply stage3.tfplan
cd ../../../.. && eval "$(scripts/p2_env_from_terraform.sh)"
aws glue start-job-run --job-name aquaops-dev-telemetry-etl --arguments \
  "{\"--ingest-dates\":\"$(date -u +%F)\",\"--lake-root\":\"$AQUAOPS_LAKE_ROOT\",\"--runtime\":\"glue\",\"--table-format\":\"iceberg\",\"--run-id\":\"stage3-1\"}"
aws glue start-data-quality-ruleset-evaluation-run --ruleset-names aquaops-dev-silver-telemetry \
  --role "$(terraform -chdir=infra/terraform/envs/dev output -raw glue_role_arn)" \
  --data-source '{"GlueTable":{"DatabaseName":"aquaops_dev_silver","TableName":"telemetry"}}'
python - <<'PY'   # EMR backfill with the job driver the Airflow task uses
import boto3, os
from aquaops_aws.orchestration import aws_tasks as at
r = boto3.client("emr-serverless").start_job_run(
    applicationId=os.environ["AQUAOPS_EMR_APP_ID"], executionRoleArn=os.environ["AQUAOPS_EMR_ROLE_ARN"], name="stage3-backfill",
    jobDriver=at.emr_job_driver(os.environ["AQUAOPS_LAKE_ROOT"], "2024-01-01", "2024-01-07", "2024-01-01", "2024-01-07"),
    configurationOverrides=at.emr_configuration_overrides())
print("export AQUAOPS_EMR_JOB_RUN_ID=" + r["jobRunId"])
PY
AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> AQUAOPS_CLOUD_STAGE=3 python -m pytest -q tests/p2/cloud -rs
```

## Stage 4: optional Aurora, DMS and Redshift (time-boxed)

Resources: **104** in total, +17 (`plan_summary_stage4.json`): Aurora Serverless v2
(max 2 ACU), the DMS replication instance, endpoints and CDC task (created stopped), the
Secrets Manager interface endpoint DMS needs, Redshift Serverless (namespace, workgroup,
usage limit of 4 RPU-hours per day), and one alarm.

Dependency sequence (each step waits for the previous one):

1. Apply the **account stack** first (`infra/terraform/account`, separate state): it creates or
   adopts `dms-vpc-role` and `dms-cloudwatch-logs-role`. Without them the dev plan fails by
   design. This is a separate approval, because the roles are account-wide.
2. Plan and apply Stage 4; Aurora must be `available` before DMS can connect.
3. Apply the Aurora schema through the RDS Data API (Aurora sits in private subnets with no
   bastion; `aquaops_aws.ops.migrate.migrate_data_api`), then start the DMS task (full load,
   then CDC).
4. Run the Glue CDC apply job, then the dbt build on Redshift.
5. Stop the DMS task and drop the replication slot **before** the window ends; then tear down
   (Stage 5) or set the flags back to `false` and apply, to stop the hourly charges.

Bills while idle: the DMS instance and storage (≈ $15.88 per month) and the interface
endpoint in three AZs (≈ $21.90 per month) on top of Stage 3. Stage 4 idle ≈ **$50.50 per
month**, which is **above the $50 budget**: Stage 4 is for a time-boxed window, not for leaving
in place. A 4-hour window with every flag on ≈ **$2.11**.

```bash
cd infra/terraform/account && terraform init && terraform plan -out=account.tfplan   # review; separate approval
terraform apply account.tfplan
cd ../envs/dev
terraform plan -var-file=terraform.tfvars -var-file=stages/stage4-optional.tfvars.example \
  -var "lambda_image_uri=<digest URI>" -var "emr_image_uri=<digest URI>" -out=stage4.tfplan   # review: 17 to add
terraform apply stage4.tfplan
cd ../../../.. && eval "$(scripts/p2_env_from_terraform.sh)"
python -c "import boto3, os; from aquaops_aws.ops.migrate import migrate_data_api as m; \
print(m(boto3.client('rds-data'), os.environ['AQUAOPS_AURORA_CLUSTER_ARN'], os.environ['AQUAOPS_AURORA_SECRET_ARN'], 'aquaops', seed=True))"
aws dms start-replication-task --start-replication-task-type start-replication \
  --replication-task-arn "$(terraform -chdir=infra/terraform/envs/dev output -raw dms_task_arn)"
AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> AQUAOPS_CLOUD_STAGE=4 python -m pytest -q tests/p2/cloud -rs
```

## Stage 5: cloud validation protocol and teardown

Run inside an approved window, after Stage 2 at the earliest, and keep the outputs in
`reports/p2/cloud/` labelled with the account-free run id. Each check states what it proves.

| Check | How | Pass condition |
|---|---|---|
| Duplicate delivery | run the producer twice with the same `--replay-id` | DynamoDB ledger and incident counts unchanged; duplicates counted |
| Out-of-order events | producer `--start 2024-01-04 --end 2024-01-07`, then `--start 2024-01-01 --end 2024-01-04` | late events counted against the watermark; no state regression |
| Retries | observe the mappings' retry and `IteratorAge` metrics during the replay (no fault-injection hook exists in the handlers, so a forced error is not part of this protocol) | no batch in the on-failure queue; iterator age returns to 0 |
| Poison message | `aws kinesis put-record --stream-name "$AQUAOPS_KINESIS_STREAM" --partition-key poison --cli-binary-format raw-in-base64-out --data 'not json'` | it lands in quarantine or the on-failure SQS queue (record which) and the shard keeps moving |
| On-failure queue (DLQ) | `test_stage2_on_failure_queue_is_empty_after_a_clean_run` | 0 messages after a clean run |
| Checkpoint recovery | disable then re-enable an event-source mapping mid-replay | processing resumes from the checkpoint without duplicates |
| Replay | rerun a past window | identical silver/gold row counts (Glue) and reconciliation (EMR) |
| CDC (Stage 4 only) | `test_stage4_cdc_heartbeat_latency_is_reported`, Glue CDC apply, reconciliation | all 7 tables reconcile; measured DMS lag recorded |
| Cost | `AQUAOPS_CLOUD_COST=1` (one paid Cost Explorer request, $0.01) and Cost Explorer two days later | actual cost per stage recorded beside the estimate |

Teardown (never run in this task) is two separate commands, so a destroy is never planned and
applied in one step:

```bash
scripts/p2_teardown.sh --account <id> --region <region> --env dev             # REVIEW: saves the destroy plan, checks it
less .p2/teardown/dev-<UTC>/review.txt                                         # a person reads it
scripts/p2_teardown.sh --account <id> --region <region> --env dev \
  --apply-reviewed .p2/teardown/dev-<UTC> --yes [--sweep-logs]                 # APPLY exactly that plan
```

The review refuses a plan that is not a pure destroy, one made for another account or region,
one that touches the account stack or the shared DMS roles, or anything tagged `shared=true` or
for another project or environment. The apply step re-checks the account, region, plan age
(24 h by default) and plan checksum, pauses the consumers, stops DMS, cancels EMR jobs,
applies exactly the saved plan, checks the state is empty and exits non-zero if anything
tagged for the environment remains. Details: [p2/TEARDOWN.md](p2/TEARDOWN.md). The account
stack is torn down only by hand, after its own review, if the account is being closed.

## How these plans were produced

```bash
MOTO_IAM_LOAD_MANAGED_POLICIES=true moto_server -H 127.0.0.1 -p 5055 &
P2_TF_SUMMARY_NAME=plan_summary_stage1.json scripts/p2_tf_plan_offline.sh -var-file=stages/stage1-foundation.tfvars.example
P2_TF_SUMMARY_NAME=plan_summary_stage2.json scripts/p2_tf_plan_offline.sh -var-file=stages/stage2-lambda.tfvars.example -var lambda_image_uri=<placeholder>
# stage 3 and 4: see .github/workflows/p2-ci.yml, which regenerates all four and fails if they differ
```

Results on 2026-12-03 (Terraform 1.17.2, AWS provider 6.74.0, Moto 5.2.6): 77, 83, 83 and 104
resources to create, every action `create` (2026-11-30: 81, 87, 87, 104; the four fewer
resources in stages 1-3 are the DMS S3-target and Redshift roles and policies, which are now
created only with `enable_dms` / `enable_redshift`). Stages 1-4 set `enable_sqs = false`: they are
the Kinesis path, unchanged. The SQS-first MVP is a separate stage file,
`stages/mvp-sqs-only.tfvars.example`, documented in [P2_SQS_MVP.md](P2_SQS_MVP.md). Stage tfvars files hold only flags; the account
id, region, alert emails and image URIs stay in the owner's git-ignored files or on the
command line, and a test enforces that.
