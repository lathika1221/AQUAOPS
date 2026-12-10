# AQUAOPS completion ledger

Append-only record of completion work, so a later session can resume without losing
decisions. Newest entries last. Times are UTC.

## Decisions (standing)

* No `terraform apply`, AWS deployment or paid resource without the owner's written approval
  of account, region, credentials, budget, resource scope and teardown.
* No secrets in Git. `.env` stays local.
* `experiments/p0.yaml`, its seed and P0 parameters are not changed to make anything pass.
* P3.3 stays `candidate_not_adopted`.
* P3.4 is deferred by the owner and is not a deployment prerequisite. Do not send access-request
  emails, purchase subscriptions or wait for replies. Reopen only for a suitable openly licensed
  dataset that is directly downloadable without permission or payment; until then P3.4 remains
  scientifically incomplete. Synthetic data are never a substitute for this second real source.
* P3.5 = integration and acceptance only, until the owner defines it.
* Synthetic data are never described as real-world validation.
* Figures are not re-rendered without an owner decision.
* No VM, domain, DNS, tunnel, new AWS resource, `terraform apply` or ECR push without explicit
  owner approval of scope, cost, access and teardown. The P2 SQS-first MVP is already deployed and
  accepted under its prior approval; this does not authorise further AWS stages. Status labels:
  PREPARED AND TESTED LOCALLY, READY FOR OWNER CONFIGURATION, BLOCKED BY OWNER INPUT, NOT DEPLOYED,
  LIVE AND VERIFIED (only after a real, owner-verified deployment).
* P1 public-demo cloud deployment remains PAUSED (2026-12-01) until the owner approves an
  affordable recurring hosting budget and supplies the required host, access and tunnel inputs.
  This does not change the separately approved and completed P2 SQS-first MVP.
* 2026-12-03 to 2026-12-10: the owner approved the P2 SQS-first MVP in ap-southeast-2 (USD 10 a month
  ceiling), step by step. It is the only AWS deployment; the P1 public demo stays paused and P2 stages
  1-4 stay not deployed. The SQS mapping stays Disabled outside an owner-approved test window.

## Entries

