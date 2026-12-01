# P1 public demonstration deployment

| Item | Status |
|---|---|
| Public read-only stack (`deploy/p1/compose.public.yaml`) | PREPARED AND TESTED LOCALLY |
| Database-enforced read-only role (migration V005) | PREPARED AND TESTED LOCALLY |
| One-time initialization, reseed, backup, restore, rotation, teardown scripts | PREPARED AND TESTED LOCALLY |
| Ubuntu host hardening (`deploy/p1/host-setup`) | PREPARED AND TESTED LOCALLY (in a container; not on a VM) |
| VM, domain, DNS, Cloudflare Tunnel | BLOCKED BY OWNER INPUT |
| Public URL | NOT DEPLOYED |

Nothing has been provisioned and nothing has been bought. No environment is live.
**LIVE AND VERIFIED** may be used only after the owner completes the checklist in
[DEPLOYMENT_ACCEPTANCE_CHECKLIST.md](DEPLOYMENT_ACCEPTANCE_CHECKLIST.md) (added with the P2 readiness work)
or, until then, section 9 below.

All data are **simulated**: synthetic facilities from the P0 simulator driven by real ERA5 weather
(`synthetic = true` on every row). The demo must never be described as real data-centre
measurements. AQUAOPS monitors only. No part of it can control equipment.

## 1. Architecture

```
Internet
  └─ Cloudflare edge (TLS, owner's hostname)
       └─ cloudflared container: outbound-only tunnel, network "edge"
            └─ dashboard container: Streamlit :8501, read-only mode, networks "edge" + "internal"
                 └─ private network "internal" (Docker internal: true; no route out, no published ports)
                      ├─ TimescaleDB :5432   (system of record)
                      ├─ Redpanda :9092 Kafka API, :9644 admin API
                      ├─ consumer            (Kafka -> detector -> TimescaleDB)
                      └─ replay              (one-off, profile "init", started only by init.sh)
```

* The dashboard is the only application reachable from the internet, and only through the tunnel.
  No container publishes a host port, so the VM's public address answers only SSH, and only from
  the owner-approved ranges.
* `cloudflared` is attached to `edge` only. From that network only `dashboard:8501` answers.
  `smoke-local.sh` checks this, and it also checks that TimescaleDB, Kafka and the Redpanda admin API
  are unreachable from `edge`.
* The local development stack (`compose.yaml`, `scripts/demo.sh`) is unchanged. It still binds
  everything to `127.0.0.1`, and its dashboard still records human incident acknowledgements.
* Hosting is provider-neutral: any Ubuntu 24.04 VM with outbound internet works. Hetzner Cloud
  Singapore is a **candidate** priced below. It has not been approved or purchased.
  The owner later selected E2E Networks Chennai (C3.8GB); its runbook, security group and costs are in
  [P1_E2E_DEPLOYMENT.md](P1_E2E_DEPLOYMENT.md). Nothing has been created there either.

## 2. Read-only security model

Every query the dashboard runs is in `src/aquaops_stream/app/queries.py`. The only mutation in the
dashboard is `acknowledge_incident` (an `UPDATE` on `anomaly_incidents`), and only the Incident centre
form calls it. No other code path writes from the dashboard, and the dashboard has no API.

| Layer | Public demo | Local development |
|---|---|---|
| Database login | `AQUAOPS_DB_PUBLIC_USER`, a member of `aquaops_public_reader` only | `AQUAOPS_DB_READER_USER`, a member of `aquaops_dashboard` |
| Privileges | `USAGE` on schema `aquaops_public` and `SELECT` on its views. Nothing on any base table, sequence or `schema_migrations`. | `SELECT` on all tables and `UPDATE` on the acknowledgement columns |
| New objects | `ALTER DEFAULT PRIVILEGES IN SCHEMA aquaops_public GRANT SELECT ON TABLES`. Nothing is granted by default in `public`. | unchanged |
| Session defaults (role level) | `default_transaction_read_only=on`, `statement_timeout=20s`, `idle_in_transaction_session_timeout=60s`, connection limit 20, `search_path=aquaops_public, public` | unchanged |
| Hidden data | operator names and notes (returned as NULL), `detector_state`, `incident_state`, Kafka positions, raw rejected-payload `detail`, dataset file list | not applicable |
| UI | Read-only banner on every view, no review form, a notice that review is disabled | Review form kept |
| Credentials in the container | only the public password, as a Docker secret file | `.env` |

