# deploy/p1: public read-only demonstration of the P1 platform

Status: **PREPARED AND TESTED LOCALLY · CLOUD DEPLOYMENT PAUSED · NOT DEPLOYED.**
For a local demonstration on your own machine (no cloud account), follow
[docs/LOCAL_DEMO_RUNBOOK.md](../../docs/LOCAL_DEMO_RUNBOOK.md).
No VM, domain, DNS record or Cloudflare Tunnel has been created. Nothing here is live.

Everything the dashboard shows is **simulated** (synthetic facilities driven by real ERA5 weather). It
is not data from a real data centre. The platform monitors only and cannot control equipment.

The full design, security model, sizing and costs are in
[docs/P1_PUBLIC_DEPLOYMENT.md](../../docs/P1_PUBLIC_DEPLOYMENT.md). This file is the operator's
quick reference.

```
Internet ─▶ Cloudflare edge ─▶ cloudflared (outbound tunnel, "edge" network)
                                   │
                                   ▼
                       dashboard :8501 (read-only, "edge" + "internal")
                                   │  SELECT on aquaops_public views only
             "internal" network (internal: true, no route out, no published ports)
        Redpanda :9092/:9644 ◀── replay (one-off, profile "init")
              │
              └──▶ consumer ──▶ TimescaleDB :5432
```

## Files

| Path | Purpose |
|---|---|
| `compose.public.yaml` | Public stack. A separate project (`aquaops-public`); the local `compose.yaml` is unchanged. No `ports:` anywhere. |
| `compose.preview.yaml` | Optional override: dashboard on `127.0.0.1:8502` only, for a private preview over `ssh -L` and for local testing. |
| `.env.public.example` | Non-secret settings. Copy to `.env.public` (git-ignored). |
| `scripts/gen-secrets.sh` | Creates the database passwords as Docker secret files (`root:docker 0750` directory). |
| `scripts/init.sh` | One-time initialization with a replay guard, plus `--reset --confirm aquaops-public` to reseed. |
| `scripts/p1.sh` | `build`, `up`, `stop`, `status`, `exposure`, `logs`. Never replays. |
| `scripts/backup.sh`, `scripts/restore.sh` | `pg_dump` backup with checksum and row-count manifest, and a verified restore. |
| `scripts/rotate-credentials.sh` | Rotates the `app`, `public` or `owner` password, or installs a new tunnel token. |
| `scripts/teardown.sh` | `--plan` (the default), `--stop`, or `--purge --confirm aquaops-public`. |
| `scripts/smoke-local.sh` | Local end-to-end check. Needs Docker only: no Cloudflare account and no VM. |
| `scripts/demo-evidence.sh` | Local demo evidence: health, counts, role privileges, live read-only attempts, replay idempotency, restart recovery, backup and restore (`SUMMARY.md` with PASS/FAIL). |
| `host-setup/` | Ubuntu 24.04 hardening (`setup-host.sh`), systemd units, and the health monitor. |

## Local smoke test (no Cloudflare account needed)

```bash
deploy/p1/scripts/smoke-local.sh            # one stream-month (744 events), about 3 minutes
deploy/p1/scripts/smoke-local.sh --full     # complete 105,408-event initialization
```

The CI job `docker compose stack smoke test` runs the short version on every pull request.

## First deployment (owner, on a fresh Ubuntu 24.04 VM)

On E2E Networks, follow [docs/P1_E2E_DEPLOYMENT.md](../../docs/P1_E2E_DEPLOYMENT.md) instead: it adds the
security group, the non-root admin user (E2E nodes start with `root` only) and an expected-output checklist.

Each step needs owner input: the VM, the SSH source address, and the Cloudflare account, tunnel and
hostname. See *Owner inputs* in the deployment document.

