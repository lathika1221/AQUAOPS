#!/usr/bin/env bash
# Reproducible hardening + Docker setup for the AQUAOPS P1 public demo host (Ubuntu 24.04 LTS).
# Provider-neutral: any Ubuntu 24.04 VM with a public IPv4/IPv6 address and outbound internet.
#
#   sudo AQUAOPS_ADMIN_USER=<existing sudo user with an SSH key> \
#        AQUAOPS_SSH_ALLOW_CIDRS="<owner IP>/32[,<second range>]" \
#        AQUAOPS_REPO_DIR=/opt/aquaops/AQUAOPS \
#        deploy/p1/host-setup/setup-host.sh [--check]
#
#   Firewall mode (AQUAOPS_FIREWALL_MODE):
#     ufw          default, any provider: host firewall denies inbound, allows SSH from the CIDRs
#     provider-sg  the provider's security group is the only inbound filter (E2E Networks recommends
#                  security groups alone, because a firewall inside the node can conflict with them).
#                  Needs AQUAOPS_PROVIDER_SECURITY_GROUP=<name of the group attached to the node>.
#                  ufw's own rules are switched off with `ufw disable`; Docker's iptables chains,
#                  kernel forwarding and every other firewall rule are left untouched (no flush).
#                  AQUAOPS_SSH_ALLOW_CIDRS is then optional and only recorded in the log.
#
#   --check   print what would be changed and validate inputs; change nothing
#
# What it does (idempotent; safe to re-run):
#   1 preflight: Ubuntu 24.04, admin user has a non-empty authorized_keys (prevents lock-out),
#     no firewalld beside ufw, sshd_config reads sshd_config.d (provider images differ)
#   2 packages: ufw, unattended-upgrades, Docker Engine + compose plugin from Docker's apt repository
#   3 SSH: key-only, no root login, no passwords, AllowUsers <admin>; validated with `sshd -t` and the
#     effective `sshd -T` values before reload
#   4 firewall: ufw mode: deny all inbound by default, allow SSH only from AQUAOPS_SSH_ALLOW_CIDRS, allow
#     outbound. provider-sg mode: no host firewall; the provider group must allow only SSH from the owner.
#   5 automatic security updates
#   6 Docker daemon: log rotation, live-restore, no-new-privileges; journald size cap
#   7 directories with explicit owners: data (TimescaleDB uid 70, Redpanda uid 101, 0700),
#     secrets (root:docker 0750), state (admin 0750)
#   8 systemd: aquaops-p1.service (start on boot, never replays), monitor timer (5 min), backup timer (daily)
# It opens NO port other than SSH from the approved ranges. The dashboard is reached only through the
# outbound Cloudflare Tunnel. It does not create a tunnel, DNS record, domain or cloud resource.
set -euo pipefail

CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1
HERE="$(cd "$(dirname "$0")" && pwd)"
ADMIN="${AQUAOPS_ADMIN_USER:-}"
CIDRS="${AQUAOPS_SSH_ALLOW_CIDRS:-}"
FW_MODE="${AQUAOPS_FIREWALL_MODE:-ufw}"
PROVIDER_SG="${AQUAOPS_PROVIDER_SECURITY_GROUP:-}"
SSH_PORT="${AQUAOPS_SSH_PORT:-22}"
REPO_DIR="${AQUAOPS_REPO_DIR:-/opt/aquaops/AQUAOPS}"
BASE="${AQUAOPS_P1_BASE_DIR:-/srv/aquaops-p1}"
# Docker apt repository signing key fingerprint (published at https://docs.docker.com/engine/install/ubuntu/)
DOCKER_KEY_FPR="9DC858229FC7DD38854AE2D88D81803C0EBFCD88"

log() { printf '[setup-host] %s\n' "$*"; }
die() { printf '[setup-host] ERROR: %s\n' "$*" >&2; exit 1; }
run() { if [ "$CHECK" = 1 ]; then printf '[check] would run: %s\n' "$*"; else "$@"; fi; }
render() {  # render <template> <destination> <mode>
  local tmp; tmp="$(mktemp)"
  sed -e "s#@ADMIN_USER@#$ADMIN#g" -e "s#@REPO_DIR@#$REPO_DIR#g" "$1" >"$tmp"
  if [ "$CHECK" = 1 ]; then
    if [ -f "$2" ] && cmp -s "$tmp" "$2"; then log "unchanged $2"; else log "would write $2"; fi
    rm -f "$tmp"
  else
    install -m "$3" -o root -g root "$tmp" "$2"; rm -f "$tmp"; log "wrote $2"
  fi
}

