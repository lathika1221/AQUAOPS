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
**It has not been deployed to AWS**: everything ran against local stand-ins. See
[P2: AWS data platform](#p2-aws-data-platform).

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
and `data/processed/` as an artifact.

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

```bash
python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 60   # replay one stream
python -m pytest -q                                                              # P0 + P1 unit tests
make test-integration                                                            # real Redpanda + TimescaleDB
```

P1 code lives in `src/aquaops_stream/` and reuses the P0 packages through `src/aquaops_stream/p0.py`;
nothing from P0 is duplicated or modified.

## P2: AWS data platform

**Status: designed, implemented and tested locally; not deployed.** No AWS account was
available, so no AWS service has run. [`docs/p2/STATUS.md`](docs/p2/STATUS.md) lists, per
service, what ran locally and what exists only as Terraform.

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

## P3: external data validation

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
