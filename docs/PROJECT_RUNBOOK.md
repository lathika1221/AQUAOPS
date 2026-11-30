# AQUAOPS project runbook

How to install, run and verify every phase from a fresh clone. Commands run from the
repository root. Nothing here needs an AWS account, and nothing here creates a paid
resource. The platform monitors and advises only; it never controls equipment.

For per-phase details see [`docs/p1/OPERATIONS.md`](p1/OPERATIONS.md),
[`docs/p1/TESTING.md`](p1/TESTING.md) and [`docs/p2/TESTING.md`](p2/TESTING.md).

## 0. Prerequisites

| Need | For | Notes |
|---|---|---|
| Python 3.12 (CI) or 3.13 | everything | one venv per requirements file avoids conflicts |
| Docker Engine + Compose v2, ~4 GB RAM | P1 stack, P1 integration tests, P2 Compose test | behind a TLS-intercepting proxy pass `AQUAOPS_EXTRA_CA=/path/ca.pem` |
| Java **17** | P2 Spark tests and pipeline | Java 21 fails in PySpark 3.5's Arrow path (`sun.misc.Unsafe or java.nio.DirectByteBuffer.<init>(long, int) not available`) |
| PostgreSQL 16 with `wal_level=logical` on :55433 | P2 CDC tests and pipeline | `docker run -d --name pg -p 55433:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16.11 -c wal_level=logical -c max_replication_slots=4 -c max_wal_senders=4` |
| Terraform 1.17.2 | P2 infrastructure checks | provider aws ~> 6.0 from the public registry |

## 1. P0 simulator and evaluation

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt          # pinned superset of requirements.txt
python -m pytest -q                           # P0 + P1 unit + P3 tests; integration and P2 suites skip
python experiments/run_p0.py --config experiments/p0.yaml          # full run, ~7 min on 4 vCPU
python experiments/run_p0.py --config experiments/p0.yaml --quick  # smaller Monte Carlo
git status --short -- reports data/processed                       # compare with the committed baseline
```

* Inputs are fixed: `experiments/p0.yaml` (sha256 `cc632b3e2ef0...`, seed 20261130) and the
  committed ERA5 cache in `data/raw/weather/` (checksums in `SHA256SUMS`).
  `tests/test_p0_inputs_integrity.py` fails if either changes.
* Re-fetching weather (`PYTHONPATH=src python -m weather.openmeteo --config experiments/p0.yaml`,
  or the `fetch-weather` workflow) rewrites the cache and its retrieval date. Treat that as a
  deliberate input change: update `SHA256SUMS` in the same commit and explain why.
* Figures depend on the Matplotlib configuration. The committed figures were rendered with
  the cloud container's `MATPLOTLIBRC=/etc/matplotlib`; plain GitHub runners render different
  PNG bytes. CSV tables on AVX2-only CPUs can differ by at most ~1.8e-12 relative in a few
  CPU-sensitive columns. See [`docs/P0_REPRODUCIBILITY.md`](P0_REPRODUCIBILITY.md) (added by PR #10).
* On GitHub: Actions, `experiment` workflow, "Run workflow" on `main` with `quick` unticked.
  It uploads the `aquaops-p0-results` artifact.

## 2. P1 local real-time platform

```bash
scripts/demo.sh            # full stack + paced replay; dashboard at http://localhost:8501
scripts/demo.sh --smoke    # CI check: one month of one stream, idempotent re-replay, then exits
scripts/demo.sh --fast     # unpaced replay of all 6 streams x 2 datasets
scripts/demo.sh --down     # stop (keeps volumes)

# integration tests against the real services
docker compose up -d --wait redpanda timescaledb
set -a; . ./.env; set +a; export PYTHONPATH=src
python -m aquaops_stream.storage.migrate --bootstrap-roles
python -m aquaops_stream.replay.datasets prepare
AQUAOPS_INTEGRATION=1 python -m pytest -q tests/integration

