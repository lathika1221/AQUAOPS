#!/usr/bin/env bash
# AQUAOPS P1 host health check, run every 5 minutes by aquaops-p1-monitor.timer.
# Writes one line to the journal (tag aquaops-p1) and exits non-zero on a problem, so
#   journalctl -t aquaops-p1 -p warning      lists every problem, and
#   systemctl --failed                        shows aquaops-p1-monitor.service while one persists.
# Thresholds: AQUAOPS_P1_DISK_MAX_PCT (default 80), AQUAOPS_P1_MEM_MIN_AVAIL_PCT (default 10).
# It also restarts a long-running service that is not running (for example after `docker kill`).
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/../scripts/lib.sh"

problems=()
DISK_MAX="${AQUAOPS_P1_DISK_MAX_PCT:-80}"
MEM_MIN="${AQUAOPS_P1_MEM_MIN_AVAIL_PCT:-10}"

for path in / "$AQUAOPS_P1_DATA_ROOT"; do
  pct="$(df -P "$path" | awk 'NR==2 {gsub("%", "", $5); print $5}')"
  [ "$pct" -le "$DISK_MAX" ] || problems+=("disk $path ${pct}% used (> ${DISK_MAX}%)")
done
avail="$(awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END {printf "%d", a * 100 / t}' /proc/meminfo)"
[ "$avail" -ge "$MEM_MIN" ] || problems+=("memory available ${avail}% (< ${MEM_MIN}%)")

for svc in timescaledb redpanda consumer dashboard; do
  cid="$(dc ps -a -q "$svc" 2>/dev/null || true)"
  state="$( [ -n "$cid" ] && docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$cid" || echo missing)"
  case "$state" in
    "running healthy") ;;
    "running starting") ;;
    *) problems+=("$svc: $state"); restart_needed=1 ;;
  esac
done
if [ "${AQUAOPS_P1_TUNNEL:-0}" = "1" ]; then
  cid="$(dc --profile tunnel ps -a -q cloudflared 2>/dev/null || true)"
  state="$( [ -n "$cid" ] && docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$cid" || echo missing)"
  [ "$state" = "running healthy" ] || { problems+=("cloudflared: $state"); restart_needed=1; }
fi
ports="$(published_ports)"
if [ -n "$ports" ] && [ -z "$AQUAOPS_P1_EXTRA_COMPOSE" ]; then problems+=("published host ports: $ports"); fi

if [ "${restart_needed:-0}" = 1 ] && [ "${AQUAOPS_P1_MONITOR_NO_RESTART:-0}" != 1 ]; then
  "$(dirname "$0")/../scripts/p1.sh" up >/dev/null 2>&1 && problems+=("restarted the stack with p1.sh up") \
    || problems+=("p1.sh up FAILED")
fi

if [ "${#problems[@]}" -eq 0 ]; then
  logger -t aquaops-p1 -p user.info "ok: disk <= ${DISK_MAX}%, memory available ${avail}%, containers healthy, no published ports" 2>/dev/null || true
  echo "ok"
else
  msg="$(printf '%s; ' "${problems[@]}")"; msg="${msg%; }"
  logger -t aquaops-p1 -p user.warning "PROBLEM: $msg" 2>/dev/null || true
  echo "PROBLEM: $msg" >&2
  exit 1
fi
