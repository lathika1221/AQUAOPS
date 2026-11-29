# AQUAOPS architecture and data flow (P0 to P3)

This page connects the four phases. Each phase keeps its own detailed design document;
this one says how they fit together, which contracts they share and where each boundary is.

**Data labels.** Facility telemetry is simulated (`synthetic = true`) everywhere in P0, P1
and P2. Weather is real Open-Meteo ERA5 reanalysis. The only real plant measurements are the
P3 PSA pilot cooling-tower points, which test tower relations only. Nothing in the project
controls equipment: every component monitors or advises.

## One picture

```
                         experiments/p0.yaml (pinned, sha256 cc632b3e...)
                                       │
 data/raw/weather/*.csv  ──────────────┤      (ERA5, real; SHA256SUMS + .meta.json provenance)
 (fetch-weather workflow)              ▼
                         ┌─────────────────────────────┐
                         │ P0  src/{physics,weather,   │  run_p0.py ──► reports/*.csv, RESULTS.md,
                         │ simulation,faults,detection,│                figures/*.png, run_metadata.json
                         │ forecasting,evaluation}     │            ──► data/processed/{clean,eval}_*.csv.gz,
                         └──────────────┬──────────────┘                events_*.csv
                                        │ imported only through src/aquaops_stream/p0.py
              ┌─────────────────────────┼──────────────────────────────────────┐
              ▼                         ▼                                      ▼
 ┌───────────────────────────┐ ┌──────────────────────────────────┐ ┌──────────────────────────────┐
 │ P1 local real-time        │ │ P2 AWS-native design             │ │ P3 external measurements     │
 │ replay ─► Redpanda ─►     │ │ replay ─► Kinesis ─► Lambda ─►   │ │ data/raw/external/wct_psa/   │
 │ consumer (stateful P0     │ │ DynamoDB / S3 lake (Glue, EMR)   │ │ (Zenodo, CC BY 4.0, MD5 +    │
 │ detector) ─► TimescaleDB  │ │ ─► Aurora ─DMS─► S3 ─► Redshift  │ │ SHA-256 manifest)            │
 │ ─► Streamlit dashboard    │ │ + dbt; Airflow; Terraform        │ │ audit ─► benchmark (P0 tower │
 │ (docker compose)          │ │ (local stand-ins only; never     │ │ physics unchanged) ─►        │
 │                           │ │ deployed)                        │ │ f_evap candidate (NOT adopted)│
 └───────────────────────────┘ └──────────────────────────────────┘ └──────────────────────────────┘
```

## Shared contracts

