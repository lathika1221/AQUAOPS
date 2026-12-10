# P2 status: what was deployed, what was only tested locally

**Update 10 December 2026: only the SQS-first MVP is deployed to AWS.** With the owner's approval it
runs in account ending 5839, ap-southeast-2: 42 Terraform-managed resources, the SQS consumer Lambda
Active on image digest `sha256:5e365946bb76467a3c61ebd57a607e22197a8a75985ac284bb65c976e77be428`,
the event source mapping **Disabled** (idle), the telemetry queue and DLQ empty. The mandatory
acceptance run on 10 December 2026 passed: two successful invocations, zero errors, and a duplicate
delivery detected without a second score. The teardown review passed and was **not** applied.
Evidence: [../P2_SQS_MVP.md section 8](../P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026).
A read-only re-check later on 10 December 2026 found the same state, and showed that SQS polling
stopped once the mapping was disabled (section 8, *Read-only re-verification*).

**The rest of P2 is not deployed.** The table below is per service of the full P2 design. Unless a
row says otherwise, the status is the one recorded when P2 was built (no AWS account then: nothing
applied, no paid resource, no AWS charge). No service is marked complete on AWS just because its
Terraform exists.

## SQS-first MVP on AWS (10 December 2026)

| Component | AWS status |
|---|---|
| SQS FIFO `aquaops-dev-telemetry.fifo` and FIFO DLQ | **Deployed**; both empty (0 visible, in flight, delayed) |
| Lambda `aquaops-dev-sqs-stream-processor` (container image, ECR) | **Deployed**, Active on the approved digest; invoked on AWS (smoke test, then the acceptance original and duplicate) |
| SQS event source mapping | **Deployed**, **Disabled** after the acceptance run |
| DynamoDB state table and event ledger | **Deployed**; ledger 2 items, checkpoint `events_applied` 2 |
| S3 lake, artifacts and logs buckets | **Deployed**; lake holds 3 raw, 2 scores, 1 DQ object |
| CloudWatch alarms, SNS e-mail, AWS Budget (alert only) | **Deployed**; alarms OK, e-mail subscription confirmed |
| Terraform | **Applied** for the MVP only: 42 managed resources, S3 remote state in ap-southeast-2 |
| Anomaly detection on AWS | **Not verified**: both scored events were in warm-up (`warming_up` / `partial_warmup`) |

## Full P2 design: status per service

Legend: **Local** = the code ran end to end against a local stand-in;
**Emulated** = ran against Moto, which implements the API surface, not AWS behaviour
(limits, latency, IAM, billing); **Defined** = Terraform/config exists and passes
`terraform validate` and an offline plan, never applied.

| Service | AWS status | What actually ran | Evidence |
|---|---|---|---|
| Kinesis Data Streams | Defined | Producer + both consumers against Moto Kinesis: 8,928 events, 744 PutRecords calls, 0 failed, ordering per key kept | `tests/p2/test_p2_ingest_lambda.py`, `reports/p2/local_run/replay_and_ingest.json` |
| Lambda (raw archiver, stream processor) | Defined | Handlers run in-process by a local driver; the container image builds (851 MB) and both handlers run from it against Moto, including a redelivered batch | `reports/p2/lambda_image/smoke_moto.json` |
| DynamoDB | Defined + Emulated | Latest state, anomaly status, pipeline health, checkpoint/watermark transaction and stale-write rejection against Moto | `tests/p2/test_p2_ingest_lambda.py` |
| S3 lake | Defined | Same layout on the local filesystem (raw, bronze, quarantine, silver, gold, reports) and Moto S3 | `reports/p2/local_run/glue_etl.json` (`zones`) |
| Glue Data Catalog | Defined + Emulated | Table definitions generated from the contract; controlled schema update (add-column applied; type change or removal refused) against Moto Glue | `tests/p2/test_p2_infra.py`, `infra/glue/tables/` |
| Glue ETL (PySpark) | Defined | Job ran on local PySpark 3.5 (Parquet); re-run idempotent; quality rules and quarantine exercised. The Iceberg write path needs the Glue runtime and has **not run** | `reports/p2/local_run/glue_etl.json` |
| Glue Data Quality (DQDL) | Defined | Ruleset generated from the contract; its syntax has not been checked by the Glue service | `infra/glue/dq/silver_telemetry.dqdl` |
| EMR Serverless | Defined | Backfill/reconciliation job ran on local PySpark; telemetry, scores and gold reconcile with the streaming and Glue paths. Custom image defined, **not built** (base image registry blocked) | `reports/p2/local_run/emr_backfill.json` |
| Aurora PostgreSQL | Defined | Schema, triggers, audit trail and human-only actions on local PostgreSQL 16 | `tests/p2/test_p2_aurora_cdc.py` |
| DMS (full load + CDC) | Defined | A local emulator writes DMS-format files from PostgreSQL logical decoding; apply and reconciliation pass on all 7 tables. **Lag measured is the emulator's, not DMS's** | `reports/p2/local_run/cdc_*.json` |
| Redshift Serverless + dbt | Defined | dbt (18 models, 45 tests, freshness) on PostgreSQL 16 standing in for Redshift; the project parses with dbt-redshift 1.11.2 | `reports/p2/local_run/dbt_build.json` |
| Airflow | Local | DAG runs end to end with `airflow dags test` (133 s) and inside Docker Compose; MWAA not provisioned | `reports/p2/local_run/`, `reports/p2/airflow_compose/` |
| Terraform | Defined | `fmt` and `validate` pass on `envs/dev` and `account`; offline plan against a Moto server: 81 resources with defaults, 104 with every flag on (the account-level DMS roles moved to `infra/terraform/account`: 4 to create in a fresh account, or 4 imports when adopting existing roles); with DMS on and the roles missing, or with a trust policy that fails the semantic check, the plan fails as intended; the trust check's 18 `terraform test` cases pass. Remote state (S3, `use_lockfile`) was configured by example only at that time; it was initialised for the SQS-first MVP on 2026-12-06 ([TERRAFORM_STATE.md](TERRAFORM_STATE.md)) | `reports/p2/terraform/` |
| CloudWatch alarms, SNS, Budget | Defined | Not exercised | `infra/terraform/modules/observability` |

## Before anything else is deployed

The deployment is split into approved stages 0–5 with per-stage plans and costs:
[../P2_AWS_DEPLOYMENT_STAGES.md](../P2_AWS_DEPLOYMENT_STAGES.md). Status on 2026-11-30:
PREPARED AND TESTED LOCALLY, BLOCKED BY OWNER INPUT (no AWS account), NOT DEPLOYED. Status on
2026-12-10: the account exists and the SQS-first MVP is deployed (above); stages 1-4 (the Kinesis
path, Glue, EMR Serverless, Aurora, DMS, Redshift) are still NOT DEPLOYED.

The order requires approval of the account, region, resource list, cost and teardown
plan. Those are prepared in [COST.md](COST.md) and [TEARDOWN.md](TEARDOWN.md); the
resource list is `reports/p2/terraform/plan_summary_*.json`. The cloud integration suite
(`tests/p2/cloud/`) is written to run only when `AQUAOPS_CLOUD_TESTS=1` and an approved
account id is given.
