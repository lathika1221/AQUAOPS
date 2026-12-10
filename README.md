# AQUAOPS

Weather-aware, physics-constrained cooling-water monitoring for AI data centres.
P0 is a research simulator and evaluation: anomaly detection, minimum detectable
leak size and water-consumption forecasting across three climates (Phoenix, Dublin,
Chennai) and two cooling modes (water-cooled chiller with tower; warm-water
direct-to-chip without chiller).

**Facility data are synthetic (`synthetic=true`). Weather is real hourly Open-Meteo
reanalysis.** Nothing here is a real-world validation.

P1 adds a real-time operations platform on top of P0: a deterministic replay producer,
Redpanda (Kafka API), a stateful streaming version of the P0 physics detector, TimescaleDB,
incident management and a Streamlit dashboard. It monitors and advises only; it never
controls cooling equipment. See [P1: real-time operations platform](#p1-real-time-operations-platform).

P2 adds an AWS-native data platform design (Kinesis, Lambda, DynamoDB, S3 lake, Glue,
EMR Serverless, Aurora PostgreSQL, DMS, Redshift Serverless with dbt, Airflow, Terraform).
**Only its SQS-first MVP is deployed to AWS** (SQS FIFO, one Lambda, DynamoDB, S3, alarms;
accepted on 10 December 2026 and left idle). The rest of P2 ran against local stand-ins only. See
[P2: AWS data platform](#p2-aws-data-platform).

## AWS SQS-first MVP (10 December 2026)

**DEPLOYED AND ACCEPTED · IDLE.** With the owner's approval, the P2 SQS-first MVP
([`docs/P2_SQS_MVP.md`](docs/P2_SQS_MVP.md)) runs in ap-southeast-2: **42** Terraform-managed
resources; Lambda `aquaops-dev-sqs-stream-processor` **Active** on image digest
`sha256:5e365946bb76467a3c61ebd57a607e22197a8a75985ac284bb65c976e77be428`; SQS polling **Disabled**;
the telemetry queue and DLQ **empty**. The mandatory acceptance run on 10 December 2026 passed: two
successful invocations, zero errors, and a duplicate delivery recorded as a data-quality duplicate
with no second score (idempotency verified). The teardown review passed and was **not** applied.

The acceptance event is the 2024-01-01T**01:00Z** event (`65486403022ef93fb5ec25d5f702a918`), not
00:00Z: event ids do not depend on the replay id, and the 00:00Z event had already been applied by
the earlier smoke test. Its score record is `warming_up` / `partial_warmup` (detector warm-up not
complete), so anomaly detection on AWS is **not** verified. Details:
[`docs/P2_SQS_MVP.md` section 8](docs/P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026).

This is **not** the whole P2 platform: Kinesis, Glue, EMR Serverless, Aurora, DMS, Redshift and
Airflow are not deployed. The P1 public demo is still not hosted (below).

## Deployment and demonstration status (updated 10 December 2026)

**CLOUD DEPLOYMENT PAUSED** for the P1 public demo. The owner has no budget for recurring hosting, so
no VM, domain or tunnel exists and none will be created until the owner approves an affordable budget.
Update 10 December 2026: the only AWS resources are the P2 SQS-first MVP described
[above](#aws-sqs-first-mvp-10-december-2026).

| Category | Status |
|---|---|
| Engineering implementation | **Completed** for P0, P1 and the P1 read-only public stack; P2 implemented against local stand-ins |
| Local testing | **Completed** on 1 December 2026: unit, integration (local Redpanda + TimescaleDB), compose smoke, public-stack smoke, full 105,408-event initialization, failure injection |
| Local demonstration | **Ready**: [`docs/LOCAL_DEMO_RUNBOOK.md`](docs/LOCAL_DEMO_RUNBOOK.md); evidence (LOCAL VALIDATION / SYNTHETIC DATA) in [`reports/local-demo/`](reports/local-demo/README.md) |
| Cloud deployment | **Prepared but paused**: [`docs/P1_E2E_DEPLOYMENT.md`](docs/P1_E2E_DEPLOYMENT.md) (E2E Networks, Chennai), [`docs/P1_PUBLIC_DEPLOYMENT.md`](docs/P1_PUBLIC_DEPLOYMENT.md), [`docs/P2_AWS_DEPLOYMENT_STAGES.md`](docs/P2_AWS_DEPLOYMENT_STAGES.md) |
| Cloud deployment performed | **P2 SQS-first MVP: deployed and accepted** (10 December 2026). **P1 public demo: not hosted**; its VM, hostname and tunnel are still owner inputs. Other P2 stages are not deployed. |

## Project status (updated 10 December 2026)

| Phase | Status | Evidence |
|---|---|---|
| P0 simulator and evaluation | Completed and verified | PR #1; `reports/RESULTS.md`; PR #10 gate; `experiment` run 46292961766 on merged main: PASS, 18/18 tables byte-identical |
| P1 real-time operations platform | Completed and verified | PRs #2 and #3; integration tests against Redpanda and TimescaleDB in CI |
| P1 public read-only demo deployment | PREPARED AND TESTED LOCALLY · **CLOUD DEPLOYMENT PAUSED** (no hosting budget) · **NOT DEPLOYED** (no VM, domain or tunnel exists). Runs locally: [`docs/LOCAL_DEMO_RUNBOOK.md`](docs/LOCAL_DEMO_RUNBOOK.md) | [`docs/P1_PUBLIC_DEPLOYMENT.md`](docs/P1_PUBLIC_DEPLOYMENT.md), [`deploy/p1/`](deploy/p1/) |
| P2 AWS data platform | Implemented and tested locally; **only the SQS-first MVP is deployed** (row below) | PR #4; [`docs/p2/STATUS.md`](docs/p2/STATUS.md) |
| P2 SQS-first AWS MVP | **DEPLOYED AND ACCEPTED · IDLE** (10 December 2026): 42 resources, Lambda Active on the approved digest, polling Disabled, queues empty, idempotency verified, teardown reviewed and not applied | PRs #19 to #22; [`docs/P2_SQS_MVP.md`](docs/P2_SQS_MVP.md#8-deployment-and-acceptance-on-aws-december-2026) |
| P2 staged AWS deployment (Kinesis path, Glue, EMR, Aurora, DMS, Redshift) | PREPARED AND TESTED LOCALLY · **NOT DEPLOYED** | [`docs/P2_AWS_DEPLOYMENT_STAGES.md`](docs/P2_AWS_DEPLOYMENT_STAGES.md) (stages 0–5, per-stage plans and costs); overview: [`docs/DEPLOYMENT_MASTER_PLAN.md`](docs/DEPLOYMENT_MASTER_PLAN.md), [`docs/DEPLOYMENT_COST_MODEL.md`](docs/DEPLOYMENT_COST_MODEL.md), [`docs/DEPLOYMENT_ACCEPTANCE_CHECKLIST.md`](docs/DEPLOYMENT_ACCEPTANCE_CHECKLIST.md) |
| P3.1 PSA dataset acquisition and audit | Completed and verified | PR #5 |
| P3.2 benchmark of unchanged P0 tower physics | Completed and verified | PR #6 |
| P3.3 evaporative-fraction calibration | Completed; **candidate only, not adopted** | PR #7; `reports/p3/wct_psa_fevap_candidate_params.yaml` (`status: candidate_not_adopted`); `experiments/p0.yaml` unchanged |
| P3.4 second independent measurement source | **Deferred by owner; not a deployment gate. Scientifically incomplete.** | No qualifying public direct-download dataset was found; see [P3.4 research](docs/p3/P3_4_DATA_ACQUISITION.md) |
| P3.5 | Scientific scope **not defined**; integration and acceptance scope done | [`docs/PROJECT_COMPLETION_REPORT.md`](docs/PROJECT_COMPLETION_REPORT.md#p35-scope-proposed-and-implemented) |

**P3.4 research outcome (10 December 2026).** No qualifying second independent dataset is publicly
available for direct download under an acceptable open licence. NREL/GSA and TUM require access
requests; IEEE DataPort CH3 is subscription-only and thermal-only; Head Baloki is summary-only and
rejected; the PSA combined-cooling set is not independent; Mendeley and AquaSPICE lack the required
measurements. No dataset was acquired.

**Owner disposition (10 December 2026):** do not send access-request emails, pay for a subscription,
or wait for external replies. P3.4 is deferred and is **not a deployment prerequisite**. Reopen it
only if a suitable openly licensed dataset becomes directly downloadable without permission or
payment. P3.4 remains scientifically incomplete; this does not change the limits stated below.

**Scope of external validation.** The only real measurements used are 131 distinct steady-state
points from one ~0.2 MWth pilot wet cooling tower at the Plataforma Solar de Almería (P3.1 to P3.3).
That tower is not a data-centre plant. The data test P0 tower outlet temperature, range and
evaporation only. On it, P0's fixed 4 K approach under-predicts outlet temperature by about 11.5 K.
Nothing has validated P1 streaming, leak detection, minimum detectable leak, fault classification or
forecasting against real data; those results remain on synthetic facility data driven by real weather.
There is no independent second dataset.

**Project-level documents:** [completion report](docs/PROJECT_COMPLETION_REPORT.md) (status per phase, evidence, remaining blockers),
[acceptance checklist](docs/ACCEPTANCE_CHECKLIST.md), [runbook](docs/PROJECT_RUNBOOK.md),
[architecture and data flow](docs/ARCHITECTURE_AND_DATA_FLOW.md), [completion ledger](docs/PROJECT_LEDGER.md).

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                                         # automated tests
PYTHONPATH=src python -m weather.openmeteo --config experiments/p0.yaml   # fetch real weather (needs network)
python experiments/run_p0.py --config experiments/p0.yaml   # full reproducible experiment
python experiments/run_p0.py --config experiments/p0.yaml --quick         # smaller Monte Carlo
```

The weather cache (model pinned to ERA5) is produced by the `fetch-weather` GitHub
Actions workflow, which commits it to `data/raw/weather/` with provenance metadata.

**CI scope:** the `tests` workflow runs pytest only; its end-to-end test uses a small
analytic fixture, not the real weather. The full experiment is run with the command
above, or on GitHub with the manual `experiment` workflow, which uploads `reports/`
and `data/processed/` as an artifact. That workflow is a pass/fail reproducibility gate: it
fails when any output is missing, unexpected or different from the committed version beyond
the documented contract (`docs/P0_REPRODUCIBILITY.md`).

## Layout

| Path | Contents |
|---|---|
| `src/physics/` | units, water properties, energy balance (IT, chiller, warm water, auxiliaries), tower water and solids balance, ledgers |
| `src/weather/` | Open-Meteo fetcher and cache loader, Stull wet-bulb check |
| `src/simulation/` | IT load, ground-truth plant, sensor layer, seeded RNG streams |
| `src/faults/` | labelled fault and normal-event injection |
| `src/detection/` | static threshold, physics residual z-score, Isolation Forest |
| `src/forecasting/` | persistence, physics, physics + residual forecasts |
| `src/evaluation/` | metrics, experiment pipeline, plots, report |
| `experiments/` | `p0.yaml` configuration and `run_p0.py` |
| `data/raw/weather/` | cached Open-Meteo CSV + `.meta.json` provenance |
| `data/processed/` | clean and fault-labelled datasets, event labels, climate comparison |
| `reports/` | `RESULTS.md`, CSV tables, figures |
| `docs/` | `MODEL.md`, `ASSUMPTIONS.md`, `LIMITATIONS.md` |

## Outputs of `run_p0.py`

* `data/processed/clean_<site>_<mode>.csv.gz`, `eval_<site>_<mode>.csv.gz`, `events_<site>_<mode>.csv`
* `reports/climate_comparison.csv`, `detection_by_fault.csv`, `detection_point_metrics.csv`,
  `minimum_detectable_leak.csv`, `detection_probability_by_leak.csv`, `forecast_performance.csv`
* `reports/figures/water_balance_residual_<site>.png`, `detection_probability_vs_leak.png`, `sensitivity_mdl_by_scenario.png`
* `reports/RESULTS.md` (generated from the CSVs) and `reports/run_metadata.json`

## P1: real-time operations platform

```bash
scripts/demo.sh        # one command: Redpanda + TimescaleDB + consumer + dashboard + replay -> http://localhost:8501
```

| | |
|---|---|
| Architecture and delivery semantics | [docs/p1/ARCHITECTURE.md](docs/p1/ARCHITECTURE.md) |
| Event schema v1 | [docs/p1/EVENT_SCHEMA.md](docs/p1/EVENT_SCHEMA.md), [JSON Schema](docs/p1/telemetry_v1.schema.json) |
| Streaming detector, batch-vs-stream equivalence, fault replay | [docs/p1/STREAMING_DETECTOR.md](docs/p1/STREAMING_DETECTOR.md) |
| Database schema, migrations, retention | [docs/p1/DATABASE.md](docs/p1/DATABASE.md) |
| Running, ports, runbook, security | [docs/p1/OPERATIONS.md](docs/p1/OPERATIONS.md) |
| Tests | [docs/p1/TESTING.md](docs/p1/TESTING.md) |
| Failure injection results | [docs/p1/FAILURE_INJECTION.md](docs/p1/FAILURE_INJECTION.md) |
| Benchmark | [docs/p1/BENCHMARK.md](docs/p1/BENCHMARK.md) |
| Known limitations | [docs/p1/LIMITATIONS.md](docs/p1/LIMITATIONS.md) |
| Dashboard screenshots | [docs/p1/screenshots/](docs/p1/screenshots/) |
| Public read-only demo deployment (prepared, not deployed) | [docs/P1_PUBLIC_DEPLOYMENT.md](docs/P1_PUBLIC_DEPLOYMENT.md), [deploy/p1/README.md](deploy/p1/README.md) |

```bash
python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 60   # replay one stream
python -m pytest -q                                                              # P0 + P1 unit tests
make test-integration                                                            # real Redpanda + TimescaleDB
```

P1 code lives in `src/aquaops_stream/` and reuses the P0 packages through `src/aquaops_stream/p0.py`;
nothing from P0 is duplicated or modified.

## P2: AWS data platform

**Status: designed, implemented and tested locally; only the SQS-first MVP is deployed to AWS**
(accepted 10 December 2026, idle with polling Disabled; see
[AWS SQS-first MVP](#aws-sqs-first-mvp-10-december-2026)). The Kinesis path, Glue, EMR Serverless,
Aurora, DMS, Redshift and Airflow have not run on AWS. [`docs/p2/STATUS.md`](docs/p2/STATUS.md) lists,
per service, what runs on AWS, what ran locally and what exists only as Terraform.

| Path | Contents |
|---|---|
| `src/aquaops_aws/` | Kinesis producer, Lambda handlers, DynamoDB state, lake layout, Spark jobs (Glue ETL, CDC apply, EMR backfill), CDC emulator/apply/reconcile, warehouse loader and benchmark, pipeline steps |
| `airflow/dags/` | the pipeline DAG (local and AWS targets) |
| `dbt/aquaops_warehouse/` | staging, intermediate and mart models with tests and freshness |
| `db/aurora/migrations/` | operational schema (advisory-only), audit trail, human-only actions |
| `infra/terraform/` | modules per service, `envs/dev`, and `account` (account-wide DMS roles, separate state); hourly-billed services are off by default |
| `infra/glue/`, `infra/redshift/` | generated catalog tables and DQDL; Spectrum external schemas |
| `docker/lambda.Dockerfile`, `docker/emr.Dockerfile`, `docker/airflow.Dockerfile`, `compose.p2.yaml` | images and the local Airflow stack |
| `docs/p2/` | STATUS, ARCHITECTURE, SPARK, CDC, ORCHESTRATION, COST, TEARDOWN, TESTING, TERRAFORM_STATE |
| `reports/p2/` | local run reports, Terraform plan summaries, cost estimate |

```bash
pip install -r requirements-p2.txt          # + Java 17; dbt in its own venv: requirements-p2-dbt.txt
make p2-test                                # P2 tests (PostgreSQL 16 with wal_level=logical on :55433)
make p2-compose-test                        # full DAG inside Docker Compose
make p2-tf-validate                         # terraform fmt + validate
python scripts/p2_cost_estimate.py          # estimate from the committed AWS price snapshot
```

Deploying needs explicit approval of the account, region, resource list, the estimate in
[`docs/p2/COST.md`](docs/p2/COST.md) (about $2 per test run; $12 to $51 a month if left
idle, depending on flags; Free Tier not assumed) and the
[teardown plan](docs/p2/TEARDOWN.md).

## P3: external data (one pilot cooling tower; not a data-centre validation)

**P3.1 (data acquisition and audit only; nothing calibrated).** The real, CC BY 4.0
steady-state dataset of the Plataforma Solar de Almería wet cooling tower pilot plant
(Zenodo [10.5281/zenodo.10806201](https://doi.org/10.5281/zenodo.10806201), v1.0.0) is fetched,
checksum-verified and audited for whether it can test P0 tower physics. It describes one
~0.2 MWth pilot tower, not a data centre, and cannot validate P1 streaming, leak detection or
fault classification. See [`docs/p3/EXTERNAL_DATASETS.md`](docs/p3/EXTERNAL_DATASETS.md).

```bash
python scripts/fetch_wct_psa.py      # needs zenodo.org; idempotent, MD5-verified (or run the fetch-wct-psa workflow)
python scripts/audit_wct_psa.py      # offline; regenerates reports/p3/
python scripts/benchmark_wct_psa.py  # P3.2: offline benchmark of unchanged P0 tower physics -> reports/p3/wct_psa_benchmark*.
python scripts/calibrate_wct_psa_fevap.py  # P3.3: fit f_evap level+slope on Exp2, test on Exp3 -> reports/p3/wct_psa_fevap*
python -m pytest -q tests/test_p3_wct_psa.py tests/test_p3_wct_psa_benchmark.py tests/test_p3_wct_psa_fevap_calibration.py
```

**P3.2 (evaluation only, nothing fitted)** compares the unchanged P0 tower relations with the
131 distinct Exp2 + Exp3 points: see [`reports/p3/wct_psa_benchmark.md`](reports/p3/wct_psa_benchmark.md).

**P3.3 (candidate calibration, not adopted)** fits only the P0 evaporative-fraction level and slope on
the 92 Exp2 rated-flow points and reports the Exp3 hold-out against the unchanged-P0 baseline: see
[`reports/p3/wct_psa_fevap_calibration.md`](reports/p3/wct_psa_fevap_calibration.md). The fitted values are in
[`reports/p3/wct_psa_fevap_candidate_params.yaml`](reports/p3/wct_psa_fevap_candidate_params.yaml);
`experiments/p0.yaml` and the P0 defaults are unchanged.