| Time | Item | Result | Evidence |
|---|---|---|---|
| 2026-11-28 | P0 (PR #1), P1 (PRs #2, #3), P2 (PR #4) merged | complete; P2 not deployed | README status table |
| 2026-11-29 | P3.1 to P3.3 (PRs #5, #6, #7), P3 test robustness (#8, #9) merged | complete; P3.3 candidate only | `reports/p3/` |
| 2026-11-29 18:02 | PR #10 (P0 gate) merged as `5103f6d`; `experiment` run 46292961766 on main | PASS, 18/18 tables identical, artifact id 15323097320 | completion report, P0 section |
| 2026-11-29 18:00 | Local full P0 run (cloud container) | all outputs byte-identical; gate PASS (strict) | completion report |
| 2026-11-29 18:05 | P2 local: tests, Terraform validate/test/plans | 38 passed; 18 trust tests; plans equal committed summaries | completion report |
| 2026-11-29 18:20 | P1 local: smoke, integration, full replay, evaluate, failure injection | all passed | completion report |
| 2026-11-29 18:25 | P3 regeneration (audit, benchmark, calibration) | no diff | completion report |
| 2026-11-29 18:45 | PR #11: P0 input integrity and boundary tests | merged as `696cc86` after 8/8 checks passed | https://github.com/lathika1221/AQUAOPS/pull/11 |
| 2026-11-29 | PR #12: completion docs, runbook, architecture, checklist, ledger, P3.4 record | opened | https://github.com/lathika1221/AQUAOPS/pull/12 |
| 2026-11-30 | P1 public read-only demo readiness (PR A): V005 public role, read-only dashboard mode, `deploy/p1` compose/scripts/host setup, CI smoke | PREPARED AND TESTED LOCALLY; NOT DEPLOYED | [docs/P1_PUBLIC_DEPLOYMENT.md](P1_PUBLIC_DEPLOYMENT.md) |
| 2026-11-30 | PR #13 (P1 public demo readiness) merged as `61b1e94` after 8/8 PR checks passed | merged; nothing deployed | https://github.com/lathika1221/AQUAOPS/pull/13 |
| 2026-11-30 | P2 staged AWS readiness (PR B): stage tfvars and offline plans (81/87/87/104), reviewed two-step teardown with destroy-plan checker, image build script, per-stage cloud tests, price list refresh (totals unchanged), deployment master plan, cost model, acceptance checklist | PREPARED AND TESTED LOCALLY; BLOCKED BY OWNER INPUT (no AWS account); NOT DEPLOYED. EMR image not built (sandbox proxy refuses `public.ecr.aws`) | [docs/P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md), [docs/DEPLOYMENT_MASTER_PLAN.md](DEPLOYMENT_MASTER_PLAN.md) |
| 2026-12-01 | Cloud deployment PAUSED by the owner (no recurring hosting budget). Local demo: `docs/LOCAL_DEMO_RUNBOOK.md`, `deploy/p1/scripts/demo-evidence.sh`, dashboard KPI layout fix; runbook executed from a clean state | LOCAL VALIDATION / SYNTHETIC DATA: 7/7 evidence checks PASS; unit 422 passed / 28 skipped; integration 54 passed; both smoke tests and failure injection passed. NOT DEPLOYED; cloud spend ₹0 | [reports/local-demo/](../reports/local-demo/README.md) |
| 2026-12-03 | PR #19 (SQS-first AWS MVP, ap-southeast-2) merged into `main` as `5a373ae`; post-merge `p1-ci` and `p2-ci` passed | merged; NOT DEPLOYED | https://github.com/lathika1221/AQUAOPS/pull/19 |
| 2026-12-03 | AWS authentication verified read-only: provider profile `aquaops-terraform` (source profile `aquaops-index-zero`), region ap-southeast-2, account identity and Terraform permissions confirmed (account id not recorded here). Lambda `ConcurrentExecutions = 10`, `UnreservedConcurrentExecutions = 10`. No state bucket. Monthly target $10 | READY FOR OWNER CONFIGURATION; no AWS resource created, no apply, no ECR push, cloud spend $0 | [docs/P2_SQS_MVP.md §7](P2_SQS_MVP.md#7-account-readiness-checked-2026-12-03-read-only) |
| 2026-12-03 | Deployment-blocker fixes: backend examples and state-bucket instructions moved to ap-southeast-2 (organisation SCP denies other regions); account stack default region ap-southeast-2; SQS consumer unreserved (`-1`), capped by mapping max concurrency 2 (a reservation needs 100 units left unreserved, impossible on a quota of 10); state bucket added to the cost model (idle month $0.41 → $0.42); root MFA and Cost Explorer notes | PREPARED AND TESTED LOCALLY; NOT DEPLOYED | [docs/p2/TERRAFORM_STATE.md](p2/TERRAFORM_STATE.md), [docs/P2_SQS_MVP.md](P2_SQS_MVP.md) |

### Current blockers (2026-12-03; superseded by the 2026-12-10 status below)

1. Owner approval and creation of the Terraform state bucket in ap-southeast-2 ([TERRAFORM_STATE.md](p2/TERRAFORM_STATE.md)).
2. Root MFA status (or centralized root access) confirmed from the management account.
3. Owner review of the first real `terraform plan` (expect 38 to add for the idle MVP), then written approval to apply.
4. Lambda image build and ECR push (needs approval) before any test window (42 resources).
5. Kinesis stages 1-4 would need a Lambda concurrency quota of at least 104 or the unreserved change; not needed for the SQS MVP.

### Entries, 2026-12-03 to 2026-12-10 (SQS-first MVP on AWS)

| Time | Item | Result | Evidence |
|---|---|---|---|
| 2026-12-03 | Terraform state bucket created in ap-southeast-2 (owner-approved) | versioning, SSE-S3, public access blocked, TLS-only, operator-only policy | [docs/p2/TERRAFORM_STATE.md](p2/TERRAFORM_STATE.md) |
| 2026-12-06 | `envs/dev` backend initialised; read-only plan of the idle MVP | 38 to add / 0 / 0. Root audit: no root password, keys or MFA device listed; centralized root access NOT VERIFIED (SCP-denied check) | [docs/P2_SQS_MVP.md §7](P2_SQS_MVP.md#root-user-mfa) |
| 2026-12-09 | Idle MVP applied (owner-approved); post-apply audit | 38 managed; 12/12 checks passed; SNS e-mail confirmed | [docs/P2_SQS_MVP.md §8](P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026) |
| 2026-12-09 | Lambda image `29cd7a3af589` pushed to ECR (owner-approved) | digest `sha256:5e365946bb76467a3c61ebd57a607e22197a8a75985ac284bb65c976e77be428`, single v2 manifest | same |
| 2026-12-09 | SQS Lambda, log group, mapping (Disabled) and errors alarm applied from a saved plan; mapping then enabled from a saved plan | 4 added; 42 managed | same |
| 2026-12-10 05:42-05:46 | SQS smoke test ("Stage 4" in the deployment threads): event `61a59a5b0244423d18fc0ed7fe84fef1` (00:00Z); mapping disabled after | 1 invocation, 0 errors; cold start ran past the 10 s init phase | same |
| 2026-12-10 05:54-06:14 | Mandatory acceptance run on `main` 29cd7a3 (owner-approved enable, run, disable) | **PASSED.** Event `65486403022ef93fb5ec25d5f702a918` (01:00Z, owner-approved instead of 00:00Z, already applied by the smoke test because event ids ignore the replay id): scored once, `warming_up` / `partial_warmup`; duplicate 6.5 min later detected, no second score; 2 invocations, 0 errors; mapping Disabled; queues 0/0; 42 managed; alarms OK; teardown review ok, not applied | `.p2/acceptance/REPORT.md` (git-ignored, owner's machine); [docs/P2_SQS_MVP.md §8](P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026) |
| 2026-12-10 | Documentation close-out of the SQS-first MVP (README, P2 status, stages, completion report, this ledger) | docs only; no code, Terraform, AWS or state change | PR #23 |
| 2026-12-10 ~13:20 UTC | Read-only re-verification of the deployed MVP (describe/list/get only) | state matches the acceptance record: 42 managed, Lambda Active on the approved digest, mapping Disabled, queues 0/0, lake 3 raw / 2 scores / 1 DQ, alarms OK; `NumberOfEmptyReceives` 0 every hour after the disable. No plan, apply, message or invocation | [docs/P2_SQS_MVP.md §8](P2_SQS_MVP.md#read-only-re-verification-10-december-2026-about-1320-utc) |
| 2026-12-10 | Owner decision: stop P3.4 access-request and paid-download work | P3.4 deferred; no second dataset acquired; P3.4 explicitly removed as a deployment prerequisite. No emails sent and no purchase made. | Owner instruction; [P3.4 acquisition record](p3/P3_4_DATA_ACQUISITION.md) |

### Current status (2026-12-10)

* P2 SQS-first MVP: **DEPLOYED AND ACCEPTED · IDLE** (42 resources, Lambda Active on the approved digest,
  polling Disabled, queues empty). Anomaly detection on AWS not verified (warm-up only).
* Remaining P2 stages and the P1 public demo: NOT DEPLOYED.
* P3.3 stays `candidate_not_adopted`; P3.4 is deferred by owner and is not a deployment gate;
  P3.5 stays undefined.
* Open: root user security NOT VERIFIED (owner-deferred); actual spend unmeasured; the reviewed destroy
  plan is not to be applied without a new owner decision.

## Resume here

P2 SQS-first MVP is complete. P3.4 is deferred and must not hold up deployment work. The P1 public
demo still needs its owner-approved host/cost and owner-held SSH, hostname and tunnel inputs; no
hosting resource can be created without them. Remaining P2 services require separate approval and
are not needed to call the SQS-first MVP complete. Before new work, check `main` CI is green and
re-read the standing decisions above.
