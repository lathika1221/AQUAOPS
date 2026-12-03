# P2 SQS-first MVP (Asia Pacific, Sydney)

**Status: defined and tested offline only. Nothing is deployed.** No `terraform apply`, no image
push and no AWS API call has been made for this MVP. Every check below ran against local
stand-ins (Moto, local Terraform plans). A deployment needs the owner's explicit approval of the
account, region, plan file, cost line and teardown, like every other P2 stage
([P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md), stage 0 checklist).

Intended spend ceiling: **USD 10 per month**, region **ap-southeast-2**. AWS has no hard spend cap
for these services; the design keeps cost low by creating nothing that bills by the hour, and the
limits that *can* be enforced are enforced in Terraform. An AWS Budget is created as an alert at
USD 10, but **a budget never stops spend** and is not relied on as a cap.

## 1. Architecture

```
python -m aquaops_aws.ingest.sqs_producer        (operator's machine, operator's own credentials)
   │  SendMessageBatch: <=10 entries, <=1 per message group
   │  MessageGroupId        = facility_id|cooling_mode       (same key as Kinesis / P1 Kafka)
   │  MessageDeduplicationId = event_id (sha256 of facility, mode, event hour; deterministic)
   ▼
SQS FIFO  aquaops-dev-telemetry.fifo   SSE-SQS, TLS-only policy, visibility 720 s, 14-day retention
   │  redrive after 5 receives ──────────► SQS FIFO DLQ aquaops-dev-telemetry-dlq.fifo (redrive-allow: this queue only)
   ▼  Lambda event source mapping: standard mode, batch 10, ReportBatchItemFailures, max concurrency 2
Lambda aquaops-dev-sqs-stream-processor   container image, x86_64, 1024 MB, 120 s, unreserved (cap: mapping max concurrency 2)
   ├─► S3 lake  raw/telemetry/…  processed/stream/{scores,dq,dlq}/…   (per-message objects, idempotent keys)
   ├─► DynamoDB state (checkpoint per group, latest state) + event ledger, one transaction per group run
   └─► CloudWatch Logs (14 days) ; alarms: DLQ not empty, oldest message > 15 min, Lambda errors → SNS e-mail
```

Not created: Kinesis stream and Kinesis consumers, VPC, subnets, VPC endpoints, NAT gateway, Glue,
EMR Serverless, Aurora, DMS, Redshift, Secrets Manager. The Kinesis code and modules are unchanged
and still deploy through stages 1-4; the two paths are independent Terraform switches.

### Terraform switches (envs/dev)

