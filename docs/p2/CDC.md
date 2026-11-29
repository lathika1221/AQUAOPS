# CDC: Aurora PostgreSQL to the lake with AWS DMS

**AWS DMS was not run** (no AWS account). The pipeline that consumes DMS output was run
end to end against a local emulator that writes the same file contract from PostgreSQL's
own logical decoding. DMS is not zero-latency: its lag has to be measured on a real task,
and the figures below are the emulator's, which say nothing about DMS.

## Source: the operational schema

`db/aurora/migrations/` (applied by `aquaops_aws.ops.migrate`, locally with psycopg and
on AWS through the RDS Data API):

* `ops.locations`, `ops.facilities`, `ops.cooling_systems` (with `control_mode` CHECK =
  `advisory_only`), `ops.incidents`, `ops.incident_actions` (`actor_type = 'human'` only),
  `ops.audit_log`, `ops.cdc_heartbeat`.
* Every replicated table has a primary key. DMS needs one to replicate UPDATE and DELETE
  to S3 with full row images; `tests/p2/test_p2_infra.py` checks that the Terraform table
  list equals `aquaops_aws.cdc.tables.PRIMARY_KEYS`.
* A generic audit trigger (`ops.audit()`, PK columns passed by `TG_ARGV`) records every
  change; incident status changes go only through `ops.record_incident_action` by a human.

## DMS configuration (Terraform `modules/dms`)

* `full-load-and-cdc`, task created stopped (`start_replication_task = false`).
* Source: `aurora-postgresql`, `test_decoding` plugin (as the emulator), WAL heartbeat
  every minute so the slot's LSN advances when the tables are idle, credentials from the
  RDS-managed secret (never in Terraform state).
* Target: S3 Parquet under `cdc/aurora/<schema>/<table>/`, CDC files date-partitioned
  `YYYYMMDD`, `IncludeOpForFullLoad`, `TimestampColumnName = dms_commit_ts`, and two
  transformation rules adding `$AR_H_CHANGE_SEQ` (`dms_change_seq`) and
  `$AR_H_STREAM_POSITION` (`dms_stream_position`, the LSN).
* `cdc_inserts_and_updates = false`, so deletes arrive as `Op = D` rows.
* `cdc_max_batch_interval = 60 s`, `cdc_min_file_size = 32 MB`: whichever comes first
  closes a file. **This interval is a floor on the lag you will observe in the lake**;
  lowering it trades lag for more, smaller files.
* Data validation is enabled in the task settings (`ROW_LEVEL`). Whether DMS validation
  supports this S3 Parquet target configuration must be confirmed on the first run; the
  pipeline does not depend on it, because it runs its own reconciliation.

## Account-level DMS roles (Terraform `infra/terraform/account`)

DMS looks up two IAM roles by fixed name, once per account, shared by every DMS user in it:

| Role | AWS managed policy | Needed for |
|---|---|---|
| `dms-vpc-role` | `AmazonDMSVPCManagementRole` | creating the replication subnet group / instance ENIs |
| `dms-cloudwatch-logs-role` | `AmazonDMSCloudWatchLogsRole` | task logging (`EnableLogging: true` in the task settings) |

They are defined in a separate stack, `infra/terraform/account`, with its own state, not
in `envs/dev`:

* Trust: only `dms.amazonaws.com`, and only with `aws:SourceAccount` equal to this account
  (confused-deputy protection). The account id comes from the caller identity, and the
  provider's `allowed_account_ids` refuses any other account.
* `prevent_destroy` on both roles and both policy attachments, so `terraform destroy` of
  this stack errors out instead of deleting them. Removing a role is a deliberate edit.
* If a role already exists in the account, list it in `adopt_existing_roles`; the plan
  then imports it (role and attachment) instead of creating it, and shows every change
  Terraform would make to it, such as replacing its trust policy with the one above, for
  review before an apply. A role that exists but is not listed makes the apply fail with
  `EntityAlreadyExists`; it is never overwritten silently.
* `envs/dev` (module `dms`) only reads the two roles, and only when `enable_dms` is on.
  A missing role fails `terraform plan` before any DMS resource is created. Because the
  environment does not own the roles, the environment teardown cannot delete them.