# ------------------------------------------------------------------ 1 preflight
[ "$(id -u)" = 0 ] || die "run as root (sudo)"
. /etc/os-release
if [ "${ID:-}" != ubuntu ] || [ "${VERSION_ID:-}" != "24.04" ]; then
  die "tested on Ubuntu 24.04 LTS only (found ${PRETTY_NAME:-unknown})"
fi
[ -n "$ADMIN" ] || die "set AQUAOPS_ADMIN_USER to the existing non-root admin user"
id "$ADMIN" >/dev/null 2>&1 || die "user $ADMIN does not exist"
[ "$ADMIN" != root ] || die "AQUAOPS_ADMIN_USER must not be root (root login is disabled)"
home="$(getent passwd "$ADMIN" | cut -d: -f6)"
[ -s "$home/.ssh/authorized_keys" ] || die "$home/.ssh/authorized_keys is empty: add the owner's SSH public key first or you will be locked out"
case "$FW_MODE" in
  ufw)
    [ -n "$CIDRS" ] || die "set AQUAOPS_SSH_ALLOW_CIDRS (owner-approved source addresses, e.g. 198.51.100.7/32)" ;;
  provider-sg)
    [ -n "$PROVIDER_SG" ] || die "AQUAOPS_FIREWALL_MODE=provider-sg needs AQUAOPS_PROVIDER_SECURITY_GROUP=<group attached to this node, allowing only TCP $SSH_PORT from the owner>"
    [[ "$PROVIDER_SG" =~ ^[A-Za-z0-9_-]+$ ]] || die "AQUAOPS_PROVIDER_SECURITY_GROUP must be a plain group name" ;;
  *) die "AQUAOPS_FIREWALL_MODE must be ufw (default) or provider-sg" ;;
