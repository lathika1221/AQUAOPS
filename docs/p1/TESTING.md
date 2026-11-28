# Testing P1

| layer | location | needs | command |
|---|---|---|---|
| P0 tests (unchanged) | `tests/test_*.py` | nothing | `python -m pytest -q tests/test_*.py` |
| P1 unit tests | `tests/unit/` | nothing | `python -m pytest -q tests/unit` |
| real-data batch/stream equivalence | `tests/unit/test_p1_equivalence_real_data.py` | processed datasets (`make data`) | included in the line above; skipped without data |
| integration | `tests/integration/` | Redpanda + TimescaleDB (`docker compose up -d --wait redpanda timescaledb`), `.env` | `make test-integration` |
| docker-level failure injection | `scripts/failure_injection.py` | full compose stack; **resets volumes** | `make failure-injection` |
| benchmark | `benchmarks/run_benchmark.py` | full compose stack; **resets volumes** | `make benchmark` |
| compose smoke test | `scripts/demo.sh --smoke` | Docker | `scripts/demo.sh --smoke` |

`python -m pytest -q` from the repository root runs P0 tests, P1 unit tests and (if datasets
exist) the real-data equivalence tests; integration tests skip unless `AQUAOPS_INTEGRATION=1`.
Integration tests create a uniquely named database (migrated from scratch) and unique topic
names per test, and drop the database afterwards.

## What is covered

* **Event schema**: every rejection reason, deterministic ids, unknown-field stripping, JSON Schema.
* **Event ordering / replay**: time-ordered interleaving that keeps per-stream order; labels and
  plant truth never mapped; seeded injector reproducibility.
* **Streaming features and detector equivalence**: synthetic series (with an injected step) and all
  12 real 2024 streams, with state serialised and restored mid-stream; warm-up reporting;
  causality (changing future inputs never changes past scores); gaps; late arrivals; refusal of a
  checkpoint from another model; model-file tamper detection.
* **Checkpoint / recovery and idempotency**: processor state untouched by a failed transaction,
  identical output on redelivery, restart from a checkpoint equals a single pass, duplicates
  within and across batches.
* **DLQ**: malformed JSON, missing measurement, invalid timestamp, key mismatch; poison messages
  do not block a partition.
* **Incidents**: classification rules, lifecycle (open → cleared after quiet hours), deterministic
  ids, state round-trip mid-incident, thermal violations, advisory-only recommendations.
* **Repository**: idempotent batch writes, optimistic-concurrency rejection rolls back the whole
  batch (including two consumers writing late-only batches from the same checkpoint), non-advisory
  recommendations refused by the database, human acknowledgement never overwritten by reprocessing, least-privilege roles.
* **Integration (real services)**: end-to-end DLQ and duplicate replay, offsets committed only
  after DB commit, crash after DB commit / before offset commit, crash before DB commit, temporary
  DB connection loss, DB unavailable (no offsets committed), out-of-order and late events, graceful
  consumer restart, replay CLI with real P0 data equal to the batch detector.
* **Dashboard data access**: overview KPIs, time series with modelled evaporation, scores,
  incidents and detail, acknowledgement, pipeline summary.

## Last local results (2026-11-28, this sandbox)

* `python -m pytest -q`: 108 passed, 1 skipped (36 P0 tests, 60 P1 unit tests, 12 real-data
  equivalence tests; the integration package is skipped without `AQUAOPS_INTEGRATION=1`).
* `AQUAOPS_INTEGRATION=1 python -m pytest -q tests/integration`: 15 passed (real Redpanda v25.3.18
  and TimescaleDB 2.30.2 containers).
* Docker-level failure injection: all checks passed ([FAILURE_INJECTION.md](FAILURE_INJECTION.md)).
* CI: `.github/workflows/p1-ci.yml` (fast job, integration job with a TimescaleDB service
  container and Redpanda started as a step, compose smoke job) and the existing `tests` workflow.