The views carry the same names as the tables they expose, so the dashboard runs the same queries.
The public user's `search_path` resolves those names to the views. Read-only access is therefore
enforced by PostgreSQL privileges, not by hiding buttons. The tests run every write with
`default_transaction_read_only` switched off, so the privilege check itself is what refuses them.

The migration is additive (`db/migrations/V005__public_readonly_demo_role.sql`). V001 to V004 are
byte-for-byte unchanged: `tests/test_p1_public_deployment.py` pins their SHA-256, and the migration
runner refuses any applied file whose checksum changes. `bootstrap_roles` creates the public login only
when `AQUAOPS_DB_PUBLIC_USER` is set. The public deployment does not create the
acknowledgement-capable login at all.

Tests:

| Requirement | Test |
|---|---|
| 1. Public dashboard queries succeed | `tests/integration/test_it_public_readonly.py::test_public_dashboard_queries_succeed` |
| 2. INSERT, UPDATE and DELETE (plus TRUNCATE, DDL, role management and refresh) fail in the database | `test_writes_and_ddl_fail_in_the_database` (21 statements), `test_acknowledge_query_is_refused_for_public`, `test_base_tables_are_not_readable`, `test_new_views_in_public_schema_get_select_only` |
| 3. The public UI has no mutation controls | `tests/unit/test_p1_public_dashboard.py` (Streamlit AppTest on all six views). A Playwright check against the running public stack found 0 inputs, 0 form buttons and 0 "Record review" controls on every view. |
| 4. Local development keeps acknowledgement | `test_local_dashboard_keeps_incident_acknowledgement` (UI) and `test_local_dashboard_role_keeps_acknowledgement` (DB) |
| 5. Upgrading an existing database works | `test_v005_upgrades_an_existing_v004_database`: V001 to V004 with data and an acknowledged incident, then V005. The pipeline still writes, local acknowledgement still works, and the public view shows the rows. |

## 3. Demo data initialization

`deploy/p1/scripts/init.sh` runs these steps:

1. start TimescaleDB and Redpanda;
2. apply the migrations and create the logins;
3. prepare the P0-derived datasets from the committed ERA5 cache (only if missing);
4. load and hash the six committed P1 detector models;
5. start the consumer and the dashboard, then **replay the full synthetic dataset once**: 3 sites ×
   2 cooling modes × 2 datasets × 8,784 hours = 105,408 events;
6. wait until 105,408 telemetry rows and 105,408 scores are stored;
7. check the dashboard health endpoint, that no host port is published, and that the public
   credentials are refused on INSERT, UPDATE, DELETE, DDL and base-table reads (each attempt runs in
   a transaction that is rolled back);
8. write `p1-validation-<UTC>.json` and `.md` to `$AQUAOPS_P1_STATE_DIR/reports`.

Guarding against repeated replays:

* the `replay` service is in the `init` profile and has `restart: "no"`. `docker compose up`, the
  systemd unit and the monitor never start it;
* `init.sh` skips step 5 when the database already holds the expected number of events, and an
  `flock` prevents two concurrent runs;
* to reseed explicitly, run `init.sh --reset --confirm aquaops-public`. It empties the operational
  tables and the continuous aggregate, deletes the topics and the consumer group, and initializes
  again. The schema, roles and migrations are kept.

## 4. Reliability: what was verified locally

All of the following ran in the cloud sandbox (4 vCPU, 15 GB RAM, Docker 29.9) on 2026-11-30 against
the public compose project. These are sandbox measurements, **not production capacity figures**.

