# AQUAOPS local demonstration evidence

**LOCAL VALIDATION / SYNTHETIC DATA.** Everything in this folder was produced on one machine with
Docker. It is **not** evidence of a cloud deployment: cloud deployment is **paused** and nothing is
hosted. All facility data are simulated (`synthetic = true`; 0 non-synthetic rows in the database).
Throughput, latency and resource figures come from one 4-vCPU machine and are not capacity figures.

Every file is real command output. Nothing was typed in by hand. Passwords were never printed: the
evidence was scanned for every database password value before commit, with no match.

How to reproduce: [`docs/LOCAL_DEMO_RUNBOOK.md`](../../docs/LOCAL_DEMO_RUNBOOK.md), section 14
(`deploy/p1/scripts/demo-evidence.sh`).

## Run of 1 December 2026

Environment: Linux 6.18 cloud container, 4 vCPU, 15.7 GiB RAM, Docker Engine 29.9.3, Compose v5.7.1,
host Python 3.13 (the image uses Python 3.12.12). Images: `timescale/timescaledb:2.30.2-pg17`,
`redpandadata/redpanda:v25.3.18` and `aquaops-app:p1-public` built from the commit below. The two service
images were pulled from `mirror.gcr.io` and retagged because Docker Hub answered 429 (rate limit).

Commit tested: `f560745c13125bb544bf752fe1a11ac7f965105a` (branch for the local demo PR; baseline `main`
was `241b9c86ca385bcc23532eba5a1f6867155f20ec`). The only code change from the baseline is the dashboard
KPI layout and the new evidence script; see the PR.

| Evidence | Path | Result |
|---|---|---|
| Runbook executed from a clean state, sections 3 to 14 verbatim (`set -x` transcript) | [`2026-12-01/runbook-transcript.txt`](2026-12-01/runbook-transcript.txt) | exit 0 |
| Evidence summary (7 checks) | [`2026-12-01/checks/SUMMARY.md`](2026-12-01/checks/SUMMARY.md) | **7/7 PASS** |
| Service status and container health | [`checks/01_service_status.txt`](2026-12-01/checks/01_service_status.txt) | 4/4 healthy; only `127.0.0.1:8502` published (preview override) |
| Synthetic dataset record counts | [`checks/02_dataset_counts.txt`](2026-12-01/checks/02_dataset_counts.txt) | 105,408 telemetry events and 105,408 scores (12 streams x 8,784 h); 9,934 alarm scores; 465 incidents (464 cleared pending review, 1 open) |
| Database role privileges (catalogue) | [`checks/03_db_permissions.txt`](2026-12-01/checks/03_db_permissions.txt) | public reader: SELECT on 8 `aquaops_public` views only, no write privilege, no base-table access |
| Read-only behaviour (live attempts as the dashboard's login) | [`checks/04_readonly_behaviour.txt`](2026-12-01/checks/04_readonly_behaviour.txt) | 9/9 writes, DDL and base-table reads refused, with the session read-only guard switched off |
| Replay idempotency (second full replay) | [`checks/05_replay_idempotency.txt`](2026-12-01/checks/05_replay_idempotency.txt) | 105,408 messages re-published, 105,408 recognised as duplicates; counts and content MD5s unchanged |
| Restart and recovery | [`checks/06_restart_recovery.txt`](2026-12-01/checks/06_restart_recovery.txt) | consumer SIGKILL (restarted by Docker), TimescaleDB restart, full stop and start: healthy, data unchanged, no replay |
| Backup and restore | [`checks/07_backup_restore.txt`](2026-12-01/checks/07_backup_restore.txt) | 22 MB `pg_dump` with SHA-256; database dropped and restored; counts and MD5s identical |
| Initialization report (first run) | [`init/p1-validation-20261201T110632Z.md`](2026-12-01/init/p1-validation-20261201T110632Z.md) (+ `.json`) | 105,408 events in about 2 minutes; public role checks refused |
| Second `init.sh` (guard) | [`init/p1-validation-20261201T110821Z.md`](2026-12-01/init/p1-validation-20261201T110821Z.md) | replay skipped |
| Dashboard screenshots, all six views (read-only public mode, 2x scale) | [`2026-12-01/screenshots/`](2026-12-01/screenshots/) | each view rendered with no error element; read-only and simulated-data banners on every view |
| Unit tests (P0, P1, P2 local, P3) | [`tests/unit-tests.txt`](2026-12-01/tests/unit-tests.txt), [`unit-junit.xml`](2026-12-01/tests/unit-junit.xml) | 422 passed, 28 skipped |
| Integration tests (local Redpanda + TimescaleDB containers) | [`tests/integration-tests.txt`](2026-12-01/tests/integration-tests.txt), [`integration-junit.xml`](2026-12-01/tests/integration-junit.xml) | 54 passed |
| Developer compose stack smoke test (`scripts/demo.sh --smoke`) | [`tests/compose-smoke.txt`](2026-12-01/tests/compose-smoke.txt) | 744/744 scores; same month replayed twice gives 744 rows |
| P1 public stack smoke test (`smoke-local.sh`, 744 events) | [`tests/p1-public-smoke.txt`](2026-12-01/tests/p1-public-smoke.txt) | PASSED: no published ports, internal services unreachable from the edge network |
| P1 public stack full smoke (`smoke-local.sh --full`, 105,408 events) | [`tests/p1-public-smoke-full-baseline.txt`](2026-12-01/tests/p1-public-smoke-full-baseline.txt) | PASSED (run at baseline `241b9c8`, before this PR's changes) |
| Docker failure injection (`scripts/failure_injection.py`, developer stack) | [`tests/failure-injection.txt`](2026-12-01/tests/failure-injection.txt), [`failure_injection.json`](2026-12-01/tests/failure_injection.json) | 7/7 checks passed: consumer crashes, crash between DB and offset commit, producer restart, Redpanda restart, 40 s database outage, 622 bad messages all in the DLQ, scores equal to the P0 batch detector on 12/12 streams (max difference 4.2e-12). Run on the baseline image (`241b9c8`) |

### The 28 skipped unit tests

None was skipped to obtain a pass; they need things outside this local demo:
15 are opt-in AWS cloud tests (`AQUAOPS_CLOUD_TESTS=1`, `AQUAOPS_CLOUD_STAGE`), and 13 are P2 local
stand-in tests that need PySpark, boto3, Moto, Terraform or a `wal_level=logical` PostgreSQL
(`tests/p2`; they run in the `p2-ci` GitHub workflow). The exact reasons are at the end of
`tests/unit-tests.txt`.

### Known limits of this evidence

* One local machine. Not internet-facing, no TLS, no Cloudflare tunnel, no host hardening
  (`deploy/p1/host-setup/`), no systemd timers: those belong to the paused cloud deployment.
* The restore check restores the stack's own fresh backup into a recreated database on the same host;
  a restore onto a different host was not exercised.
* The database owner login is the container's superuser (as created by the TimescaleDB image). It is
  used only by migrations, backups and these checks, never by the dashboard or the pipeline.
* The pipeline-monitoring counters in the screenshots include the extra replays made by the checks
  (for example 210,816 published messages, of which 105,408 are duplicates).
