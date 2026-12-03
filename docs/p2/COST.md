# Cost: per test run, idle month, and what bills while idle

**Estimate, not measurement.** Prices are the AWS public on-demand price list for
us-east-1 (files published 2026-11-25 to 2026-11-29, snapshot in
`reports/p2/cost/pricing_snapshot_us-east-1.json`). Usage quantities are assumptions
written in `scripts/p2_cost_estimate.py`. **The Free Tier is not applied**: which services
an account still gets free usage for depends on the account. No AWS run happened, so
these numbers must be replaced by Cost Explorer figures after the first approved run.
Excludes tax, data transfer out of AWS, Support plans and KMS request charges.

Regenerate: `python scripts/p2_cost_estimate.py --refresh` (downloads the price list).
Re-downloaded on 2026-11-30: some files carry newer publication dates, but no unit price used
here changed, so the totals are unchanged. Per-stage figures and the P1 VM costs:
[../DEPLOYMENT_COST_MODEL.md](../DEPLOYMENT_COST_MODEL.md).

## One test run (every flag on, 4-hour window)

| Item | USD |
|---|---|
| Redshift Serverless, 8 RPU, ~10 active minutes (60 s minimum per active period) | 0.50 |
| Aurora Serverless v2, avg 1 ACU for 4 h (DMS keeps it from pausing) | 0.48 |
| Glue: ETL (2 DPU, 15 min), CDC apply (2 DPU, 10 min), crawler | 0.44 |
| EMR Serverless backfill: 18 vCPU, 36 GB, 100 GB disk for 15 min | 0.29 |
| Secrets Manager interface endpoint, 3 AZ × 4 h | 0.12 |
| CloudWatch Logs ingest, 0.2 GB | 0.10 |
| DMS t3.micro, 4 h | 0.07 |
| Kinesis, 1 shard × 4 h + 8,928 PUT payload units | 0.06 |
| DynamoDB on-demand requests, S3 requests, Lambda | 0.04 |
| **Total** | **≈ 2.11** |

## Idle month (nothing running)

| Resource left in place | Bills by the hour? | USD / month |
|---|---|---|
| Secrets Manager interface endpoint (3 AZ, only with `enable_dms`) | yes | 21.90 |
| DMS replication instance t3.micro + 20 GB storage | yes | 15.88 |
| Kinesis stream, 1 provisioned shard | yes | 10.95 |
| CloudWatch alarms (10) | monthly | 1.00 |
| Secrets (Aurora master, Redshift admin) | monthly | 0.80 |
| ECR images (Lambda 0.9 GB, EMR ~1.5 GB) | storage | 0.24 |
| Aurora storage (cluster paused), Redshift managed storage, S3, DynamoDB | storage | 0.13 |
| **Total with every flag on** | | **≈ 50.90** |
| **Total with defaults** (Aurora, DMS, Redshift off) | | **≈ 12.21** |

### Services that bill while idle (the ones the teardown plan removes first)

1. **Kinesis provisioned shard**: $0.015 per shard-hour from creation to deletion.
2. **DMS replication instance**: per instance-hour whether or not the task runs.
3. **Interface VPC endpoint** (Secrets Manager, for DMS): per AZ-hour.
4. **Aurora Serverless v2** only if it cannot pause: an open connection or an active DMS
   replication slot keeps ACUs billing. A slot left behind after DMS stops also retains
   WAL, so storage grows. Storage, backups beyond the free retention and the secret always bill.
5. **Redshift Serverless** storage (compute bills only while queries run).

Not billed while idle: Lambda, Glue jobs and crawlers, EMR Serverless (no pre-initialised
capacity, auto-stop after 5 minutes), DynamoDB on-demand requests, the S3 gateway endpoint.

### Guards in the Terraform

* `enable_aurora`, `enable_dms`, `enable_redshift` default to `false`; the DMS task is
  created stopped; Lambda functions are not created until an image URI is set.
* Redshift usage limit: 4 RPU-hours per day, then the workgroup is deactivated.
* EMR Serverless capacity cap 16 vCPU / 64 GB; Aurora max 2 ACU.
* AWS Budget at $50/month with alerts at 50 % and 80 % (actual) and 100 % (forecast).
  A budget alerts; it does not stop spend. Alerts go to the SNS topic, and **Terraform refuses
  to plan without at least one `alert_emails` recipient** unless `allow_no_alert_recipients = true`
  is set deliberately. Email subscriptions must be confirmed before the test window; the cloud
  suite fails if the topic has no confirmed subscriber.
* `allowed_account_ids` makes a plan fail if credentials point at another account.

## Approval gate

Nothing is deployed without the person's approval of: account id, region (us-east-1
proposed), the resource list (`reports/p2/terraform/plan_summary_*.json`, to be re-planned
against the real account), this estimate and [TEARDOWN.md](TEARDOWN.md).

## SQS-first MVP, ap-southeast-2 (added 2026-12-03)

The Kinesis-based figures in this file are us-east-1 prices. The SQS-first MVP has its own
Sydney (ap-southeast-2) cost model, priced from the official AWS Price List for that region with no
Free Tier: idle month **$0.42** (incl. the Terraform state bucket), one 4-hour test window **$0.54**, idle + 4 windows **$2.57**, worst
case modelled (polling left on all month + 4 windows) **$3.23**, against a $10 intended ceiling. One
idle Kinesis shard alone costs $13.43 a month in Sydney. Details, assumptions and the costs that
cannot be strictly capped: [P2_SQS_MVP.md](../P2_SQS_MVP.md#4-cost-ap-southeast-2). Regenerate with
`python scripts/p2_sqs_mvp_cost.py --refresh`.
