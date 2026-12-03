# Deployment cost model

**These are estimates, not bills.** Nothing has been deployed or bought, so there is no actual
cost to report. Every figure comes from a public list price read on the date given, multiplied
by a stated usage assumption. After any approved deployment, replace the estimate with the
provider's invoice or Cost Explorer figures, and record both side by side in
`docs/PROJECT_LEDGER.md`.

Prices exclude VAT, GST and other taxes, which depend on the owner's billing country.

## P1 public demonstration (one VM + Cloudflare Tunnel)

Prices were read on **2026-11-30**. The provider is a **candidate**: Hetzner Cloud, Singapore.
Nothing has been ordered. Full sizing rationale: [P1_PUBLIC_DEPLOYMENT.md](P1_PUBLIC_DEPLOYMENT.md#5-vm-sizing).

| Item | Minimum: CPX22 (2 vCPU, 4 GB, 80 GB, 1 TB traffic) | Recommended: CPX32 (4 vCPU, 8 GB, 160 GB, 2 TB traffic) | Source and status |
|---|---|---|---|
| VM, including the primary IPv4 | €26.99 / month | €49.49 / month | hetzner.com/cloud/regular-performance ("Price incl. IPv4", excl. VAT), recomputed 2026-11-30 |
| Public IPv4 (included above) | $0.60 / month in the USD listing | same | stackrates.ai USD listing: $30.99 and $57.99 without IPv4 |
| Domain (only if a new one is bought) | ≈ $10.46 / year ≈ $0.87 / month (`.com`, Cloudflare Registrar) | same | secondary source (whtop.com); owner may already own one |
| DNS and Cloudflare Tunnel | $0 (free plan) | $0 | assumption, Cloudflare plan terms not re-fetched |
| Provider backups (optional, 20 % of the server price) | ≈ €5.30 / month | ≈ €9.80 / month | Hetzner billing terms as quoted by agentdeals.dev |
| Snapshots (optional) | €0.0143 / GB-month | same | Hetzner list price |
| Local backup files (7 × ≈ 22 MB) | on the VM disk, $0 | same | measured dump size |
| Traffic beyond the included amount | €7.40 / TB | €7.40 / TB | Hetzner Singapore overage |
| Logging | $0: journald and Docker logs are capped on the VM disk | same | `deploy/p1/host-setup/files` |
| **Monthly estimate** | **≈ €27 (≈ €32 with backups)** + domain if bought | **≈ €49.50 (≈ €59.30 with backups)** + domain | |

Data-transfer assumption: a demonstration audience is far below the included traffic. Viewer
load has not been tested, so heavy public traffic is not covered by this model.

## P2 AWS (us-east-1)

Prices: AWS Price List bulk files for us-east-1, **re-downloaded 2026-11-30**
(`python scripts/p2_cost_estimate.py --refresh`). Some files had a newer publication date
(S3, Glue and VPC on 2026-11-29; RDS and ECR on 2026-11-27), but no unit price used here
changed, so every total is the same as the committed estimate of 2026-11-28. Snapshot:
`reports/p2/cost/pricing_snapshot_us-east-1.json`; result: `reports/p2/cost/cost_estimate.json`.
The Free Tier is **not** applied, because it depends on the account.

### Idle and test-window cost by stage

| Stage | Resources (offline plan) | Bills by the hour while idle | Idle month | One 4-hour test window |
|---|---|---|---|---|
| 1. Foundation | 81 | Kinesis shard, $0.015/h | **$11.27** | $0.06 |
| 2. + Lambda consumers | 87 | same | **$11.56** | $0.20 |
| 3. + Glue / EMR runs | 87 | same | **$11.71** | $0.79 |
| 4. + Aurora, DMS, Redshift | 104 | Kinesis, DMS instance, Secrets Manager interface endpoint (3 AZ): ≈ $0.067/h | **$50.50** | $2.11 |

The two figures quoted elsewhere in the repository are the same model with a more
conservative assumption of 10 CloudWatch alarms and both images stored:

* **P2 default idle (Aurora, DMS and Redshift off): ≈ $12.21 per month.**
* **P2 every flag on, idle: ≈ $50.90 per month.** This is **above the $50 monthly budget**
  that Terraform creates, so Stage 4 must be a time-boxed window, followed by the teardown
  or by setting the flags back to `false`.
* **One 4-hour test with every flag on: ≈ $2.11.**

### What the 4-hour test assumes

| Item | USD |
|---|---|
| Redshift Serverless, 8 RPU, ≈ 10 active minutes | 0.50 |
| Aurora Serverless v2, 1 ACU average for 4 h | 0.48 |
| Glue: ETL (2 DPU, 15 min), CDC apply (2 DPU, 10 min), crawler | 0.44 |
| EMR Serverless backfill: 18 vCPU, 36 GB, 100 GB disk for 15 min | 0.29 |
| Secrets Manager interface endpoint, 3 AZ × 4 h | 0.12 |
| CloudWatch Logs ingest, 0.2 GB | 0.10 |
| DMS t3.micro, 4 h | 0.07 |
| Kinesis, 1 shard × 4 h, 8,928 records | 0.06 |
| DynamoDB requests, S3 requests, Lambda | 0.04 |
| **Total** | **≈ 2.11** |

### Data transfer and logging assumptions

* All traffic stays in one region: producer → Kinesis → Lambda → S3 and DynamoDB, Glue and EMR
  → S3, DMS → S3. There is **no NAT gateway**; S3 is reached through a gateway endpoint (no
  charge), and the only interface endpoint is the Secrets Manager one that DMS needs (Stage 4).
* Data transfer out of AWS is not modelled: the only outbound traffic is the operator's CLI and
  console use, and the producer's uploads from the operator's machine are inbound (free).
* CloudWatch Logs: 0.2 GB ingested per test at $0.50/GB. Log groups keep 14 days. Storage at
  that volume rounds to $0.00.
* Cost Explorer API: $0.01 per request, used only when the cloud tests run with `AQUAOPS_CLOUD_COST=1`.

### Exclusions

Taxes; AWS Support plans; KMS request charges (S3 uses SSE-S3 or AWS-managed keys);
Cost Explorer queries beyond the one in the test suite; MWAA (not used; Airflow runs locally);
the Terraform state bucket (a few KB, < $0.01/month); GuardDuty, Security Hub, Config and
CloudTrail Lake if the owner enables them account-wide; data transfer out of AWS; the
operator's time; and any usage beyond the stated windows (for example a DMS instance left
running).