| Check | Result |
|---|---|
| Startup order | TimescaleDB and Redpanda become healthy, then `migrate` completes, then consumer and dashboard start (compose `depends_on` conditions and `stack_up`) |
| Full initialization | 105,408 events published in about 5 s. All 105,408 telemetry rows and scores were stored about 61 s later. The whole `init.sh` run took 94 s. 465 incidents and 9,934 alarm hours, with 0 non-synthetic rows. |
| Resources while the replay was processed (peak) | consumer 49 % CPU, 210 MiB; TimescaleDB 82 % CPU, 265 MiB; Redpanda 240 MiB; dashboard 67 MiB. Data on disk: 445 MB TimescaleDB, 529 MB Redpanda. |
| Init guard | A second `init.sh` run skipped the replay, with counts unchanged |
| Replay idempotence | Replaying all 105,408 events again left 105,408 rows and 465 incidents; 105,408 duplicates were recorded |
| Consumer restart | A SIGTERM to the consumer led to a restart by policy, and the container was healthy again. A `docker kill` is not restarted by Docker, but `monitor.sh` detected it and recovered it with `p1.sh up`. |
| VM restart (simulated by restarting the Docker daemon) | All four services came back healthy with 105,408 rows and no replay |
| Dashboard reconnect | After a TimescaleDB restart, the first page load showed an error. The fix: the dashboard now drops a dead cached connection and reruns once. After it, all three loads rendered data. |
| Backup and restore | `backup.sh` wrote a 22 MB dump. After incidents were deleted, `restore.sh` restored them, the counts matched the manifest (105,408 / 105,408 / 465), and the dashboard was healthy, all in 19 s. |
| Credential rotation | The `public` and `app` passwords were rotated. The dashboard and consumer were recreated and stayed healthy, and the old passwords stopped working. |
| Reset and reseed | `--reset --confirm` followed by a full reseed took 94 s |
| Teardown | `--plan` changed nothing. `--purge` without confirmation was refused. With confirmation it removed the containers, volumes, data, secrets and state of a throwaway smoke-test project. |
| Existing P1 checks | 15/15 existing integration tests pass, the full unit suite passes, and `scripts/demo.sh --smoke` is unchanged in CI |

## 5. VM sizing

The measured peak is about 0.8 GiB of resident memory across all containers. Compose limits:
TimescaleDB 2 GiB, Redpanda 1.5 GiB (the broker is told `--memory=1G`), consumer 1 GiB, dashboard
1 GiB, and cloudflared 256 MiB.

| Size | Use |
|---|---|
| 2 vCPU / 4 GB RAM / 40 GB+ disk | Minimum. It fits the measured peak with headroom. The one-time replay is CPU-bound, so it takes longer. Little headroom for many concurrent viewers. |
| 4 vCPU / 8 GB RAM / 80 GB+ disk | Recommended. It matches the tested sandbox more closely and leaves room for the OS, backups and viewers. |

The disk holds about 1 GB of data after initialization, plus images (about 2 GB), local backups
(about 22 MB each, 7 kept) and logs (capped). Viewer concurrency has **not** been load-tested. One
Streamlit process shares one database connection, which suits a demonstration, not heavy traffic.

## 6. Estimated monthly cost

These are estimates from public list prices read on **2026-11-30**. They are not quotes or bills.
Prices exclude VAT or GST, which depends on the owner's billing country. Hetzner Singapore is a
candidate, not an approved purchase.

| Item | CPX22 (2 vCPU, 4 GB, 80 GB, 1 TB traffic) | CPX32 (4 vCPU, 8 GB, 160 GB, 2 TB traffic) | Source |
|---|---|---|---|
| VM, Singapore, including the primary IPv4 | €26.99 / month | €49.49 / month | hetzner.com/cloud/regular-performance ("Price incl. IPv4", excl. VAT). USD ex-IPv4 per stackrates.ai on 30 Nov 2026: $30.99 and $57.99; the IPv4 adds $0.60. |
| Hetzner server backups (optional, 20 % of the server price without the IPv4) | about €5.30 | about €9.80 | Hetzner billing FAQ, as quoted by agentdeals.dev (reviewed 2026-11-26) |
| Traffic over the included amount | €7.40 per TB | €7.40 per TB | Hetzner AP-location overage (agentdeals.dev, cloudtally.eu) |
| Cloudflare Tunnel and DNS | $0 (Cloudflare free plan) | $0 | Cloudflare plan terms, not re-fetched here (assumption) |
| Domain (only if a new one is bought) | about $10.46 / year ≈ $0.87 / month for a `.com` at Cloudflare Registrar | same | whtop.com listing of Cloudflare's `.com` price (secondary source) |
| Off-host backup copies | about 160 MB (7 dumps × 22 MB): negligible in any object store | same | measured dump size |
| **Monthly estimate** | **about €27 without backups, €32 with backups, plus a domain if bought** | **about €49.50 without backups, €59.30 with backups, plus a domain** | |