* Each role's trust policy is checked semantically by `modules/iam_trust_check` (pure
  Terraform, parses the JSON), both when `envs/dev` reads the roles and on the policy the
  account stack writes. It passes only if the policy is valid JSON, has at least one Allow
  statement, and **every** Allow statement has `Principal` exactly
  `{"Service": "dms.amazonaws.com"}` (no `*`, AWS, Federated or extra service principal,
  no `NotPrincipal`), `Action` exactly `sts:AssumeRole` (no wildcard, no `NotAction`,
  and no other action: `sts:TagSession` is rejected, because the DMS user guide's trust
  policies for these roles grant `sts:AssumeRole` only) and `Condition.StringEquals."aws:SourceAccount"` equal to
  the current account id from `aws_caller_identity` (`StringLike`, another account or a
  malformed `Condition` fail). Statement and values may be single items or lists; Deny
  statements are allowed. A failure stops the plan with the reasons, per role.
* State: the account stack has its own S3 state key, see
  [TERRAFORM_STATE.md](TERRAFORM_STATE.md).

Order for a first DMS run (after approval; nothing here has been applied): set up the account
stack's remote state ([TERRAFORM_STATE.md](TERRAFORM_STATE.md)), check which roles exist
(`aws iam get-role --role-name dms-vpc-role`, same for `dms-cloudwatch-logs-role`), plan and apply `infra/terraform/account` with those listed in
`adopt_existing_roles`, then plan `envs/dev` with `enable_dms = true`. The roles cost nothing.

## Applying changes (`aquaops_aws.cdc.apply`, `spark/jobs/glue_cdc_apply.py`)

* Order by `dms_change_seq`, never by file arrival; full-load rows sort before every change.
* Exact duplicates (same key, sequence and operation, as from a re-delivered file) are dropped.
* A change older than the snapshot's sequence for its key is counted as `late_superseded`.
* Deletes keep a tombstone with its sequence, so a late insert cannot resurrect the row.
* Incremental: processed file names are recorded per table; reruns skip them.

The Python reference and the Spark job implement the same rules and a test checks they
produce the same snapshot (`tests/p2/test_p2_aurora_cdc.py`).

## Freshness gate (AWS path)

The DMS task is created stopped, so a scheduled run can meet a stopped or stale task while
an older, already-reconciled snapshot sits in the lake. `aquaops_aws.cdc.freshness.gate`
fails `cdc_reconciliation` unless (1) the task status is `running` (it must be started
manually for the test window), (2) a `CDCLatencyTarget` datapoint exists from the last
15 minutes and its maximum is at most 300 s, and (3) the lake copy of `ops.cdc_heartbeat`
has reached the heartbeat that `replay_or_ingest` wrote at the start of this run, which
proves a change committed during this run went through DMS and the CDC apply job. Only
then are rows reconciled. Unit tests: `tests/p2/test_p2_cdc_freshness.py`; the opt-in
cloud test fails (rather than skips) when the task is not running.

## Reconciliation and lag

`aquaops_aws.cdc.reconcile` compares source tables with the live rows of the lake
snapshot: counts, keys missing on either side, and canonical row hashes (timestamps as UTC
microseconds, floats by `repr`, JSON with sorted keys).

`aquaops_aws.cdc.lag`: `ops.cdc_beat()` updates the heartbeat row; lag = time the CDC file
became visible (S3 `LastModified`) − source commit time. On AWS the DMS
`CDCLatencySource`/`CDCLatencyTarget` metrics are read as well, and an alarm fires above 5 min.

### Local results (emulator, not DMS)

| Run | Tables reconciled | Emulator delivery delay p50 / p95 / max |
|---|---|---|
| `airflow-local-1` (host) | 7 of 7 match | 0.64 s / 1.05 s / 1.05 s (5 samples) |
| `compose-1` (Docker Compose) | 7 of 7 match | 0.64 s / 1.05 s / 1.05 s (5 samples) |

The delay is the emulator's polling interval plus file write time.
