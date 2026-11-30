#!/usr/bin/env bash
# Day-to-day control of the AQUAOPS P1 public demonstration stack. Never replays data.
#
#   deploy/p1/scripts/p1.sh build        build the application image from the checked-out commit
#   deploy/p1/scripts/p1.sh up           start or restart (migrations are idempotent; no replay)
#   deploy/p1/scripts/p1.sh stop         stop containers, keep data
#   deploy/p1/scripts/p1.sh status       containers, health, row counts, exposure check
#   deploy/p1/scripts/p1.sh exposure     fail if any container publishes a host port
#   deploy/p1/scripts/p1.sh logs [svc]   follow logs
#
# Set AQUAOPS_P1_TUNNEL=1 (in .env.public) to also start cloudflared once the token file is filled.
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"

cmd="${1:-status}"; [ $# -gt 0 ] && shift
case "$cmd" in
  build)
    build_image; log "built aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public} from $(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)" ;;
  up)
    require_secrets; require_dirs
    if [ "${AQUAOPS_P1_TUNNEL:-0}" = "1" ] && [ ! -s "$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token" ]; then
      die "AQUAOPS_P1_TUNNEL=1 but the tunnel token file is empty"
    fi
    stack_up
    log "stack up; dashboard health: $(dashboard_health)" ;;
  stop)
    dc --profile tunnel --profile init stop ;;
  status)
    dc --profile tunnel ps
    echo "dashboard health: $(dashboard_health 2>/dev/null || echo unavailable)"
    echo "telemetry rows:   $(sql_value 'SELECT count(*) FROM telemetry_events' 2>/dev/null || echo '?')"
    echo "anomaly scores:   $(sql_value 'SELECT count(*) FROM anomaly_scores' 2>/dev/null || echo '?')"
    p="$(published_ports)"; echo "published host ports: ${p:-none}" ;;
  exposure)
    p="$(published_ports)"
    if [ -n "$p" ] && [ -z "$AQUAOPS_P1_EXTRA_COMPOSE" ]; then die "containers publish host ports: $p"; fi
    log "no host ports published${p:+ except the explicit preview override: $p}" ;;
  logs)
    dc --profile tunnel logs -f --tail 200 "$@" ;;
  *)
    sed -n '2,13p' "$0"; exit 2 ;;
esac
