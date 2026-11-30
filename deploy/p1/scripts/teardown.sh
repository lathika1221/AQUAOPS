#!/usr/bin/env bash
# Tear down the AQUAOPS P1 public demonstration on this host.
#
#   deploy/p1/scripts/teardown.sh --plan                       show what would be removed (default; changes nothing)
#   deploy/p1/scripts/teardown.sh --stop                       stop and remove containers and networks; keep data
#   deploy/p1/scripts/teardown.sh --purge --confirm aquaops-public
#                                                              also delete the database/broker data, the
#                                                              secrets, the state directory and local images
#
# This script only touches this host. Provider-side resources are removed by the owner by hand, in
# this order (see docs/P1_PUBLIC_DEPLOYMENT.md, "Teardown"): Cloudflare public hostname route and
# DNS record -> Cloudflare tunnel (revokes its token) -> VM and its disks/snapshots/backups at the
# hosting provider -> domain (only if it was bought for this demo).
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"

mode="${1:---plan}"; confirm=""; [ "${2:-}" = "--confirm" ] && confirm="${3:-}"
plan() {
  echo "containers:"; dc --profile tunnel --profile init ps -a --format '  {{.Name}} ({{.Status}})' || true
  echo "images:      aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public} (local build)"
  echo "data:        $AQUAOPS_P1_DATA_ROOT/timescaledb  $AQUAOPS_P1_DATA_ROOT/redpanda"
  echo "secrets:     $AQUAOPS_P1_SECRETS_DIR"
  echo "state:       $AQUAOPS_P1_STATE_DIR (validation reports and BACKUPS: copy them off the host first if needed)"
  echo "provider:    Cloudflare route/DNS record, tunnel, VM, domain: removed by the owner, not by this script"
}
wipe_dir() {  # delete the contents of a data directory from a throwaway container (handles uid 70/101 files)
  local d="$1"
  [ -d "$d" ] || return 0
  case "$d" in /*/*) ;; *) die "refusing to wipe $d (expected an absolute path at least two levels deep)" ;; esac
  docker run --rm --network none -v "$d:/wipe" "timescale/timescaledb:2.30.2-pg17" \
    sh -c 'find /wipe -mindepth 1 -delete' && rmdir "$d"
  log "deleted $d"
}

case "$mode" in
  --plan) plan ;;
  --stop)
    dc --profile tunnel --profile init down --remove-orphans
    log "stopped; data kept in $AQUAOPS_P1_DATA_ROOT" ;;
  --purge)
    [ "$confirm" = "$P1_PROJECT" ] || { plan; die "purge deletes all data and secrets: rerun with --purge --confirm $P1_PROJECT"; }
    plan
    dc --profile tunnel --profile init down --volumes --remove-orphans
    wipe_dir "$AQUAOPS_P1_DATA_ROOT/timescaledb"
    wipe_dir "$AQUAOPS_P1_DATA_ROOT/redpanda"
    for d in "$AQUAOPS_P1_SECRETS_DIR" "$AQUAOPS_P1_STATE_DIR"; do
      case "$d" in /*/*) ;; *) die "refusing to delete $d (expected an absolute path at least two levels deep)" ;; esac
      rm -rf -- "$d"; log "deleted $d"
    done
    docker image rm "aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public}" >/dev/null 2>&1 || true
    log "host teardown complete. Remaining owner steps: Cloudflare route + DNS record, tunnel, VM, domain." ;;
  *) sed -n '2,13p' "$0"; exit 2 ;;
esac
