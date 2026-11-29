# Teardown plan

Goal: after an approved test window, nothing that bills by the hour remains, and every
leftover is listed. Script: `scripts/p2_teardown.sh --account <id> [--env dev] [--dry-run]`
(refuses to run if the credentials belong to another account). Without `--yes` it is a dry run that changes nothing and prints the destroy plan; with `--yes` it applies exactly that saved plan, so no interactive confirmation is needed and nothing outside the displayed plan is touched.

| Step | Why this order |
|---|---|
| 1. Disable the Lambda event-source mappings | stops consumers writing while things are deleted |
| 2. Stop the DMS task and wait; if the Aurora cluster is kept, drop the `aquaops_dms` replication slot (`SELECT pg_drop_replication_slot(...)`) | the task holds a logical replication slot; a slot left behind keeps WAL growing and the cluster from pausing |
| 3. Cancel running EMR Serverless jobs | the application cannot be deleted with running jobs |
| 4. `terraform plan -destroy -out` (shown), then `terraform apply` of that saved plan, with the same variables as the apply | removes every resource Terraform created; `disposable = true` empties buckets, force-deletes ECR images and skips the final Aurora snapshot |
| 5. Delete only log groups named for this environment (containing `aquaops-<env>-`, or under `/aquaops/<env>/`: DMS task logs, RDS log exports) and list manual Aurora snapshots | Terraform does not own these. Shared defaults (`/aws-glue/jobs/output`, `/aws-glue/jobs/error`, `/aws-glue/crawlers`) are never deleted, because other jobs in the account write there; our Glue jobs log continuously to their own `/aquaops/<env>/glue`, and Glue's short driver output/error streams in the shared groups are left to those groups' retention |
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

Status: the script has been syntax-checked only. It has not run against AWS.
