# AQUAOPS completion ledger

Append-only record of completion work, so a later session can resume without losing
decisions. Newest entries last. Times are UTC.

## Decisions (standing)

* No `terraform apply`, AWS deployment or paid resource without the owner's written approval
  of account, region, credentials, budget, resource scope and teardown.
* No secrets in Git. `.env` stays local.
* `experiments/p0.yaml`, its seed and P0 parameters are not changed to make anything pass.
* P3.3 stays `candidate_not_adopted`.
* External dataset search is frozen; P3.4 stays blocked until the owner supplies permission or a source.
* P3.5 = integration and acceptance only, until the owner defines it.
* Synthetic data are never described as real-world validation.
* Figures are not re-rendered without an owner decision.
* Deployment work is preparation only. No VM, domain, DNS, tunnel, AWS resource, `terraform apply` or
  ECR push without the owner's explicit approval. Status labels: PREPARED AND TESTED LOCALLY, READY FOR
  OWNER CONFIGURATION, BLOCKED BY OWNER INPUT, NOT DEPLOYED, LIVE AND VERIFIED (only after a real,
  owner-verified deployment).
* Cloud deployment is PAUSED (2026-12-01) until the owner approves an affordable recurring hosting budget
  and the deployment itself. The E2E runbook stays as written for that day.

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

## Resume here

Open items are only the external blockers in the
[completion report](PROJECT_COMPLETION_REPORT.md#remaining-blockers-exact). Before new work:
check `main` CI is green and re-read the standing decisions above.