| Variable | Default | MVP file | Effect |
|---|---|---|---|
| `enable_kinesis` | true | false | Kinesis stream and its alarms |
| `enable_kinesis_consumers` | true | false | raw-archiver + stream-processor, their roles, log groups, on-failure queue (needs `enable_kinesis`) |
| `enable_sqs` | true | true | FIFO queue + FIFO DLQ, queue policies, DLQ/age alarms |
| `enable_sqs_consumer` | true | true | SQS consumer role; the function only when an SQS image is set (needs `enable_sqs`) |
| `sqs_event_source_enabled` | true | **false** | the mapping exists but does not poll; set true only for a test window |
| `kinesis_lambda_image_uri` / `sqs_lambda_image_uri` | "" | "" | separate images per path; each falls back to the old shared `lambda_image_uri` |
| `enable_network` | true | false | VPC; forced on by Aurora, DMS or Redshift, the only users |
| `enable_glue`, `enable_emr` | true | false | Glue catalog/jobs/crawlers, EMR application and their roles |
| `enable_aurora`, `enable_dms`, `enable_redshift` | false | false | unchanged |
| `region` | **ap-southeast-2** | (owner's tfvars) | provider region |

Offline plans against Moto (`reports/p2/terraform/`, regenerated and diffed by `p2-ci.yml`):

| Plan | Resources | Contents |
|---|---|---|
| `plan_summary_mvp_sqs_only.json` (idle shape) | **38** | 2 SQS FIFO queues, 2 queue policies, 1 redrive-allow policy; 2 DynamoDB tables; 3 S3 buckets with BPA, ownership, SSE, TLS-only policy, lifecycle (+ artifacts versioning, random suffix); 1 ECR repository + lifecycle; 1 IAM role + inline policy; SNS topic, policy, e-mail subscription; pipeline log group; 2 alarms; 1 alert-only budget |
| `plan_summary_mvp_sqs_only_window.json` (test window) | **42** | the above + the SQS Lambda function, its log group, the event source mapping (enabled), its errors alarm |
| stages 1-4 (Kinesis path, unchanged) | 77 / 83 / 83 / 104 | Kinesis stream + both Kinesis consumers; `enable_sqs = false` |

A plan against Moto validates wiring only: AWS validates many arguments at apply time.

## 2. Producer contract

`src/aquaops_aws/ingest/sqs_producer.py` (boto3). Events are the P1 contract events
(`aquaops_stream.contracts.telemetry`, schema v1), identical to what the Kinesis producer sends.

* `MessageGroupId = facility_id|cooling_mode` (`stream_key`); `MessageDeduplicationId = event_id`.
  The producer refuses an event whose `event_id` is not the contract id, whose `synthetic` is not
  `true`, or whose body exceeds 16 KiB.
* Batches of up to 10 entries and 256 KiB, **at most one message per group per batch**; a failed
  entry is re-sent before any later message of its group, so per-group order survives partial
  batch failures (same rule as the Kinesis producer).
* Entry failures with `SenderFault=true` (and call errors such as `AccessDenied`) are permanent and
  reported by event id; service-side failures and throttling (`RequestThrottled`,
  `ThrottlingException`, 5xx, timeouts) are retried with capped exponential backoff and jitter,
  up to 8 attempts. The CLI exits non-zero if any event failed permanently.
* Duplicates: SQS drops a re-send with the same deduplication id inside its 5-minute interval; a
  later re-send (or a Lambda retry) is caught by the consumer's DynamoDB event ledger and is not
  scored twice.

Run (test window only; every message is a billed request):

```bash
eval "$(scripts/p2_env_from_terraform.sh)"          # exports AQUAOPS_SQS_QUEUE_URL among others
python -m aquaops_aws.ingest.sqs_producer --site all --mode all --dataset fault-injected \
  --start 2024-01-01 --end 2024-01-31 --summary-out reports/p2/sqs_producer_summary.json
```

The producer's principal needs only `sqs:SendMessage` on the queue ARN (Terraform output
`sqs_producer_policy_json`; Terraform creates no IAM user or access key).

## 3. Security review

