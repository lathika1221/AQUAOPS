# Operating the P1 platform locally

Everything here runs on simulated telemetry. The platform monitors and advises; it has no
interface to facility equipment.

## Prerequisites

* Docker Engine with Compose v2, about 4 GB free RAM and 6 GB disk (images ~3 GB).
* Python 3.12 or 3.13 for host-side commands (`pip install -r requirements-dev.txt`).
* The committed ERA5 weather cache in `data/raw/weather/` (part of the repository).

## One command

```bash
scripts/demo.sh            # or: make demo
```

It creates `.env` from `.env.example` if missing, builds the application image, starts Redpanda
and TimescaleDB, runs migrations and creates least-privilege users, regenerates the P0 processed
datasets if absent (P0 code, ~30 s), starts the consumer and the dashboard, and starts a paced
replay of all three sites and both cooling modes (fault-injected 2024 data, 3600x: one simulated
hour per second per stream). Open **http://localhost:8501**.

Variants: `scripts/demo.sh --fast` (unpaced replay of both datasets, ~2-3 minutes to persist all
105,408 events), `scripts/demo.sh --smoke` (CI check), `scripts/demo.sh --down`.

Behind a TLS-intercepting proxy, pass its CA to the image build:
`AQUAOPS_EXTRA_CA=/path/to/ca.pem scripts/demo.sh`.

## Ports (bound to 127.0.0.1)

| port | service |
|---|---|
| 19092 | Redpanda Kafka API (external listener; containers use `redpanda:9092`) |
| 19644 | Redpanda admin API |
| 55432 | TimescaleDB / PostgreSQL (`AQUAOPS_DB_PORT`) |
| 8501 | Streamlit dashboard |

## Step by step (host Python against the compose services)

```bash
cp .env.example .env && set -a && . ./.env && set +a && export PYTHONPATH=src
docker compose up -d --wait redpanda timescaledb
python -m aquaops_stream.storage.migrate --bootstrap-roles
python -m aquaops_stream.replay.datasets prepare          # P0 processed datasets
python -m aquaops_stream.detection.model prepare          # optional: models are committed
python -m aquaops_stream.consumer &                        # streaming consumer
python -m aquaops_stream.replay --site chennai --mode chiller_tower --speed 60
streamlit run dashboard/app.py
```

## Replay CLI

```
python -m aquaops_stream.replay [--site phoenix|dublin|chennai|all] [--mode chiller_tower|warm_water|all]
                                [--dataset clean|fault-injected|both] [--speed SIM_SECONDS_PER_SECOND | 0]
                                [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--replay-id ID] [--max-events N]
                                [--seed N] [--malformed-rate p] [--missing-rate p] [--bad-time-rate p]
                                [--duplicate-rate p] [--late-rate p] [--no-db]
```

Defaults: all sites and modes, fault-injected dataset, the 2024 test year, speed 3600, replay id
derived from the parameters. The injection options are for testing only and use the seeded RNG.
Replaying the same data again is safe: events are recognised as duplicates.

## Offline evaluation and reports

```bash
python -m aquaops_stream.detection.equivalence --restart-every 1000   # batch vs stream, no services needed
python -m aquaops_stream.evaluation.fault_replay                      # after replaying --dataset both
```

## Runbook

| symptom | check | action |
|---|---|---|
| dashboard shows "Database query failed" | `docker compose ps timescaledb` | start the database; the dashboard reconnects |
| consumer restarting | `docker compose logs consumer` | exit status 75 means the database was unreachable after bounded retries; it resumes from the last commit when the DB is back |
| consumer lag growing | Pipeline monitoring view | the consumer is slower than the replay; lower `--speed` or wait |
| DLQ count rising | Pipeline monitoring → data-quality table; `rpk topic consume aquaops.telemetry.dlq.v1` inside the redpanda container | inspect `reason` and `payload`; fix the producer; nothing needs replaying for valid events |
| "models are immutable during a replay" | the model file changed after streams started | start a new evaluation: `docker compose exec timescaledb psql ... -c "DELETE FROM pipeline_checkpoints WHERE pipeline='aquaops-stream-v1'"` and replay again, or keep the old model |
| incident needs closing | Incident centre → Human review | record operator name and note; this changes the record only |

## Security notes

* No secret is committed: `.env` is git-ignored; `.env.example` holds placeholder local values.
  Compose refuses to start TimescaleDB without the owner password.
* Three database identities: owner (migrations), pipeline writer (DML only, no DELETE of
  telemetry, no DDL), dashboard reader (SELECT plus the incident review columns).
* Connection strings in logs are redacted (`postgresql://user:***@host`); the dashboard prints
  only the exception type on database errors.
* Events are parsed with `json.loads` only, size-limited, schema-validated, and unknown fields are
  discarded. No payload content is ever executed, imported or used to build SQL (all SQL is
  parameterised; table and column names are constants).
* All ports are bound to 127.0.0.1. Containers have health checks; the application runs as a
  non-root user in the image.
* `AQUAOPS_FAULT_INJECT` exists only for failure testing and is empty by default; when set, the
  consumer logs a warning at start.