esac
cidr_list=()
[ -z "$CIDRS" ] || IFS=, read -r -a cidr_list <<<"$CIDRS"
for c in ${cidr_list[@]+"${cidr_list[@]}"}; do
  case "$c" in
    0.0.0.0/0|::/0) [ "${AQUAOPS_SSH_ALLOW_ANY:-0}" = 1 ] || die "SSH from anywhere ($c) needs AQUAOPS_SSH_ALLOW_ANY=1 (not recommended)" ;;
    */*) ;;
    *) die "CIDR '$c' needs a prefix length (e.g. /32)" ;;
  esac
done
[[ "$SSH_PORT" =~ ^[0-9]+$ ]] || die "AQUAOPS_SSH_PORT must be a number"
# Provider images differ (E2E Networks, Hetzner, ...). Fail before changing anything if the image
# would silently defeat the controls below: a second firewall manager, or an sshd_config that
# never reads the drop-in directory.
if systemctl is-active --quiet firewalld 2>/dev/null; then
  die "firewalld is active and would conflict with the ufw rules or the provider security group; disable it (systemctl disable --now firewalld) and re-run"
fi
grep -Eq '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config\.d/\*\.conf' /etc/ssh/sshd_config \
  || die "/etc/ssh/sshd_config does not Include /etc/ssh/sshd_config.d/*.conf, so the SSH hardening would be ignored"
log "admin=$ADMIN ssh_port=$SSH_PORT firewall=$FW_MODE${PROVIDER_SG:+ security_group=$PROVIDER_SG} ssh_from=${CIDRS:-<provider security group>} repo=$REPO_DIR base=$BASE check=$CHECK"

# ------------------------------------------------------------------ 2 packages
export DEBIAN_FRONTEND=noninteractive
run apt-get update -q
pkgs=(unattended-upgrades ca-certificates curl gnupg openssh-server)
[ "$FW_MODE" = ufw ] && pkgs+=(ufw)
run apt-get install -y -q "${pkgs[@]}"
if ! command -v docker >/dev/null 2>&1; then
  run install -m 0755 -d /etc/apt/keyrings
  if [ "$CHECK" = 0 ]; then
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /tmp/docker.asc
    fpr="$(gpg --show-keys --with-colons /tmp/docker.asc | awk -F: '/^fpr/ {print $10; exit}')"
    [ "$fpr" = "$DOCKER_KEY_FPR" ] || die "unexpected Docker apt key fingerprint $fpr"
    install -m 0644 /tmp/docker.asc /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
      >/etc/apt/sources.list.d/docker.list
    apt-get update -q
  fi
  run apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
run usermod -aG docker "$ADMIN"
log "note: membership of the docker group is equivalent to root on this host; only $ADMIN gets it"

# ------------------------------------------------------------------ 3 SSH
render "$HERE/files/sshd-10-aquaops.conf" /etc/ssh/sshd_config.d/10-aquaops.conf 0644
if [ "$SSH_PORT" != 22 ]; then
  run sh -c "printf 'Port %s\n' '$SSH_PORT' >/etc/ssh/sshd_config.d/09-aquaops-port.conf"
fi
# The effective values must be the hardened ones for the admin user and for root, whatever the
# provider's own sshd_config or later drop-ins say (sshd keeps the first value it reads).
verify_sshd_effective() {
  local who eff kv
  for who in "$ADMIN" root; do
    eff="$(sshd -T -C "user=$who,host=aquaops-check,addr=203.0.113.10")" || return 1
    for kv in "passwordauthentication no" "kbdinteractiveauthentication no" "permitemptypasswords no" \
              "pubkeyauthentication yes" "authenticationmethods publickey" "permitrootlogin no" "allowusers $ADMIN"; do
      grep -qx "$kv" <<<"$eff" || { log "effective sshd value for user $who is not '$kv'"; return 1; }
    done
  done
}
if [ "$CHECK" = 0 ]; then
  sshd -t || die "sshd configuration test failed; NOT reloading (fix /etc/ssh/sshd_config.d/10-aquaops.conf)"
  verify_sshd_effective || die "effective sshd settings are not hardened (another sshd_config entry wins); NOT reloading"
  systemctl reload ssh || systemctl reload sshd
fi

# ------------------------------------------------------------------ 4 firewall (inbound deny by default)
if [ "$FW_MODE" = ufw ]; then
  run ufw default deny incoming
  run ufw default allow outgoing
  run ufw default deny routed
  for c in "${cidr_list[@]}"; do run ufw allow from "$c" to any port "$SSH_PORT" proto tcp comment "aquaops ssh"; done
  run ufw --force enable
  log "Docker-published ports bypass UFW: the P1 compose file publishes none, and the monitor fails if any appears"
else
  # provider-sg: only ufw's own rule set is switched off. No iptables/nftables flush, no change to
  # Docker's chains, net.ipv4.ip_forward or any other kernel setting.
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
    run ufw --force disable
  else
    log "ufw is not active; nothing to switch off"
  fi
  log "inbound filtering is the provider security group '$PROVIDER_SG' only: it must allow TCP $SSH_PORT from the owner's /32 and nothing else, and be the only group on the node"
  log "the P1 compose file publishes no host port, and the monitor fails if any appears"
fi

# ------------------------------------------------------------------ 5 automatic security updates
render "$HERE/files/20auto-upgrades" /etc/apt/apt.conf.d/20auto-upgrades 0644
render "$HERE/files/52aquaops-unattended-upgrades" /etc/apt/apt.conf.d/52aquaops-unattended-upgrades 0644
run systemctl enable --now unattended-upgrades

# ------------------------------------------------------------------ 6 Docker daemon + journald
run install -d -m 0755 /etc/docker /etc/systemd/journald.conf.d
render "$HERE/files/daemon.json" /etc/docker/daemon.json 0644
render "$HERE/files/journald-aquaops.conf" /etc/systemd/journald.conf.d/aquaops.conf 0644
run systemctl restart systemd-journald
run systemctl enable docker
run systemctl restart docker

# ------------------------------------------------------------------ 7 directories with explicit owners
run install -d -m 0755 -o root -g root "$BASE" "$BASE/data"
run install -d -m 0700 -o 70 -g 70 "$BASE/data/timescaledb"      # postgres in timescale/timescaledb
run install -d -m 0700 -o 101 -g 101 "$BASE/data/redpanda"       # redpanda in redpandadata/redpanda
run install -d -m 0750 -o root -g docker "$BASE/secrets"
run install -d -m 0750 -o "$ADMIN" -g "$ADMIN" "$BASE/state" "$BASE/state/backups" "$BASE/state/reports"

# ------------------------------------------------------------------ 8 systemd units
for u in aquaops-p1.service aquaops-p1-monitor.service aquaops-p1-monitor.timer aquaops-p1-backup.service aquaops-p1-backup.timer; do
  render "$HERE/files/$u" "/etc/systemd/system/$u" 0644
done
run systemctl daemon-reload
run systemctl enable aquaops-p1.service aquaops-p1-monitor.timer aquaops-p1-backup.timer
log "units enabled; aquaops-p1.service starts the stack on boot once deploy/p1/.env.public and the secrets exist"
# Without a host firewall, every non-loopback listener is reachable wherever the security group allows.
# Print them so the owner can confirm that only sshd remains.
if [ "$CHECK" = 0 ] && command -v ss >/dev/null 2>&1; then
  ext="$(ss -Hltnup 2>/dev/null | awk '$5 !~ /^(127\.|\[::1\]|\[::ffff:127\.)/' || true)"
  log "non-loopback listeners (expected: sshd on port $SSH_PORT only):"
  printf '%s\n' "${ext:-  none}"
fi
log "done. Next: deploy/p1/README.md, section 'First deployment'."
