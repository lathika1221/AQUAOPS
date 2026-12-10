# AQUAOPS project completion report

Date: 29 November 2026. Baseline: `main` at `5103f6dd5b8ee6409e656c73cc1c049d69848127`
(PR #10 merged), plus the PRs listed in [Pull requests](#pull-requests).

**What AQUAOPS is and is not.** A weather-aware, physics-constrained research simulator and
monitoring platform for data-centre cooling water. Facility data are **simulated**
(`synthetic = true`); weather is real ERA5 reanalysis. The only real plant measurements are 131
steady-state points from one ~0.2 MWth pilot cooling tower (PSA, P3). Nothing here is a
real-world validation of leak detection, streaming, fault classification or forecasting. At the
original report baseline nothing had been deployed to AWS; on 10 December 2026 the P2 SQS-first
MVP was deployed and accepted ([update below](#update-10-december-2026-p2-sqs-first-mvp-on-aws)).
The platform never controls equipment.

Status categories used below: **COMPLETE AND VERIFIED**, **IMPLEMENTED BUT NOT DEPLOYED**,
**BLOCKED BY EXTERNAL DEPENDENCY**, **DEFERRED BY OWNER**, **NOT STARTED**, **NOT APPLICABLE**.

## Summary

| Phase | Status | Key evidence |
|---|---|---|
| P0 simulator and evaluation | COMPLETE AND VERIFIED | Merged-main `experiment` run [46292961766](https://github.com/lathika1221/AQUAOPS/actions/runs/46292961766): gate PASS, 18/18 CSV tables byte-identical; local run: PASS (strict) including figure pixels |
| P0 reproducibility gate (PR #10) | COMPLETE AND VERIFIED | Merged at `5103f6d`; negative controls in the same run rejected altered tables |
| P1 real-time platform (local) | COMPLETE AND VERIFIED (local, simulated data) | `p1-ci` [46292949305](https://github.com/lathika1221/AQUAOPS/actions/runs/46292949305); local smoke, 15 integration tests, full replay, failure injection |
| P1 local demonstration (1 Dec 2026) | COMPLETE AND VERIFIED (local Docker, simulated data) | [`docs/LOCAL_DEMO_RUNBOOK.md`](LOCAL_DEMO_RUNBOOK.md); evidence in [`reports/local-demo/`](../reports/local-demo/README.md) |
| P1 public cloud deployment (E2E Networks) | **CLOUD DEPLOYMENT PAUSED**; NOT DEPLOYED | No hosting budget; [`docs/P1_E2E_DEPLOYMENT.md`](P1_E2E_DEPLOYMENT.md) kept for later |
| P2 AWS-native platform | IMPLEMENTED BUT NOT DEPLOYED (except the SQS-first MVP, next row) | `p2-ci` [46292949259](https://github.com/lathika1221/AQUAOPS/actions/runs/46292949259); local 38 tests, Terraform validate/test/plan offline |
| P2 SQS-first MVP on AWS (10 Dec 2026) | **DEPLOYED AND ACCEPTED · IDLE** (polling Disabled) | 42 resources; mandatory acceptance passed; [update below](#update-10-december-2026-p2-sqs-first-mvp-on-aws) |
| P2 deployment of the rest (Kinesis path, Glue, EMR, Aurora, DMS, Redshift) | NOT DEPLOYED | Was blocked by the missing account until 3 Dec 2026; now needs owner approval per stage, and a Lambda concurrency quota for the Kinesis consumers |
| P3.1 PSA dataset acquisition and audit | COMPLETE AND VERIFIED | PR #5; outputs regenerate byte for byte |
| P3.2 benchmark of unchanged P0 tower physics | COMPLETE AND VERIFIED | PR #6; outputs regenerate byte for byte |
| P3.3 f_evap calibration | COMPLETE AND VERIFIED as a candidate; **`candidate_not_adopted`** | PR #7, #8, #9; guard tests in PR #11 |
| P3.4 second independent measurement source | **DEFERRED BY OWNER; not a deployment gate** | No qualifying free, openly licensed direct-download source found; no dataset acquired; no outreach or paid access authorised |
| P3.5 | Scope undefined by the owner; integration and acceptance scope proposed and implemented (below). No new scientific feature: NOT STARTED and not proposed | PR #11, this report |
| Automated equipment control | NOT APPLICABLE (excluded by design) | Advisory-only CHECK constraints; human-only action triggers |
| MWAA | NOT APPLICABLE (excluded by the owner) | Airflow runs locally and in Docker Compose |

## CI on merged main (`5103f6d`)

| Workflow | Run | Result |
|---|---|---|
| tests | [46292949272](https://github.com/lathika1221/AQUAOPS/actions/runs/46292949272) | success: 317 passed, 29 skipped |
| p1-ci | [46292949305](https://github.com/lathika1221/AQUAOPS/actions/runs/46292949305) | success: unit + batch/stream equivalence (with model refit check), integration (Redpanda + TimescaleDB), Docker Compose smoke |
| p2-ci | [46292949259](https://github.com/lathika1221/AQUAOPS/actions/runs/46292949259) | success: P2 tests, Airflow DAG tests, Terraform fmt/validate/test/offline plan, 11-step local pipeline |
| experiment (`quick=false`, manual) | [46292961766](https://github.com/lathika1221/AQUAOPS/actions/runs/46292961766) | success, details below |

Skipped tests are expected: integration suites skip without services, P2 suites skip
without their dependencies (they run in `p2-ci`), and 4 cloud tests are opt-in only.

## P0: simulator and evaluation

**Final merged-main run.** Workflow `experiment`, run
[46292961766](https://github.com/lathika1221/AQUAOPS/actions/runs/46292961766), dispatched on
`main` at `5103f6dd5b8ee6409e656c73cc1c049d69848127`, 2026-11-29 18:02 to 18:08 UTC, on an
Intel Xeon 6973P-C runner with Python 3.12, numpy 2.5.3, pandas 3.0.5, matplotlib 3.11.2.

* Gate result: **PASS under the documented platform contract**. 18/18 CSV tables
  byte-identical, 38 outputs checked (13 compressed/metadata outputs checked, 2 matched with
  their documented volatile fields, 0 tables needed the CPU tolerance).
* The 5 figures were accepted as **structure-only**: valid, fully decoded PNGs whose pixels were
  not compared, because the runner's Matplotlib configuration positively differs from the
  baseline that rendered the committed figures (cloud container rc: Inter font, no hinting,
  200 dpi). This is the documented rule, not a relaxed pass.
* Negative controls in the same run: the gate **failed** on a deliberately altered
  `reports/minimum_detectable_leak.csv` (`mdl_point_lph`) and `reports/climate_comparison.csv`
  (`mean_coc`).
* Artifact: `aquaops-p0-results`, id 15323097320, 25,057,667 bytes,
  digest `sha256:715b6c0763f8365d750fba4b381c4f8c9409ea3d82f7ead5ee896fa5673c3f23`,
  expires 2027-02-27.

**Independent local run (this audit).** `python experiments/run_p0.py --config experiments/p0.yaml`
in the cloud container (Python 3.13.18, numpy 2.5.3 from `requirements-dev.txt`), 457 s.
All 18 CSV tables and all 5 PNG figures were byte-identical to the committed files;
`RESULTS.md` and `run_metadata.json` differed only in git commit and runtime. The merged gate
reported **`PASS (strict)`** on these outputs (25 identical, 13 checked, pixel comparison on).
The P0 code at `5103f6d` is identical to the code that produced this run (PR #10 changed only
the gate, its contract, tests, the workflow and docs).

**Audit findings.**

| Item | Finding | Action |
|---|---|---|
| Configuration integrity | `experiments/p0.yaml` sha256 `cc632b3e2ef0d2c2c367e88de63b8b33cbebf365b4b4de5f8787114bfd10eb49`, seed 20261130, recorded in `run_metadata.json`, every model and the P3.3 candidate; nothing failed if it changed | Pinned in `tests/test_p0_inputs_integrity.py` (PR #11) |
| Weather cache provenance | `.meta.json` files are complete (ERA5 pinned, coordinates, request, retrieval time, 26,304 rows, 0 missing) but the CSV contents had no checksum, and `fetch-weather` rewrites them on pushes touching `src/weather/**` or `p0.yaml` | `data/raw/weather/SHA256SUMS` + provenance-vs-config checks (PR #11) |
| Seed handling and splits | Single seed; time-based splits 2022/2023/2024, non-overlapping | Asserted in PR #11 |
| Outputs and schemas | 18 tables, 5 figures, `RESULTS.md`, `run_metadata.json`, 12 git-ignored `.csv.gz` | Enforced by the PR #10 gate |
| Detection, forecasting, leak, water balance | Covered by the P0 unit tests (`test_detection`, `test_forecasting`, `test_water_balance`, `test_energy_balance`, `test_faults`, `test_units_properties`, `test_pipeline_reproducibility`); no defect found | None |

No P0 code, configuration, seed, parameter or committed result was changed.

## P1: real-time operations platform (local, simulated data)

Local runs in this audit (Docker 29.9.3, Redpanda v25.3.18, TimescaleDB 2.30.2-pg17):

| Check | Command | Result |
|---|---|---|
| Compose smoke | `scripts/demo.sh --smoke` | 744/744 scores stored; dashboard healthy; replaying the same month again leaves 744 telemetry rows (idempotent sink) |
| Integration tests | `AQUAOPS_INTEGRATION=1 python -m pytest -q tests/integration` | 15 passed (DLQ, duplicates, offsets after DB commit, crash before/after commit, DB loss, late events, restart, least privilege) |
| Full replay | `scripts/demo.sh --fast` | 105,408 events sent, 0 delivery failures; 105,408 telemetry rows and scores persisted; 465 incidents |
| Batch vs stream | `make evaluate` | all 12 streams complete; max score difference 4.24e-12; 0 alarm mismatches; outputs in `reports/p1/` regenerated byte for byte |
| Fault replay | same | 91 of 102 injected faults detected by P1 versus 92 by P0 batch (synthetic faults) |
| Failure injection | `make failure-injection` | all 7 checks passed: one row and one score per event, detector state advanced once per event, stored scores equal P0 batch on 12/12 streams, no restart artefacts, every injected bad message reached the DLQ (622), no duplicate incidents |

Airflow is not part of P1; it is used in P2. Known weakness carried from P1: meter-drift
classification is weak (3 of 18). Throughput figures are sandbox numbers, not capacity claims.

## P2: AWS-native platform

**IMPLEMENTED BUT NOT DEPLOYED.** Local runs in this audit:

| Check | Result |
|---|---|
| `python -m pytest -q tests/p2` (Java 17, PostgreSQL 16 logical, Moto) | 38 passed, 5 skipped (1 Airflow, 4 opt-in cloud) |
| `terraform fmt -check -recursive infra/terraform` | pass |
| `terraform validate` on `envs/dev` and `account` (aws provider 6.74.0) | pass |
| `terraform test` in `modules/iam_trust_check` | 18 passed, 0 failed |
| Offline plans against Moto (`scripts/p2_tf_plan_offline.sh`) | account: 4 creates; account adopting existing roles: 4 imports, 2 updates; dev defaults 81; dev all flags 104; DMS-on with roles absent fails; DMS-on with an unrestricted trust policy fails. Summaries identical to `reports/p2/terraform/` |

CI (`p2-ci`) also ran the Airflow DAG tests (5 passed) and the 11-step local pipeline (every
step passed). Per-service status: [`docs/p2/STATUS.md`](p2/STATUS.md).

**Never exercised (need AWS):** the Iceberg write path, Glue Data Quality evaluation, DMS
itself, Redshift Spectrum, every IAM policy at runtime, CloudWatch alarms, SNS, the Budget,
the EMR Serverless image build (its base registry was blocked) and the teardown script
(syntax-checked only).

### AWS deployment checklist (P2)

Nothing below may start until the project owner approves each item in writing.

1. **Account**: a dedicated AWS account id (sandbox, not shared production). Put it in
   `allowed_account_ids`; Terraform and `scripts/p2_teardown.sh` refuse any other account.
2. **Region**: proposed `us-east-1`; confirm.
3. **Credentials**: short-lived credentials for a named deployer role, supplied through the
   environment or SSO, never committed. Confirm `aws sts get-caller-identity` shows the approved account.
4. **Budget**: an explicit limit. Estimate in [`docs/p2/COST.md`](p2/COST.md): about $2.11 per
   test run; $12.21 per month idle with default flags, $50.90 with every flag on; Free Tier not assumed.
   Set `monthly_budget_usd` and `alert_emails`.
5. **Resource scope**: the plan summaries in `reports/p2/terraform/` (81 resources with defaults,
   104 with Aurora, DMS and Redshift on; account stack 4). Decide which flags are on.
6. **State**: create the S3 state bucket and copy `backend.tf.example` (in `envs/dev` and `account`) to `backend.tf` per
   [`docs/p2/TERRAFORM_STATE.md`](p2/TERRAFORM_STATE.md). Apply `infra/terraform/account` first
   (or adopt existing DMS roles), then `envs/dev`.
7. **Images**: build and push the Lambda and EMR images to ECR (`scripts/p2_build_image.sh lambda|emr --push <repo>`);
   the EMR image has never been built.
8. **Test window**: run `AQUAOPS_CLOUD_TESTS=1 AQUAOPS_CLOUD_ACCOUNT=<id> python -m pytest tests/p2/cloud`.
9. **Teardown boundary**: `scripts/p2_teardown.sh --account <id> --region <region>` review read,
   then `--apply-reviewed <dir> --yes` (staged plan: [P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md));
   check the leftover listing and Cost Explorer two days later ([`docs/p2/TEARDOWN.md`](p2/TEARDOWN.md)).
   The account-level DMS roles are outside the environment teardown by design.

### Update 10 December 2026: P2 SQS-first MVP on AWS

**DEPLOYED AND ACCEPTED · IDLE.** Only the SQS-first MVP ([`docs/P2_SQS_MVP.md`](P2_SQS_MVP.md)) is
on AWS (account ending 5839, ap-southeast-2), deployed in owner-approved steps from 3 to 9 December
2026. Evidence: the owner's 10 December 2026 mandatory acceptance report (git-ignored
`.p2/acceptance/`), summarised in
[`docs/P2_SQS_MVP.md` section 8](P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026).

| Item | Result |
|---|---|
| Terraform | 42 managed resources (state serial 9) |
| Lambda `aquaops-dev-sqs-stream-processor` | Active on `sha256:5e365946bb76467a3c61ebd57a607e22197a8a75985ac284bb65c976e77be428` |
| SQS polling | event source mapping **Disabled** after the run (saved plan, only `enabled` true to false) |
| Queues | telemetry FIFO and DLQ both 0 visible, 0 in flight, 0 delayed |
| Acceptance event | `65486403022ef93fb5ec25d5f702a918`, 2024-01-01T01:00Z (chosen with owner approval because event ids ignore the replay id and the 00:00Z event `61a59a5b0244423d18fc0ed7fe84fef1` was already applied by the smoke test) |
| Original | offered 1, delivered 1, 0 permanent failures; scored once; ledger item added; checkpoint `events_applied` 1 to 2 |
| Duplicate (6.5 min later) | same event id, delivered; recorded as DQ `duplicate` / `event_id_already_processed`; no second score; ledger and checkpoint unchanged |
| Lambda | 2 invocations, 0 errors, 0 throttles; alarms OK |
| Detector output | `warming_up` / `partial_warmup` (warm-up not complete): anomaly detection on AWS **not** verified |
| Teardown | review passed (42 to destroy, none foreign); **not applied** |

Open: root user security NOT VERIFIED (owner-deferred); actual spend not measured (no Cost
Explorer API call); everything else in P2 not deployed.

## P3: external measurements

| Sub-phase | Evidence | Limits |
|---|---|---|
| P3.1 | Zenodo 10.5281/zenodo.10806201 v1.0.0, CC BY 4.0, MD5 `ac94e0076a9217b58e032a2545bf9fc4`; SHA-256 manifest checked before every read; `scripts/audit_wct_psa.py` regenerated `reports/p3/` with no diff in this audit | One pilot tower, steady-state, no timestamps; 147 distinct rows; derived load 48 to 206 kW versus published 27 to 207 kW unresolved |
| P3.2 | 131 distinct Exp2 + Exp3 points; unchanged P0: outlet temperature bias -11.48 K (MAE 11.53 K), range bias -0.86 K; regenerated with no diff | Tests tower relations only; P0's fixed 4 K approach does not fit this tower |
| P3.3 | `f_evap_ref` 0.9122 (95 % CI 0.9075 to 0.9232), slope 0.00924/K (0.00837 to 0.01088) fitted on 92 Exp2 rated-flow rows; Exp3 hold-out (17) evaporation MAE 24.40 to 4.59 kg/h; regenerated with no diff | **`candidate_not_adopted`**; meter gain/offset is the dominant uncertainty; P0 clip 0.95 binds above about 29 C; `experiments/p0.yaml` unchanged |
| P3.4 | 10 December 2026 acquisition screen; no qualifying direct-download source; none acquired | Deferred by owner; not a deployment gate |
| P3.5 | Integration and acceptance scope implemented (below) | No new scientific feature |

The P3 regression tests (`tests/test_p3_*.py`) pass in CI; numerically fragile bootstrap
outputs are checked by invariants with documented tolerances (PRs #8 and #9).

### P3.4 deferred by owner (10 December 2026)

The 10 December acquisition review found no qualifying second independent dataset that is openly
licensed and directly downloadable without access requests or payment. The nearest candidates are
documented in [`docs/p3/P3_4_DATA_ACQUISITION.md`](p3/P3_4_DATA_ACQUISITION.md): NREL/GSA and TUM
require requests; IEEE DataPort CH3 is subscription-only and thermal-only; Head Baloki is summary-only;
the PSA combined-cooling data are not independent. No second dataset was acquired.

Owner disposition: do not send access-request emails, buy a subscription or wait for replies.
P3.4 remains scientifically incomplete but is **deferred and not a deployment prerequisite**.
Reopen only if a suitable openly licensed dataset becomes directly downloadable without permission
or payment. The existing PSA-only validation limits remain unchanged; synthetic facility data are
not a substitute.

### P3.5 scope (proposed and implemented)

The owner has not defined P3.5. Based on the existing objectives (reproducible results,
honest status, no silent adoption of the candidate), P3.5 was scoped as **integration and
acceptance only**:

1. Guards that keep the phase boundaries: P0 inputs pinned, the P3.3 candidate never loaded by
   P0, P1 or P2 code, no secret or state files tracked (`tests/test_p0_inputs_integrity.py`,
   `tests/test_project_boundaries.py`, PR #11).
2. Cross-phase documentation: [`ARCHITECTURE_AND_DATA_FLOW.md`](ARCHITECTURE_AND_DATA_FLOW.md),
   [`PROJECT_RUNBOOK.md`](PROJECT_RUNBOOK.md), [`ACCEPTANCE_CHECKLIST.md`](ACCEPTANCE_CHECKLIST.md),
   this report and [`PROJECT_LEDGER.md`](PROJECT_LEDGER.md).

Not proposed: adopting the candidate, changing the P0 approach model, or any new external
validation. Each would need an owner decision.

## Phase 5: integration audit

| Area | Finding |
|---|---|
| Module interfaces | P1/P2 import P0 only through `src/aquaops_stream/p0.py`; P2 reuses the P1 contract and `Processor`; P3 reads P0 read-only. No duplication found |
| Configuration | One P0 config, pinned; P1/P2 settings via environment with documented defaults |
| Dependencies | `requirements-dev.txt`, `-p1`, `-p2`, `-lambda`, `-emr` pinned; Airflow installed with its official constraints. `requirements.txt` (used by the `experiment` workflow) has lower bounds only; no output difference was observed across the Python and numpy versions tried, and the gate would catch one |
| Environment | Java 17 required for P2 Spark (Java 21 fails in the Arrow path, seen in this audit); recorded in the runbook |
| Error handling and observability | DLQ, checkpoints, health tables, failure injection (P1); Lambda on-failure destination, reconciliation, dbt tests (P2) |
| Security and secrets | No secrets tracked (checked by test); local and CI passwords are throwaway; AWS passwords managed by Secrets Manager; account allow-list |
| Docker Compose | P1 stack verified locally and in CI; P2 Compose run in CI history (`reports/p2/airflow_compose/`) |
| CI | All 4 workflows green on merged main |
| Documentation | Stale counts fixed: `docs/p2/STATUS.md` and `docs/p2/TESTING.md` said 16 trust-check cases; there are 18. Older dated test counts in `docs/p1/TESTING.md` and `docs/p2/TESTING.md` are historical and left as dated |
| Misleading claims | README and `docs/p2/STATUS.md` distinguish the deployed SQS-first MVP from the remaining P2 services; P3 docs state the PSA tower is not a data-centre validation |
| Minor | `scripts/p2_tf_plan_offline.sh` names the total of planned actions `resources_to_change`; the `actions` field beside it gives the true split. Left unchanged to keep the committed summaries stable |

## Pull requests

| PR | Content | Merge commit |
|---|---|---|
| #10 | P0 reproducibility gate (other thread) | `5103f6d` |
| #11 | P0 input integrity and cross-phase boundary tests | `696cc86` |
| #12 | Completion report, runbook, architecture, acceptance checklist, ledger, P3.4 record | see [ledger](PROJECT_LEDGER.md) |

## Remaining deployment dependencies and research limitations

1. **AWS deployment (P2)**: as of 10 December 2026 the SQS-first MVP is deployed, accepted and
   idle ([update](#update-10-december-2026-p2-sqs-first-mvp-on-aws)). The rest of P2 (Kinesis path,
   Glue, EMR Serverless, Aurora, DMS, Redshift) needs a separate owner approval per stage and is
   not deployed. Root user security of the account is not verified (owner-deferred).
2. **P3.4 research limitation**: deferred by owner, not a deployment blocker. The second independent
   real-world dataset remains unacquired, so the scientific validation limitation must remain explicit.
3. **P3.5 scientific scope**: undefined; only integration and acceptance work was done.
4. **Figure pixels on GitHub runners**: compared only in the baseline environment. Re-rendering
   the committed figures under a repository-stored Matplotlib rc is an open owner decision.
