# P1 public demo host setup (Ubuntu 24.04 LTS, any provider)

Run `setup-host.sh`. It is idempotent, and `--check` shows what it would change without changing
anything. It needs three inputs from the owner:

| Variable | Meaning |
|---|---|
| `AQUAOPS_ADMIN_USER` | An existing non-root sudo user whose `~/.ssh/authorized_keys` holds the owner's key. The script refuses to continue if that file is empty, which prevents a lock-out. |
| `AQUAOPS_SSH_ALLOW_CIDRS` | The owner-approved SSH source ranges, comma-separated, such as `198.51.100.7/32`. `0.0.0.0/0` is refused unless `AQUAOPS_SSH_ALLOW_ANY=1` is also set. Required in `ufw` mode; optional (logged only) in `provider-sg` mode. |
| `AQUAOPS_FIREWALL_MODE` | `ufw` (default, any provider) or `provider-sg`: the provider's security group is the only inbound filter, as E2E Networks recommends. `provider-sg` does not configure ufw, runs `ufw --force disable` if ufw is active, and never flushes iptables/nftables or touches Docker's rules. See [docs/P1_E2E_DEPLOYMENT.md](../../../docs/P1_E2E_DEPLOYMENT.md). |
| `AQUAOPS_PROVIDER_SECURITY_GROUP` | Required with `provider-sg`: the name of the group attached to the node (for example `aquaops-p1-ssh`), allowing only TCP 22 from the owner. It is recorded in the log. |
| `AQUAOPS_REPO_DIR` | The checkout path. The default is `/opt/aquaops/AQUAOPS`. |

The script does the following:

| Control | Implementation |
|---|---|
| Key-only SSH, no password logins, no root logins | `files/sshd-10-aquaops.conf` (sorts before cloud-init's `50-`, and sshd keeps the first value it reads), checked with `sshd -t` before the reload |
| Inbound traffic denied by default | `ufw` mode: `ufw default deny incoming` and `deny routed`; SSH is allowed only from the approved ranges. `provider-sg` mode: the provider security group does this, and the script lists every non-loopback listener at the end (only sshd expected). No other port is opened in either mode. |
| No public database, Kafka or Streamlit ports | The compose file publishes nothing. The monitor fails if a container ever publishes a port, because Docker-published ports bypass UFW. |
| Outbound tunnel | `cloudflared` dials out to Cloudflare, so no inbound rule is needed |
| Automatic security updates | `files/20auto-upgrades` and `files/52aquaops-unattended-upgrades`. Automatic reboot is off; the owner can enable it. |
| Log rotation | `files/daemon.json` (json-file logs, 10 MB × 5) plus the same limits per service in compose, and a 500 MB journald cap |
| Persistent volumes with explicit owners | `/srv/aquaops-p1/data/timescaledb` (uid 70, mode 0700) and `/srv/aquaops-p1/data/redpanda` (uid 101, mode 0700) |
| Secrets | `/srv/aquaops-p1/secrets` (`root:docker`, 0750). The files come from `scripts/gen-secrets.sh`. |
| Disk and memory monitoring, restart on failure | `monitor.sh` runs every 5 minutes from `aquaops-p1-monitor.timer`. It writes to the journal under the tag `aquaops-p1`. |
| Start on boot without a replay | `aquaops-p1.service` runs `p1.sh up` and never runs `init.sh` |
| Backups | `aquaops-p1-backup.timer` runs every day at 02:15 with a random delay of up to 15 minutes, keeping 7 dumps locally. Copy them off the host yourself. |

Validated in this repository: the script's `--check` run in an `ubuntu:24.04` container, real
`sshd -t` and `sshd -T` runs on the rendered drop-in (effective values: `passwordauthentication no`,
`permitrootlogin no`, `authenticationmethods publickey`, even with a cloud-init drop-in that sets
`PasswordAuthentication yes`), `systemd-analyze verify` on the units, and `monitor.sh` against a
running local stack (it detects a killed consumer and recovers it, and it flags a published port).
The script has **not** been run on a real VM: none has been created.