| Check | Result |
|---|---|
| Consumer queue permissions | `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:GetQueueAttributes` on the telemetry queue ARN only (the three actions Lambda's SQS mapping needs) |
| S3 | `s3:PutObject` on `raw/telemetry/*` and `processed/stream/*` of the lake bucket only; no read, list or delete |
| DynamoDB | Get/BatchGet/Query/Put/Update/ConditionCheck/TransactWrite on the state table, its indexes and the ledger; no Scan or Delete (a test ties this list to the calls in `state/dynamo.py`) |
| CloudWatch Logs | `CreateLogStream`, `PutLogEvents` on this function's log group only; Terraform creates the group, so no `CreateLogGroup` |
| Kinesis, KMS, Aurora | none for the SQS role (Aurora Data API statements appear only with `enable_aurora`) |
| Roles per path | Kinesis consumer roles exist only with the Kinesis consumers enabled; Glue, EMR, DMS-S3 and Redshift roles only with their service |
| Trust relationship | Service `lambda.amazonaws.com`, `sts:AssumeRole` only, `aws:SourceAccount` = this account. **Open item:** AWS does not document that Lambda sends `aws:SourceAccount` when it assumes an execution role. If the first apply reports that Lambda cannot assume the role, set `lambda_trust_require_source_account = false`; `iam:PassRole` still limits who can attach the role |
| Encryption | SSE-SQS on both FIFO queues (no KMS key fee, no `kms:` permission needed); S3 SSE-S3; DynamoDB SSE |
| Transport | queue policies deny any request with `aws:SecureTransport = false`; buckets already TLS-only |
| Redrive | FIFO DLQ after `maxReceiveCount = 5` (AWS recommends at least 5 for Lambda); the DLQ accepts redrives only from the telemetry queue; visibility timeout 720 s = 6 x the 120 s function timeout (checked by a Terraform precondition) |
| Ordering on failure | the consumer stops at the first failed group run and reports it and every later record as `batchItemFailures` (AWS guidance for FIFO partial batch responses) |

## 4. Cost (ap-southeast-2)

Source: the official AWS Price List bulk files for ap-southeast-2, read on 2026-12-03
(`https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/<service>/current/ap-southeast-2/index.json`,
publication dates 2026-11-25 to 2026-11-29), snapshot in
`reports/p2/cost/pricing_snapshot_ap-southeast-2.json`. The same prices are shown on the public pages
aws.amazon.com/sqs/pricing, /lambda/pricing, /dynamodb/pricing/on-demand, /s3/pricing,
/cloudwatch/pricing, /ecr/pricing, /kms/pricing and /sns/pricing (not re-read; the price list is the
source used). On-demand, USD, excluding tax. **Free Tier not applied**: for each usage type the first
*paid* row is used. Usage quantities are assumptions (in `scripts/p2_sqs_mvp_cost.py` and the
output), set as upper bounds where AWS behaviour is not documented. Nothing was measured on AWS.

Unit prices used:

| Item | Sydney price |
|---|---|
| SQS FIFO requests | $0.50 per million |
| Lambda x86 compute / requests | $0.0000166667 per GB-second / $0.20 per million |
| DynamoDB on-demand writes / reads / storage | $0.71 / $0.1425 per million units; $0.285 per GB-month |
| S3 Standard storage / PUT / GET | $0.025 per GB-month; $0.0055 per 1,000; $0.0044 per 10,000 |
| CloudWatch Logs ingest / storage; alarm | $0.67 per GB; $0.033 per GB-month; $0.10 per alarm-month |
| ECR storage | $0.10 per GB-month |
| KMS requests (AWS managed keys) | $0.03 per 10,000 |
| SNS e-mail | $2.00 per 100,000 |
| *Kinesis provisioned shard (comparison)* | *$0.0184 per shard-hour = $13.43 per month for one idle shard* |

Estimate (`reports/p2/cost/sqs_mvp_cost_estimate.json`):

| Scenario | USD |
|---|---|
| **Idle month** (stage applied, mapping disabled, no traffic): 3 alarms $0.30, ECR 0.9 GB $0.09, DynamoDB storage $0.01, S3/logs storage < $0.01, KMS $0.01, Terraform state bucket (storage + about 800 requests) < $0.01 | **0.42** |
| Polling left enabled for a whole month (Lambda long-polls an empty queue; 5 pollers assumed, 10 as upper bound) | +0.33 (5) / +0.66 (10) |
| **One 4-hour test window**, 8,928 events (upper bounds: 1 invocation x 1 s x 1 GB per event; 20 DynamoDB write units and 4 S3 PUTs per event; 3 SQS requests per event plus empty receives) : S3 PUTs $0.20, Lambda $0.15, DynamoDB $0.13, CloudWatch Logs $0.03, SQS $0.02, KMS/SNS < $0.01 | **0.54** |
| Idle month + 4 test windows | **2.57** |
| Worst case modelled: polling on all month (10 pollers) + 4 windows | **3.23** |
| Test windows that fit under $10 with polling on all month | 16 |

Kinesis is the reason the earlier Stage 1 could not meet the ceiling: one provisioned shard alone is
$13.43 a month in Sydney while it exists, idle or not.

### Costs that cannot be strictly capped

* **SQS requests**: every send, receive and delete is billed, and AWS has no per-queue spend limit.
  Volume is set by whoever holds `sqs:SendMessage` (only the operator's principal, by IAM).
* **Lambda pollers**: while the mapping is enabled, Lambda long-polls even an empty queue and each
  empty receive is a billed request. The number of pollers is managed by AWS in standard mode.
  Mitigation: `sqs_event_source_enabled = false` outside a window (teardown also disables it). AWS
  does not state explicitly that a disabled mapping stops polling; verify with the queue's
  `NumberOfEmptyReceives` metric after the first window.
* **Lambda compute**: bounded *per hour* by the mapping's maximum concurrency 2 x 1 GB (about $0.12 per hour at
  the x86 rate), not per month. A month of continuous saturation would be about $88; only a
  sustained message flood can cause it, and the DLQ/age alarms and Lambda error alarm fire first.
* **DynamoDB on-demand, S3 requests and CloudWatch Logs ingest** scale with traffic. Lifecycle rules
  and 14-day log retention bound storage, not request or ingest charges.
* **ECR storage**: the lifecycle policy keeps up to 5 images (about $0.45 a month if all are 0.9 GB).
* Data transfer out of AWS and tax: none expected in this design, but not capped.
* **AWS Budgets** only alert, after billing data refreshes (a few times a day). It does not stop
  resources or spend.

## 5. Deployment outline (owner-run, after approval)

1. Stage 0 checklist from [P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md), with
   `region = "ap-southeast-2"` in the git-ignored `terraform.tfvars` and an alert e-mail confirmed.
2. Idle shape: `terraform plan -var-file=terraform.tfvars -var-file=stages/mvp-sqs-only.tfvars.example -out=mvp.tfplan`;
   review (expect 38 to add, 0 to change, 0 to destroy); apply only with written approval.
3. Image: `scripts/p2_build_image.sh lambda --push <account>.dkr.ecr.ap-southeast-2.amazonaws.com/aquaops-dev-lambda`.
4. Test window: re-plan with `-var sqs_lambda_image_uri=<digest URI> -var sqs_event_source_enabled=true`
   (expect 4 to add), run the producer, then re-plan with `sqs_event_source_enabled=false` to stop polling.
5. Teardown: `scripts/p2_teardown.sh` (review mode first; it disables the SQS mapping before the
   reviewed destroy plan).

## 6. Tests (offline)

* `tests/p2/test_p2_sqs_producer.py`: contract ids, batching limits, per-group order under partial
  failure, sender-fault vs retryable errors, backoff, attempt limit; Moto FIFO queue (group order,
  deduplication, producer → queue → consumer end to end, redelivery idempotency, redrive to the DLQ
  after `maxReceiveCount`).
* `tests/p2/test_p2_sqs_processor.py`, `test_p2_sqs_event.py`: consumer grouping, partial batch
  failures, checkpoint + ledger transaction, redelivery with different batch boundaries.
* `tests/p2/test_p2_sqs_mvp_infra.py`: MVP stage flags, committed plans (no Kinesis/VPC/Glue/EMR),
  path independence, queue encryption and redrive, least-privilege IAM, cost model reproducibility.

What is **not** tested: anything on AWS (IAM evaluation, Lambda image start-up, real SQS polling
volume, actual cost). Moto's SQS and DynamoDB are models of the APIs, not the services.

## 7. Account readiness (checked 2026-12-03, read-only)

### Lambda concurrency

`aws lambda get-account-settings --profile aquaops-terraform --region ap-southeast-2` (read-only)
returned `ConcurrentExecutions = 10` and `UnreservedConcurrentExecutions = 10` for the account.

AWS lets a function reserve concurrency only up to the account's unreserved concurrency minus 100
([Configuring reserved concurrency](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html)).
With a quota of 10, *any* reservation (even 1) would fail at apply with `PutFunctionConcurrency`
rejected. The SQS consumer is therefore **unreserved** (`reserved_concurrent_executions = -1`), and
its only cap is the event source mapping's `maximum_concurrency = 2`
([SQS scaling](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html); 2 is the
minimum). The mapping stays disabled (`sqs_event_source_enabled = false`) outside a test window.

* Fits the quota: at most 2 of the 10 unreserved units are used while a window runs; nothing else in
  the MVP invokes Lambda. **No quota increase is needed for the SQS MVP.**
* Trade-off: without a reservation, another function in the account could use the pool and throttle
  the consumer. Throttled SQS messages return to the queue (visibility 720 s) and redrive to the DLQ
  only after 5 receives, so this delays rather than loses data. There are no other AQUAOPS functions.
* The cost ceiling is unchanged: compute is still bounded by 2 concurrent x 1 GB per hour.
* **Kinesis consumers (stages 1-4) are not changed** and still set `reserved_concurrent_executions =
  var.reserved_concurrency` (default 4). On this account that would fail at apply for the same reason;
  those stages need either a Lambda concurrency quota of at least 104 (4 reserved + 100 kept
  unreserved) or the same unreserved change. They are not part of the MVP, and no quota request
  has been made.

### Root user MFA

Root MFA status for this member account has **not** been confirmed. If the organisation uses
centralized root access, the member account may have no root credentials at all, and the status
can only be confirmed from the management account (IAM console, *Root access management*). Nothing
about root credentials or MFA has been changed. Owner action: confirm either "root credentials
removed centrally" or "root MFA enabled" before the first apply.

### Cost Explorer and cost allocation tags

* Cost Explorer in the **console** is free. Its **API** is billed at $0.01 per paginated request, so
  no script, CI job or default test calls it. The one call is a stage-gated check in
  `tests/p2/cloud/test_cloud_stages.py`, which runs only with `AQUAOPS_CLOUD_TESTS=1` on an approved
  account and with `AQUAOPS_CLOUD_COST=1`, and has never been run; each run of it is a billed
  request. Check spend in the console.
* Every resource carries the default tags `project`, `environment`, `phase`, `data`, `managed_by`
  (provider `default_tags`). Tags can only be activated as **cost allocation tags** (Billing console,
  *Cost allocation tags*) after tagged resources exist and the tag keys have appeared there (up to
  24 hours after the first apply). Activate `project` and `environment` then; they are not
  retroactive.