| Contract | Defined in | Used by | Guarded by |
|---|---|---|---|
| P0 configuration | `experiments/p0.yaml` | P0 run, P1 models (`model_sha256` chain), P3.2/P3.3 (read-only) | `tests/test_p0_inputs_integrity.py` (pinned sha256 and seed); `config_sha256` in `reports/run_metadata.json`, `models/*.json` and `reports/p3/wct_psa_fevap_candidate_params.yaml` |
| ERA5 weather cache | `data/raw/weather/*.csv` + `.meta.json` | P0 simulation (and so everything downstream) | `data/raw/weather/SHA256SUMS`; provenance-versus-config checks in `tests/test_p0_inputs_integrity.py` |
| P0 output contract | `reports/`, `data/processed/` | P1 replay datasets, P2 fixtures, the `experiment` workflow | The P0 reproducibility gate (PR #10, `scripts/p0_output_gate.py`, `experiments/p0_output_contract.json`) |
| Telemetry event v1 | `src/aquaops_stream/contracts/telemetry.py`, [`docs/p1/telemetry_v1.schema.json`](p1/telemetry_v1.schema.json) | P1 producer, consumer and DLQ; P2 Kinesis producer, Lambda processor, Glue ETL validation (same validator inside `mapInPandas`) | `tests/unit`, `tests/p2`; [`docs/p1/EVENT_SCHEMA.md`](p1/EVENT_SCHEMA.md) |
| Detector model | `models/physics_residual_<site>_<mode>.json` (fit 2022, calibrate 2023) | P1 consumer, P2 Lambda (baked into the image) | `p1-ci` refits and compares parameters at rel 1e-9; checkpoints refuse a different `model_sha256` |
| Operational schema | `db/migrations/V00*.sql` (TimescaleDB), `db/aurora/migrations/A00*.sql` (Aurora) | P1 consumer and dashboard; P2 Aurora, DMS/CDC, dbt | Advisory-only CHECK constraints and human-only action triggers; least-privilege roles tested in `tests/integration` and `tests/p2/test_p2_aurora_cdc.py` |
| External dataset | `data/raw/external/wct_psa/manifest.json` | P3.1 to P3.3 | SHA-256 check before every read; byte-for-byte regeneration tests in `tests/test_p3_*.py` |

## Phase boundaries

* **P0 is the source of truth for the physics.** P1 and P2 import P0 modules only through
  `src/aquaops_stream/p0.py` and never copy or change them. P3 reads P0 relations and the P0
  configuration but writes only to `reports/p3/`.
* **P1 and P2 share one event contract and one detector.** P2 adds no fields to the event
  payload. The streaming detector is the same `Processor` class with a different state store
  (PostgreSQL in P1, DynamoDB in P2).
* **P2 is code and infrastructure definitions, not a deployment.** Every P2 service either ran
  against a local stand-in (Moto, local PySpark, PostgreSQL 16, a DMS-format emulator, Airflow in
  Docker) or exists only as Terraform that validates and plans offline.
  See [`docs/p2/STATUS.md`](p2/STATUS.md).
* **P3 never feeds back into P0 automatically.** The P3.3 calibration is written to a separate
  YAML with `status: candidate_not_adopted`; no code path loads it.

## Data flow per phase

### P0: simulation and evaluation

1. `weather.openmeteo` loads the cached ERA5 hourly series per site (gaps up to 6 h
   interpolated and counted; there are none in the committed cache).
2. `simulation` builds the ground-truth plant (IT load, chiller or warm-water loop, tower
   water and solids balance) and a sensor layer with seeded RNG streams.
3. `faults` injects labelled leaks, sensor faults and normal operating events.
4. `detection` (static threshold, physics residual z-score, Isolation Forest) and
   `forecasting` (persistence, physics, physics + residual) use time-based splits:
   train 2022, validate 2023, test 2024.
5. `evaluation` writes the result tables, figures, `RESULTS.md` and `run_metadata.json`.
   Details: [`docs/MODEL.md`](MODEL.md), [`docs/ASSUMPTIONS.md`](ASSUMPTIONS.md),
   [`docs/LIMITATIONS.md`](LIMITATIONS.md).

### P1: local real-time platform

Replay producer, Redpanda topics (`aquaops.telemetry.raw.v1`, `.dlq.v1`, `aquaops.alerts.v1`),
a consumer that validates, de-duplicates by deterministic `event_id`, scores and writes
everything in one transaction before committing Kafka offsets, TimescaleDB hypertables, and a
read-only Streamlit dashboard. At-least-once delivery with an idempotent sink; not exactly-once
end to end. Details: [`docs/p1/ARCHITECTURE.md`](p1/ARCHITECTURE.md).

### P2: AWS-native platform (defined and tested locally)

Kinesis (key `facility_id|cooling_mode`), two Lambda consumers (raw archiver, stream
processor), DynamoDB hot state, an S3 lake (raw, bronze, quarantine, silver, gold), Glue ETL
and Data Catalog, EMR Serverless backfill and reconciliation, Aurora PostgreSQL with DMS full
load + CDC to S3, Redshift Serverless with dbt marts, an Airflow DAG with 11 steps, and
CloudWatch, SNS and a Budget. Details: [`docs/p2/ARCHITECTURE.md`](p2/ARCHITECTURE.md),
[`docs/p2/CDC.md`](p2/CDC.md), [`docs/p2/SPARK.md`](p2/SPARK.md),
[`docs/p2/ORCHESTRATION.md`](p2/ORCHESTRATION.md).

### P3: external measurements

`scripts/fetch_wct_psa.py` (run in the `fetch-wct-psa` workflow because zenodo.org is
blocked from the build sandbox) downloads and verifies the PSA archive.
`scripts/audit_wct_psa.py` (P3.1), `scripts/benchmark_wct_psa.py` (P3.2) and
`scripts/calibrate_wct_psa_fevap.py` (P3.3) are offline and regenerate `reports/p3/`
byte for byte. Details: [`docs/p3/EXTERNAL_DATASETS.md`](p3/EXTERNAL_DATASETS.md).

## Observability and failure handling

| Layer | Mechanism | Evidence |
|---|---|---|
| P0 run | `run_metadata.json` (git commit, config sha256, seed, library versions, weather provenance) | `reports/run_metadata.json` |
| P1 | `consumer_health`, `pipeline_checkpoints`, `data_quality_events` tables; DLQ topic; dashboard pipeline page | [`docs/p1/FAILURE_INJECTION.md`](p1/FAILURE_INJECTION.md) (broker restart, DB outage, consumer crash before/after commit, malformed events) |
| P2 | DynamoDB `HEALTH#` items, CloudWatch alarms and SNS (defined), Lambda on-failure destination, EMR reconciliation report, CDC reconciliation, dbt tests and freshness | `reports/p2/local_run/*.json` |
| P3 | Manifest checksum check before reading; screening flags per row | `reports/p3/wct_psa_observations_flagged.csv` |

## Security and secrets

* No credentials are committed. `.env` is git-ignored; `.env.example` holds local-only
  placeholders. CI uses throwaway service-container passwords and Moto dummy keys.
* Redshift and Aurora master passwords are managed by AWS Secrets Manager
  (`manage_admin_password` / `manage_master_user_password`), never in Terraform state.
* P1 uses three database roles (owner for migrations, app for DML, reader for the dashboard).
* `allowed_account_ids` in Terraform and the account check in `scripts/p2_teardown.sh`
  refuse to act against an unexpected AWS account.