```bash
# 0. as the admin user, with the owner's SSH key already in ~/.ssh/authorized_keys
sudo install -d -o "$USER" -g "$USER" /opt/aquaops
git clone https://github.com/lathika1221/AQUAOPS.git /opt/aquaops/AQUAOPS
cd /opt/aquaops/AQUAOPS && git checkout <approved commit SHA>

# 1. host hardening (dry run first, then for real)
sudo AQUAOPS_ADMIN_USER="$USER" AQUAOPS_SSH_ALLOW_CIDRS="<owner IP>/32" deploy/p1/host-setup/setup-host.sh --check
sudo AQUAOPS_ADMIN_USER="$USER" AQUAOPS_SSH_ALLOW_CIDRS="<owner IP>/32" deploy/p1/host-setup/setup-host.sh
# log out and back in so the docker group membership applies

# 2. settings and secrets
cp deploy/p1/.env.public.example deploy/p1/.env.public   # set AQUAOPS_UID/GID to `id -u`/`id -g`
sudo deploy/p1/scripts/gen-secrets.sh

# 3. build, initialize once (about 2 minutes on 4 vCPU), and check
deploy/p1/scripts/p1.sh build
deploy/p1/scripts/init.sh                        # writes $AQUAOPS_P1_STATE_DIR/reports/p1-validation-<UTC>.md
deploy/p1/scripts/p1.sh status

# 4. private preview before going public (from the owner's machine)
#    on the VM: AQUAOPS_P1_EXTRA_COMPOSE=$PWD/deploy/p1/compose.preview.yaml deploy/p1/scripts/p1.sh up
#    locally:   ssh -L 8502:127.0.0.1:8502 <admin>@<vm>   then open http://localhost:8502
#    afterwards on the VM: deploy/p1/scripts/p1.sh up   (removes the preview port again)

# 5. Cloudflare Tunnel (owner, in the Cloudflare dashboard): create a tunnel, copy its token, and add a
#    public hostname route <owner hostname> -> http://dashboard:8501
sudo sh -c 'umask 022; cat > /srv/aquaops-p1/secrets/cloudflare_tunnel_token'   # paste the token, then Ctrl-D
echo 'AQUAOPS_P1_TUNNEL=1' >> deploy/p1/.env.public
echo 'AQUAOPS_P1_PUBLIC_HOSTNAME=<owner hostname>' >> deploy/p1/.env.public
deploy/p1/scripts/p1.sh up
sudo systemctl start aquaops-p1.service          # from now on the stack also starts on boot
```

Treat the deployment as **LIVE AND VERIFIED** only after the owner has opened the public hostname,
seen the read-only banner, and confirmed that `p1.sh exposure` passes on the VM.

## Operations

| Task | Command |
|---|---|
| Status / health | `deploy/p1/scripts/p1.sh status` · `journalctl -t aquaops-p1` |
| Restart (never replays) | `deploy/p1/scripts/p1.sh up` or `sudo systemctl restart aquaops-p1` |
| Backup now | `deploy/p1/scripts/backup.sh` (also daily at 02:15 through `aquaops-p1-backup.timer`) |
| Restore | `deploy/p1/scripts/restore.sh <dump> --confirm aquaops-public` |
| Reseed the demo data | `deploy/p1/scripts/init.sh --reset --confirm aquaops-public` |
| Rotate a password | `sudo deploy/p1/scripts/rotate-credentials.sh app\|public\|owner` |
| Rotate the tunnel token | write the new token to `secrets/cloudflare_tunnel_token.new`, then `sudo deploy/p1/scripts/rotate-credentials.sh tunnel` |
| Update to a new commit | `git fetch && git checkout <sha> && deploy/p1/scripts/p1.sh build && deploy/p1/scripts/p1.sh up` |
| Take it offline quickly | `docker stop aquaops-public-cloudflared-1`, and set `AQUAOPS_P1_TUNNEL=0` so that restarts keep it off (the site goes dark and the data stay) |
| Teardown | `deploy/p1/scripts/teardown.sh --plan`, then `--stop` or `--purge --confirm aquaops-public` |
