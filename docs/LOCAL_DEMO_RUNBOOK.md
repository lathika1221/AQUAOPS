# AQUAOPS local demonstration runbook

**LOCAL VALIDATION / SYNTHETIC DATA.** Everything below runs on one machine with Docker. It needs no
cloud account, no paid service, no domain and no VM. Every facility value the dashboard shows is
**simulated** (`synthetic = true`): synthetic cooling plants driven by real ERA5 weather. It is not data
from a real data centre, and AQUAOPS monitors only: it never controls equipment.

Cloud deployment status: **CLOUD DEPLOYMENT PAUSED**. The E2E Networks runbook
([P1_E2E_DEPLOYMENT.md](P1_E2E_DEPLOYMENT.md)) and the generic public deployment design
([P1_PUBLIC_DEPLOYMENT.md](P1_PUBLIC_DEPLOYMENT.md)) are kept for later; nothing has been deployed.

The demo uses the **read-only public stack** from `deploy/p1/` on your own machine: the same images,
database roles and scripts a future public deployment would use, with the dashboard published only on
`127.0.0.1:8502`. A second, developer stack (`compose.yaml`, port 8501, incident review enabled) is
described in [section 15](#15-optional-developer-stack-incident-review-enabled).

Recorded evidence from a run of this runbook: [`reports/local-demo/`](../reports/local-demo/README.md).

## Contents

1. [Prerequisites and versions](#1-prerequisites-and-versions)
2. [Repository checkout](#2-repository-checkout)
3. [Docker setup](#3-docker-setup)
4. [Environment configuration](#4-environment-configuration)
5. [Secret generation](#5-secret-generation)
6. [Build and start](#6-build-and-start)
7. [Database initialization (105,408 events)](#7-database-initialization-105408-events)
8. [Dashboard access and what to show](#8-dashboard-access-and-what-to-show)
9. [Health checks](#9-health-checks)
10. [Read-only database role](#10-read-only-database-role)
11. [Replay idempotency](#11-replay-idempotency)
12. [Restart and recovery](#12-restart-and-recovery)
13. [Backup and restore](#13-backup-and-restore)
14. [Reproduce all evidence with one command](#14-reproduce-all-evidence-with-one-command)
15. [Optional: developer stack](#15-optional-developer-stack-incident-review-enabled)
16. [Shutdown and cleanup](#16-shutdown-and-cleanup)
17. [Troubleshooting](#17-troubleshooting)

## 1. Prerequisites and versions

| Item | Requirement | Validated with (2026-12-01) |
|---|---|---|
| OS | Linux x86-64 (Ubuntu 22.04/24.04 or similar) | Linux 6.18 cloud container, 4 vCPU, 15.7 GiB RAM |
| Docker Engine | 24 or newer, BuildKit enabled | 29.9.3 |
| Docker Compose | v2 plugin (`docker compose`) | v5.7.1 |
| Host tools | `bash`, `git`, `python3` (3.10+), `flock` (util-linux), `sudo`, `curl` | Python 3.13 |
| Resources | 4 CPU and 8 GB RAM recommended (the stack's memory limits add up to about 5.5 GB); 8 GB free disk | peak use far below the limits, see the validation report |
| Network | Docker Hub (or a mirror) and PyPI for the first build only | |

Images used (pinned in the compose files): `timescale/timescaledb:2.30.2-pg17`,
`redpandadata/redpanda:v25.3.18`, and `aquaops-app` built locally from `docker/Dockerfile`
(`python:3.12.12-slim-bookworm`). The `cloudflare/cloudflared` image is only pulled if you enable the
tunnel profile, which this runbook never does.

macOS and Windows (Docker Desktop, WSL 2) should work but were **not validated**; see
[Troubleshooting](#17-troubleshooting) for the data-directory ownership step.

## 2. Repository checkout

```bash
git clone https://github.com/lathika1221/AQUAOPS.git
cd AQUAOPS
git log -1 --format='%H %cd'     # note the commit you are demonstrating
```

The committed ERA5 weather cache (`data/raw/weather/`) and the fitted detector models (`models/`) are part
of the repository, so no data download is needed.

## 3. Docker setup

```bash
docker version --format 'engine {{.Server.Version}}'
docker compose version
docker run --rm hello-world >/dev/null && echo "docker works"
```

If your user is not in the `docker` group, either add it (`sudo usermod -aG docker "$USER"`, then log out
and in) or run the commands below with `sudo -E`. Optionally pre-pull the service images:

```bash
docker pull timescale/timescaledb:2.30.2-pg17
docker pull redpandadata/redpanda:v25.3.18
docker pull python:3.12.12-slim-bookworm
```

## 4. Environment configuration

All local demo state lives in one throwaway directory, outside the repository. The settings file holds
**no passwords**.

```bash
export BASE="$HOME/aquaops-local-demo"           # anything outside the repository
export AQUAOPS_P1_PROJECT=aquaops-local-demo      # Docker Compose project name (also the --confirm word)
export AQUAOPS_P1_ENV_FILE="$BASE/env.public"

mkdir -p "$BASE/data" "$BASE/state"
# database and broker data directories owned by the container users (postgres uid 70, redpanda uid 101)
sudo install -d -m 0700 -o 70 -g 70 "$BASE/data/timescaledb"
sudo install -d -m 0700 -o 101 -g 101 "$BASE/data/redpanda"

sed -e "s#^AQUAOPS_P1_DATA_ROOT=.*#AQUAOPS_P1_DATA_ROOT=$BASE/data#" \
    -e "s#^AQUAOPS_P1_SECRETS_DIR=.*#AQUAOPS_P1_SECRETS_DIR=$BASE/secrets#" \
    -e "s#^AQUAOPS_P1_STATE_DIR=.*#AQUAOPS_P1_STATE_DIR=$BASE/state#" \
    -e "s#^AQUAOPS_UID=.*#AQUAOPS_UID=$(id -u)#" -e "s#^AQUAOPS_GID=.*#AQUAOPS_GID=$(id -g)#" \
    deploy/p1/.env.public.example > "$AQUAOPS_P1_ENV_FILE"

# publish the read-only dashboard on the loopback interface only (127.0.0.1:8502)
export AQUAOPS_P1_EXTRA_COMPOSE="$PWD/deploy/p1/compose.preview.yaml"
```

Keep these four `export` lines in every new terminal you use for the demo. Behind a TLS-intercepting
proxy, also `export AQUAOPS_EXTRA_CA=/path/to/proxy-ca.pem` before building (it is passed to the image
build as a BuildKit secret, never stored in the image).

## 5. Secret generation

```bash
deploy/p1/scripts/gen-secrets.sh
ls -l "$BASE/secrets"
```

This writes three random 48-hex-character database passwords (`db_owner_password`, `db_app_password`,
`db_public_password`) as Docker secret files in `$BASE/secrets` (directory mode 0700), and an **empty**
`cloudflare_tunnel_token` placeholder that stays empty for a local demo. Existing files are never
overwritten. Do not print, commit or share these files; no command in this runbook prints them.

## 6. Build and start

```bash
deploy/p1/scripts/p1.sh build      # builds aquaops-app:p1-public from the checked-out commit (first time ~2-5 min)
```

The stack is started by the initialization in the next step. Afterwards, `deploy/p1/scripts/p1.sh up`
starts or restarts it without ever replaying data.

## 7. Database initialization (105,408 events)

```bash
deploy/p1/scripts/init.sh
```

It runs once and in order: TimescaleDB and Redpanda, migrations V001 to V005 with least-privilege login
users (including the public read-only user), the P0-derived datasets (regenerated from the committed
weather cache, about 30 s), the committed detector models, the consumer and the dashboard, then **one**
synthetic replay of 3 sites x 2 cooling modes x 2 datasets (clean and fault-injected) x 8,784 hours of 2024
= **105,408 events**. It waits until all events and scores are stored, checks the dashboard health and the
public role, and writes a report to `$BASE/state/reports/p1-validation-<UTC>.md`.

On the validation machine this took about 2 minutes (replay 13 s, consumer about 85 s). A smaller
one-month initialization (744 events) is `init.sh --smoke`.

Running `init.sh` a second time **skips** the replay because the data are already present. Reseeding
needs `deploy/p1/scripts/init.sh --reset --confirm aquaops-local-demo`.

One-command alternative for steps 4 to 7, plus extra isolation checks:

```bash
AQUAOPS_P1_SMOKE_BASE="$BASE" deploy/p1/scripts/smoke-local.sh --full --keep
```

(Run it on an empty `$BASE`: it creates the directories, settings file and secrets itself. Then add the
preview port with `deploy/p1/scripts/p1.sh up` and the exports from step 4.)

## 8. Dashboard access and what to show

```bash
deploy/p1/scripts/p1.sh up        # with AQUAOPS_P1_EXTRA_COMPOSE set, this adds the loopback preview port
```

Open **<http://127.0.0.1:8502>**. On a remote Linux box, tunnel it: `ssh -L 8502:127.0.0.1:8502 user@box`.

Every page shows two banners: a blue **READ-ONLY PUBLIC DEMONSTRATION** banner and an amber **SIMULATED
FACILITY DATA** banner. The sidebar footer repeats "Simulated facilities only ... no equipment control".

| View | What to point out | Values seen in the recorded run |
|---|---|---|
| Global overview | 3 sites, 12 simulated streams, 30-day water KPIs (withdrawal, net consumption, L per kWh IT), cooling energy proxy (not a PUE) | Sites 3, events processed 105,408, active incidents 1 |
| Site monitoring | Pick site, cooling mode and simulated facility (`sim-<site>-clean` or `sim-<site>-fault_injected`); weather, load, temperatures, water flows and the anomaly score against its calibrated threshold | |
| Cooling intelligence | Water balance: metered makeup against modelled evaporation plus drift plus blowdown; the residual drives leak detection | |
| Incident centre | Incidents by category and severity; each one is advisory, needs human approval, and takes no automated action. In the read-only demo the review form is replaced by a notice | 465 incidents (464 cleared pending review, 1 open) |
| Research and evaluation | P0 evaluation tables from `reports/` (detection, minimum detectable leak, false alarms, forecasting), labelled as simulated | |
| Pipeline monitoring | Published, processed, duplicate and DLQ counts, consumer lag, throughput, DB write failures, consumer restarts, replay runs, end-to-end latency | After the evidence script: 210,816 published, 105,408 processed, 210,816 duplicates, 0 DLQ, lag 0 |

Throughput and latency numbers come from one local machine with an unpaced replay. They are not
capacity figures.

## 9. Health checks

```bash
deploy/p1/scripts/p1.sh status       # containers + health, dashboard health, row counts, published ports
deploy/p1/scripts/p1.sh exposure     # with the preview override: only 127.0.0.1:8502 is published
curl -fsS http://127.0.0.1:8502/_stcore/health && echo " dashboard ok"
docker ps --filter label=com.docker.compose.project=aquaops-local-demo \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

Expected: `timescaledb`, `redpanda`, `consumer` and `dashboard` are `Up ... (healthy)`; `migrate` has
`Exited (0)`; telemetry rows and anomaly scores are both 105,408. TimescaleDB, Redpanda and the consumer
publish no host port and sit on an internal Docker network with no route out.

For the commands in sections 10 to 13, define this shell helper once per terminal:

```bash
dcp() { docker compose --project-name "$AQUAOPS_P1_PROJECT" --project-directory deploy/p1 \
          --env-file "$AQUAOPS_P1_ENV_FILE" -f deploy/p1/compose.public.yaml -f "$AQUAOPS_P1_EXTRA_COMPOSE" "$@"; }
sqlo() { dcp exec -T timescaledb psql -X -qtA -U aquaops_owner -d aquaops -c "$1"; }   # owner, local socket
```

## 10. Read-only database role

The dashboard logs in as `aquaops_public_web`, a member of `aquaops_public_reader`. That role has
`SELECT` on the `aquaops_public` views only: no write privilege anywhere and no access to the base tables.
The login also has `default_transaction_read_only=on` and a 20 s statement timeout.

```bash
# privileges from the catalogue: every INSERT/UPDATE/DELETE/TRUNCATE column is false
sqlo "SELECT c.relname, has_table_privilege('aquaops_public_reader', c.oid, 'SELECT') AS sel,
             has_table_privilege('aquaops_public_reader', c.oid, 'INSERT') AS ins,
             has_table_privilege('aquaops_public_reader', c.oid, 'DELETE') AS del
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'aquaops_public' AND c.relkind = 'v'"
sqlo "SELECT rolname, rolconfig FROM pg_roles WHERE rolname = 'aquaops_public_web'"

# live attempts as the public user over the container's local socket
dcp exec -T timescaledb psql -X -U aquaops_public_web -d aquaops -c "SELECT count(*) FROM telemetry_events"
#   105408
dcp exec -T timescaledb psql -X -U aquaops_public_web -d aquaops -c "DELETE FROM telemetry_events"
#   ERROR:  permission denied for view telemetry_events
dcp exec -T timescaledb psql -X -U aquaops_public_web -d aquaops \
  -c "SET default_transaction_read_only = off; DELETE FROM telemetry_events"
#   ERROR:  permission denied for view telemetry_events      <- refused by the GRANTs, not only the session guard
dcp exec -T timescaledb psql -X -U aquaops_public_web -d aquaops -c "SELECT * FROM public.anomaly_incidents LIMIT 1"
#   ERROR:  permission denied for table anomaly_incidents
```

(The official TimescaleDB image trusts connections on the container's own local socket, so these commands
need no password. Network connections, such as the dashboard's, require the password: `scram-sha-256`.)

In the dashboard, open **Incident centre** and expand an incident: there is no review form, only the
notice that review is disabled in the read-only demonstration. Check 04 of the evidence script repeats
nine write attempts with the dashboard's own password-authenticated connection.

## 11. Replay idempotency

Replaying the full dataset again must not change any stored row. The consumer recognises every event as
already processed (per-stream checkpoints in the same transaction as the rows).

```bash
sqlo "SELECT (SELECT count(*) FROM telemetry_events), (SELECT count(*) FROM anomaly_scores),
             (SELECT count(*) FROM anomaly_incidents)"
dcp --profile init run --rm replay replay --site all --mode all --dataset both --speed 0 --replay-id rerun-1
dcp exec -T redpanda rpk group describe aquaops-stream-v1 | grep TOTAL-LAG     # wait until 0
sqlo "SELECT (SELECT count(*) FROM telemetry_events), (SELECT count(*) FROM anomaly_scores),
             (SELECT count(*) FROM anomaly_incidents)"                          # same three numbers
```

The Pipeline monitoring view then shows the second 105,408 messages as duplicates. The evidence script
(check 05) also compares MD5 fingerprints of the telemetry, score and incident content before and after.

## 12. Restart and recovery

```bash
# a) consumer crash: SIGKILL from the host; Docker restarts it (restart: unless-stopped)
kill -9 "$(docker inspect -f '{{.State.Pid}}' aquaops-local-demo-consumer-1)"
docker inspect -f '{{.RestartCount}} {{.State.Health.Status}}' aquaops-local-demo-consumer-1   # count +1, healthy after ~30 s

# b) database restart while the consumer and dashboard keep running
docker restart aquaops-local-demo-timescaledb-1
deploy/p1/scripts/p1.sh status          # all healthy again; reload the dashboard, it reconnects

# c) whole stack stop and start: never replays
deploy/p1/scripts/p1.sh stop
deploy/p1/scripts/p1.sh up
sqlo "SELECT count(*) FROM replay_runs"  # unchanged by restarts
```

The repository also has a heavier test, `make failure-injection` (`scripts/failure_injection.py`), on
the developer stack: it replays all 105,408 events while it crashes the consumer, kills the producer,
restarts Redpanda and stops the database for 40 s, then checks the result equals a clean single pass. It
**deletes the developer stack's volumes** first.

## 13. Backup and restore

```bash
deploy/p1/scripts/backup.sh
ls -l "$BASE/state/backups"             # aquaops-<UTC>.dump, .dump.sha256, .dump.json (row counts)
DUMP="$(ls "$BASE"/state/backups/aquaops-*.dump | tail -n 1)"
deploy/p1/scripts/restore.sh "$DUMP" --confirm aquaops-local-demo
```

`restore.sh` verifies the checksum, stops the consumer and dashboard, **drops and recreates** the
database, restores it with the TimescaleDB pre/post-restore steps, compares the row counts with the
backup manifest, re-applies migrations and roles (a no-op on the same schema), resets the consumer group
and starts the stack again. `pg_dump` prints a warning about circular foreign keys in TimescaleDB's own
catalogue; it is expected for TimescaleDB and the restore still verifies.

## 14. Reproduce all evidence with one command

With the stack initialized (section 7):

```bash
deploy/p1/scripts/demo-evidence.sh "$BASE/evidence" --confirm aquaops-local-demo
cat "$BASE/evidence/SUMMARY.md"
```

It runs seven checks and writes one text file per check plus `SUMMARY.md`: service health, dataset counts,
role privileges, live read-only attempts, a full second replay (idempotency), consumer crash plus
database restart plus stack restart, and backup plus restore. Use `--skip-restore` to leave the database
untouched (then `--confirm` is not needed) and `--skip-replay` to skip the second replay. It takes about
3 minutes and exits non-zero if any check fails.

Screenshots of all six views (needs Node.js and the `playwright` npm package with its Chromium):

```bash
AQUAOPS_DASHBOARD_URL=http://127.0.0.1:8502 node scripts/screenshots.js "$BASE/screenshots" 2
```

Test suites:

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
python -m aquaops_stream.replay.datasets prepare        # once; enables the real-data tests (PYTHONPATH=src)
make test                                               # P0 + P1 unit tests
# integration tests need the developer stack's Redpanda and TimescaleDB (section 15):
cp -n .env.example .env && docker compose up -d --wait redpanda timescaledb
set -a && . ./.env && set +a && PYTHONPATH=src python -m aquaops_stream.storage.migrate --bootstrap-roles
make test-integration
scripts/demo.sh --smoke                                 # developer compose stack smoke test
AQUAOPS_P1_SMOKE_BASE=$(mktemp -d) AQUAOPS_P1_PROJECT=aquaops-public-smoke deploy/p1/scripts/smoke-local.sh   # public stack, 744 events
```

## 15. Optional: developer stack (incident review enabled)

```bash
scripts/demo.sh --fast       # creates .env from .env.example, builds, migrates, replays all data unpaced
```

Open **<http://localhost:8501>**. This stack uses the `aquaops_reader` login, which may acknowledge
incidents (the only write it has), so the Incident centre shows a review form. Change the
`change-me-*` passwords in `.env` before use, for example
`sed -i "s/^\(AQUAOPS_DB_[A-Z]*_PASSWORD=\).*/\1$(openssl rand -hex 24)/" .env` (this sets the same random
value for all three; run it before the first start). Stop with `scripts/demo.sh --down`; delete its data
with `docker compose down -v`. It publishes ports 19092, 19644, 55432 and 8501 on 127.0.0.1 only.

## 16. Shutdown and cleanup

```bash
deploy/p1/scripts/teardown.sh --plan                                  # shows what would be removed
deploy/p1/scripts/teardown.sh --stop                                  # stop containers; keep data
deploy/p1/scripts/teardown.sh --purge --confirm aquaops-local-demo    # delete data, secrets, state, image
rm -rf "$BASE"                                                        # whatever is left (settings file)
```

Copy anything you want to keep (backups, evidence, validation reports in `$BASE/state`) before
`--purge`. The developer stack: `docker compose down -v`. Service images can be removed with
`docker image rm timescale/timescaledb:2.30.2-pg17 redpandadata/redpanda:v25.3.18`.

## 17. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `toomanyrequests` / `429` when pulling images | Docker Hub rate limit. Log in (`docker login`) or pull from a mirror and retag, e.g. `docker pull mirror.gcr.io/timescale/timescaledb:2.30.2-pg17 && docker tag mirror.gcr.io/timescale/timescaledb:2.30.2-pg17 timescale/timescaledb:2.30.2-pg17` (same for `library/python:3.12.12-slim-bookworm`). |
| `pip` SSL errors during the image build | A proxy intercepts TLS. `export AQUAOPS_EXTRA_CA=/path/to/proxy-ca.pem` and build again. |
| `missing data directory .../timescaledb` | Step 4's `sudo install -d` lines were skipped. |
| TimescaleDB or Redpanda restart-loops with `permission denied` on its data directory | Wrong owner: the directories must be owned by uid 70 (timescaledb) and 101 (redpanda), mode 0700. On Docker Desktop (macOS, Windows), bind-mount ownership works differently; this path was not validated there. |
| `secret ... is missing or empty` | Run `deploy/p1/scripts/gen-secrets.sh` with the same `AQUAOPS_P1_ENV_FILE`. |
| `missing .../env.public` | The `export AQUAOPS_P1_ENV_FILE=...` line is missing in this terminal. |
| `another init.sh is running` | A previous `init.sh` still holds `$BASE/state/init.lock`; wait, or stop it. |
| `init.sh` times out waiting for 105,408 events | Too little CPU or memory. Check `docker stats` and `deploy/p1/scripts/p1.sh logs consumer`; raise `AQUAOPS_P1_REPLAY_TIMEOUT_S` (default 3600). |
| Port 8502 already in use | Stop the other process, or edit the host port in `deploy/p1/compose.preview.yaml` locally (keep `127.0.0.1`). |
| Dashboard shows "Database unavailable" | TimescaleDB is restarting; it reconnects on reload. `deploy/p1/scripts/p1.sh status`. |
| `p1.sh exposure` fails | A container publishes a host port without the preview override. Unset any local edits and run `p1.sh up` again. |
| Reseed from scratch | `deploy/p1/scripts/init.sh --reset --confirm aquaops-local-demo` (empties the tables and Redpanda topics, then replays once). |

## What this demo does not show

* It is not a cloud or production deployment, and nothing here is reachable from the internet.
* All facility data are synthetic. Detection and leak results are not real-world validation.
* Throughput, latency and resource figures come from one local machine and are not capacity figures.
* The Cloudflare tunnel, host hardening (`deploy/p1/host-setup/`), systemd units and backup timer are
  part of the paused cloud deployment and are not exercised by this local demo.