## Guards that limit spending

* Terraform creates nothing with optional cost unless a flag is set; Lambda functions are not
  created until an image URI is given.
* AWS Budget: $50 per month, alerts at 50 % and 80 % actual and 100 % forecast. A budget alerts;
  it does not stop spending.
* Redshift usage limit (4 RPU-hours per day), EMR capacity cap (16 vCPU / 64 GB), Aurora
  maximum 2 ACU, a single Kinesis shard.
* `allowed_account_ids` refuses any other account; no workflow can apply Terraform or push images.
* The P1 VM is the only recurring cost if P2 is never deployed.

## SQS-first MVP, ap-southeast-2 (added 2026-12-03)

The Kinesis-based figures in this file are us-east-1 prices. The SQS-first MVP has its own
Sydney (ap-southeast-2) cost model, priced from the official AWS Price List for that region with no
Free Tier: idle month **$0.42** (incl. the Terraform state bucket), one 4-hour test window **$0.54**, idle + 4 windows **$2.57**, worst
case modelled (polling left on all month + 4 windows) **$3.23**, against a $10 intended ceiling. One
idle Kinesis shard alone costs $13.43 a month in Sydney. Details, assumptions and the costs that
cannot be strictly capped: [P2_SQS_MVP.md](P2_SQS_MVP.md#4-cost-ap-southeast-2). Regenerate with
`python scripts/p2_sqs_mvp_cost.py --refresh`.