Assumptions and uncertainties:
* Hetzner's 15 June 2026 change raised prices for new orders. Prices can change again before purchase,
  so the owner must re-check the order page.
* Legacy CPX21 and CPX31 are no longer orderable in Singapore, and no CX or CAX types are offered
  there. EU locations are cheaper but are not priced here, because Singapore was the proposed candidate.
* The demo's traffic is well below 1 TB for ordinary demonstration use. Heavy public traffic was not
  modelled and was not load-tested.
* Excluded: VAT or GST, paid Cloudflare features (Access for more than the free seats, WAF rules
  beyond the free plan), uptime-monitoring services, and the owner's time.

## 7. Owner inputs (blockers)

| Input | Needed for |
|---|---|
| Approval to rent a VM, with the provider, region and size chosen (Hetzner Singapore is only a candidate) | everything below |
| The owner's SSH public key, and the source IP ranges approved for SSH | `setup-host.sh` |
| A Cloudflare account and a domain on Cloudflare: an existing one, or a new purchase the owner approves | the tunnel and the public hostname |
| The hostname to use (none has been invented here) | the tunnel route |
| A tunnel created in Cloudflare (Zero Trust → Networks → Tunnels) and its token, pasted on the VM only | `cloudflared` |
| A decision on off-host backup storage, if wanted | `backup.sh` output |
| Optional: Cloudflare Access in front of the hostname, if the demo should not be fully public | Cloudflare configuration |

## 8. Exact commands for the first deployment

See `deploy/p1/README.md`, section "First deployment", for the full sequence with comments:

```bash
git clone https://github.com/lathika1221/AQUAOPS.git /opt/aquaops/AQUAOPS && cd /opt/aquaops/AQUAOPS && git checkout <approved SHA>
sudo AQUAOPS_ADMIN_USER="$USER" AQUAOPS_SSH_ALLOW_CIDRS="<owner IP>/32" deploy/p1/host-setup/setup-host.sh --check
sudo AQUAOPS_ADMIN_USER="$USER" AQUAOPS_SSH_ALLOW_CIDRS="<owner IP>/32" deploy/p1/host-setup/setup-host.sh
cp deploy/p1/.env.public.example deploy/p1/.env.public && sudo deploy/p1/scripts/gen-secrets.sh
deploy/p1/scripts/p1.sh build && deploy/p1/scripts/init.sh && deploy/p1/scripts/p1.sh status
# Cloudflare: create the tunnel and the route <hostname> -> http://dashboard:8501; paste the token into the secrets directory
echo AQUAOPS_P1_TUNNEL=1 >> deploy/p1/.env.public && deploy/p1/scripts/p1.sh up && sudo systemctl start aquaops-p1
```

## 9. Going live: verification the owner performs

1. `deploy/p1/scripts/p1.sh status` shows all services healthy and `published host ports: none`.
2. From a machine outside the VM, run `nc -vz <vm-ip> 5432`, `9092`, `9644` and `8501`. Each must fail.
   `22` must succeed only from an approved address.
3. Open `https://<hostname>`. The blue read-only banner and the yellow simulated-data banner appear,
   and the Incident centre has no review form.
4. The latest `p1-validation-*.md` shows the public role checks as `refused`.

Only then label P1 **LIVE AND VERIFIED** in `docs/PROJECT_LEDGER.md`.

## 10. Rollback and teardown

* Faulty update: `git checkout <previous SHA> && deploy/p1/scripts/p1.sh build && deploy/p1/scripts/p1.sh up`.
  Migrations are additive, so an older image runs against a newer schema. A restore from the latest
  backup is the fallback.
* Take it offline now: `docker stop aquaops-public-cloudflared-1`, and set `AQUAOPS_P1_TUNNEL=0`.
* Full teardown, in order:
  1. `deploy/p1/scripts/teardown.sh --plan`, then copy any backups off the host;
  2. `deploy/p1/scripts/teardown.sh --purge --confirm aquaops-public`;
  3. in Cloudflare, delete the public hostname route and the DNS record, then delete the tunnel,
     which revokes its token;
  4. at the hosting provider, delete the VM, its snapshots, backups and any primary IP that is kept
     separately;
  5. let the domain expire or transfer it, if it was bought only for this demo.
