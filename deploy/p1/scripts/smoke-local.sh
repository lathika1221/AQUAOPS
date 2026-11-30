#!/usr/bin/env bash
# Local smoke test of the P1 public deployment. Needs Docker only: no Cloudflare account, no domain,
# no VM. Uses a throwaway base directory and its own env file, so it never touches a real host setup.
#
#   deploy/p1/scripts/smoke-local.sh            one stream-month (744 events), ~3 minutes
#   deploy/p1/scripts/smoke-local.sh --full     the complete 105,408-event initialization
#   deploy/p1/scripts/smoke-local.sh --keep     leave the stack running afterwards (default: stop it)
#
# Checks: compose config, no published host ports, internal network isolation, migrations + public
# role, one-time replay, DB-enforced read-only public role, dashboard health, init guard on a second
# run, restart without replay, validation report written.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SCOPE=(--smoke); KEEP=0
for a in "$@"; do case "$a" in --full) SCOPE=() ;; --keep) KEEP=1 ;; *) sed -n '2,12p' "$0"; exit 2 ;; esac; done

BASE="${AQUAOPS_P1_SMOKE_BASE:-$(mktemp -d "${TMPDIR:-/tmp}/aquaops-p1-smoke.XXXXXX")}"
ENVF="$BASE/env.public"
SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo"
mkdir -p "$BASE/data" "$BASE/state"      # owned by the caller; only the two data dirs get container owners
$SUDO install -d -m 0700 -o 70 -g 70 "$BASE/data/timescaledb"
$SUDO install -d -m 0700 -o 101 -g 101 "$BASE/data/redpanda"
sed -e "s#^AQUAOPS_P1_DATA_ROOT=.*#AQUAOPS_P1_DATA_ROOT=$BASE/data#" \
    -e "s#^AQUAOPS_P1_SECRETS_DIR=.*#AQUAOPS_P1_SECRETS_DIR=$BASE/secrets#" \
    -e "s#^AQUAOPS_P1_STATE_DIR=.*#AQUAOPS_P1_STATE_DIR=$BASE/state#" \
    -e "s#^AQUAOPS_UID=.*#AQUAOPS_UID=$(id -u)#" -e "s#^AQUAOPS_GID=.*#AQUAOPS_GID=$(id -g)#" \
    "$HERE/../.env.public.example" >"$ENVF"
export AQUAOPS_P1_ENV_FILE="$ENVF" AQUAOPS_P1_PROJECT="${AQUAOPS_P1_PROJECT:-aquaops-public-smoke}"
# shellcheck source=deploy/p1/scripts/lib.sh
. "$HERE/lib.sh"
"$HERE/gen-secrets.sh"

log "smoke: compose configuration"
dc --profile init --profile tunnel config -q
dc --profile init --profile tunnel config --format json | python3 -c '
import json, sys
c = json.load(sys.stdin)
bad = [n for n, s in c["services"].items() if s.get("ports")]
assert not bad, f"services publish ports: {bad}"
assert c["networks"]["internal"].get("internal") is True
for n in ("timescaledb", "redpanda", "consumer", "migrate", "replay"):
    assert set(c["services"][n].get("networks", {})) == {"internal"}, n
assert set(c["services"]["cloudflared"]["networks"]) == {"edge"}
print("compose: no published ports; databases, broker and consumer on the internal network only")'

log "smoke: build"
"$HERE/p1.sh" build
log "smoke: first initialization"
"$HERE/init.sh" "${SCOPE[@]}"
log "smoke: second initialization must skip the replay"
"$HERE/init.sh" "${SCOPE[@]}" >"$BASE/second-init.log" 2>&1 || { cat "$BASE/second-init.log"; die "second init failed"; }
grep -q "initial replay SKIPPED" "$BASE/second-init.log" || die "init guard did not skip the replay"
log "smoke: restart without replay"
before="$(sql_value 'SELECT count(*) FROM replay_runs')"
"$HERE/p1.sh" stop >/dev/null
"$HERE/p1.sh" up
after="$(sql_value 'SELECT count(*) FROM replay_runs')"
[ "$before" = "$after" ] || die "a restart started a replay ($before -> $after replay runs)"
"$HERE/p1.sh" exposure
log "smoke: internal services unreachable from the edge network"
docker run --rm --network "${P1_PROJECT}_edge" "aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public}" python -c '
import socket
for host, port in (("timescaledb", 5432), ("redpanda", 9092), ("redpanda", 9644), ("consumer", 22)):
    try:
        socket.create_connection((host, port), timeout=3).close()
        raise SystemExit(f"{host}:{port} reachable from the edge network")
    except OSError:
        pass
socket.create_connection(("dashboard", 8501), timeout=3).close()
print("edge network: only the dashboard (8501) is reachable")'
ls "$AQUAOPS_P1_STATE_DIR"/reports/p1-validation-*.md >/dev/null || die "no validation report"
log "smoke: PASSED (report: $(find "$AQUAOPS_P1_STATE_DIR/reports" -name 'p1-validation-*.md' | sort | tail -1))"
if [ "$KEEP" = 0 ]; then "$HERE/teardown.sh" --stop; fi
