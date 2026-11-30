# Teardown plan

Goal: after an approved test window, nothing that bills by the hour remains, and every
leftover is listed. Script: `scripts/p2_teardown.sh`, in two separate runs, so a destroy is
never planned and applied in one step:

1. **Review** (default; changes nothing in AWS):
   `scripts/p2_teardown.sh --account <12-digit id> --region <region> [--env dev] [--review-dir DIR]`.
   It checks the credentials belong to the approved account, saves `terraform plan -destroy`
   to `DIR/destroy.tfplan` with its JSON and SHA-256, lists every resource tagged
   `project=aquaops, environment=<env>`, and runs `scripts/p2_destroy_plan_check.py`, which
   **refuses** (exit 1) a plan that is not a pure destroy, that was made for another account or
   region, that would delete the account stack (`module.account`) or one of the shared DMS
   roles (`dms-vpc-role`, `dms-cloudwatch-logs-role`, `dms-access-for-endpoint`) or their
   attachments, a service-linked role, or anything tagged `shared=true` or for another project
   or environment, and a plan that deletes nothing. It also lists tagged resources that
   Terraform does not own (they are never deleted; review them by hand). The result is in
   `DIR/review.txt` and `DIR/review.json`; `DIR/review.env` records the account, region,
   environment, plan checksum and creation time. Default `DIR`: `.p2/teardown/<env>-<UTC time>` (git-ignored).
2. **Apply** (only after a person has read `review.txt`):
   `scripts/p2_teardown.sh --account <id> --region <region> [--env dev] --apply-reviewed DIR --yes [--sweep-logs]`.
   It reads `review.env` as data (never executes it), re-checks the account, region and
   environment, the plan's age (`AQUAOPS_TEARDOWN_MAX_PLAN_AGE_H`, default 24 hours) and its
   SHA-256, re-runs the safety review, and only then runs the steps below. `--yes` without
   `--apply-reviewed` is refused.

Tests: `tests/p2/test_p2_teardown_safety.py` (27 cases: the checker, the script with stubbed
`aws` and `terraform` binaries, and a check that no workflow can apply, destroy, import or
push).

| Step | Why this order |
|---|---|
| 1. Disable the Lambda event-source mappings | stops consumers writing while things are deleted |
| 2. Stop the DMS task and wait; if the Aurora cluster is kept, drop the `aquaops_dms` replication slot (`SELECT pg_drop_replication_slot(...)`) | the task holds a logical replication slot; a slot left behind keeps WAL growing and the cluster from pausing |
| 3. Cancel running EMR Serverless jobs | the application cannot be deleted with running jobs |
| 4. `terraform apply` of the reviewed, checksum-verified saved destroy plan (no re-plan), then `terraform state list` must be empty | removes every resource Terraform created; `disposable = true` empties buckets, force-deletes ECR images and skips the final Aurora snapshot |
| 5. List manual Aurora snapshots; with `--sweep-logs` only, delete log groups named for this environment (containing `aquaops-<env>-`, or under `/aquaops/<env>/`: DMS task logs, RDS log exports), otherwise list them | Terraform does not own these. Shared defaults (`/aws-glue/jobs/output`, `/aws-glue/jobs/error`, `/aws-glue/crawlers`) are never deleted, because other jobs in the account write there; our Glue jobs log continuously to their own `/aquaops/<env>/glue`, and Glue's short driver output/error streams in the shared groups are left to those groups' retention |
| 6. List anything still tagged `project=aquaops, environment=<env>` and exit non-zero if any | proves nothing is left, within the tagging API's few-minute lag |

Things to check by hand after step 6, because they are untagged or account-wide:
Glue tables created by the Iceberg jobs outside Terraform (deleted with their
databases), and Cost Explorer two days later for any line item still accruing.

The account-level DMS roles (`dms-vpc-role`, `dms-cloudwatch-logs-role`) are not part of
this teardown. They live in `infra/terraform/account` (separate state and S3 key, see [TERRAFORM_STATE.md](TERRAFORM_STATE.md)), the environment
only reads them, and the script never runs Terraform in that directory, so an environment
teardown cannot delete them. They cost nothing and other DMS users in the account may rely
on them; both carry `prevent_destroy`. See [CDC.md](CDC.md#account-level-dms-roles-terraform-infraterraformaccount).

For a pause instead of a teardown (keep data, stop hourly charges): set `enable_dms = false`
(removes the DMS instance and the interface endpoint), leave Aurora to auto-pause, set
`kinesis_shards` to the minimum, or destroy only `module.kinesis` with `-target`; data in
S3, DynamoDB and Aurora storage stays and bills only as storage.

Status: PREPARED AND TESTED LOCALLY. The review and apply logic ran against stubbed `aws` and
`terraform` commands (`tests/p2/test_p2_teardown_safety.py`) and passes `shellcheck`. It has
never run against AWS, and the destructive apply step was not executed in any environment.