make equivalence           # streaming vs batch detector equivalence report
make failure-injection     # destructive: resets the compose volumes
```

`.env` is created from `.env.example` on first run; those are local-only credentials.

## 3. P2 AWS-native platform (local stand-ins only)

```bash
python -m venv .venv-p2 && . .venv-p2/bin/activate && pip install -r requirements-p2.txt
export JAVA_HOME=/path/to/jdk17 PYTHONPATH=src:. AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing AWS_DEFAULT_REGION=us-east-1
python -m pytest -q tests/p2 -rs              # Airflow and opt-in cloud tests skip here
make p2-pipeline                              # all 11 pipeline steps (needs Moto on :5055 and PostgreSQL on :55433)
make p2-compose-test                          # the Airflow DAG inside Docker Compose
make p2-tf-validate                           # terraform fmt + init -backend=false + validate (envs/dev)
MOTO_IAM_LOAD_MANAGED_POLICIES=true moto_server -H 127.0.0.1 -p 5055 &
scripts/p2_tf_plan_offline.sh                 # offline plan against Moto; nothing is applied
python scripts/p2_cost_estimate.py            # estimate from the committed price snapshot
```

Airflow tests need their own environment: `pip install -r requirements-p2-airflow.txt
--constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.1.8/constraints-3.12.txt`
then `AIRFLOW_HOME=/tmp/afhome python -m pytest -q tests/p2/airflow`.

### AWS deployment: not authorised

Do not run `terraform apply`, `scripts/p2_teardown.sh --apply-reviewed ... --yes`, an image push
or the cloud tests until the project owner has approved, in writing, the stage in question
([P2_AWS_DEPLOYMENT_STAGES.md](P2_AWS_DEPLOYMENT_STAGES.md): account, region, saved plan, cost
line, teardown) and every item of the
[AWS deployment checklist in the completion report](PROJECT_COMPLETION_REPORT.md#aws-deployment-checklist-p2).

## 4. P3 external measurements

```bash
python scripts/fetch_wct_psa.py              # needs zenodo.org; otherwise run the fetch-wct-psa workflow
python scripts/audit_wct_psa.py              # P3.1, offline
python scripts/benchmark_wct_psa.py          # P3.2, unchanged P0 tower physics vs PSA
python scripts/calibrate_wct_psa_fevap.py    # P3.3 candidate only (status: candidate_not_adopted)
python -m pytest -q tests/test_p3_wct_psa.py tests/test_p3_wct_psa_benchmark.py tests/test_p3_wct_psa_fevap_calibration.py
git status --short -- reports/p3             # regeneration must leave no diff
```

The P3.3 candidate is never loaded by P0, P1 or P2 code. Adopting it is a separate decision
for the project owner.

## 5. CI

| Workflow | Trigger | Jobs |
|---|---|---|
| `tests` | PR, push to main, manual | pytest (P0, P1 unit, P3) |
| `p1-ci` | PR, push to main, manual | unit + batch/stream equivalence on regenerated P0 data and a model refit check; integration tests (Redpanda + TimescaleDB); Docker Compose smoke |
| `p2-ci` | PR, push to main, manual | P2 tests (Spark, Moto, CDC on PostgreSQL); Airflow DAG tests; Terraform fmt/validate/test/offline plan; local 11-step pipeline |
| `experiment` | manual | full P0 run and comparison with the committed outputs; artifact `aquaops-p0-results` |
| `fetch-weather`, `fetch-wct-psa` | manual (fetch-weather also on pushes touching `src/weather/**` or `experiments/p0.yaml`) | fetch and commit raw inputs |

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `docker pull` gets 429 Too Many Requests | Docker Hub anonymous rate limit | log in, or pull from `mirror.gcr.io/<image>` and `docker tag` it to the expected name |
| Spark tests fail with `DirectByteBuffer.<init>(long, int) not available` | Java 21 | use Java 17 |
| `test_weather_csv_checksum` fails | the weather cache was re-fetched or edited | restore it from git, or update `SHA256SUMS` deliberately |
| `test_config_is_pinned` fails | `experiments/p0.yaml` was edited | revert; the committed P0 results depend on the pinned file |
| PNG figures differ from the committed ones | different Matplotlib rc or fonts | expected outside the baseline environment; see `docs/P0_REPRODUCIBILITY.md` |
