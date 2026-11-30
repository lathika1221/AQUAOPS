# shellcheck shell=bash
# Shared helpers for the AQUAOPS P1 public deployment scripts. Source it; do not execute it.
#
# Settings come from deploy/p1/.env.public (override with AQUAOPS_P1_ENV_FILE). That file holds
# non-secret settings only; passwords are files in AQUAOPS_P1_SECRETS_DIR.
set -euo pipefail

P1_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="$(cd "$P1_DIR/../.." && pwd)"
P1_ENV_FILE="${AQUAOPS_P1_ENV_FILE:-$P1_DIR/.env.public}"
P1_PROJECT="${AQUAOPS_P1_PROJECT:-aquaops-public}"   # compose project name (the smoke test uses its own)

[ -f "$P1_ENV_FILE" ] || { echo "missing $P1_ENV_FILE (copy deploy/p1/.env.public.example and edit it)" >&2; exit 2; }
set -a
# shellcheck disable=SC1090
. "$P1_ENV_FILE"
set +a
: "${AQUAOPS_P1_DATA_ROOT:?set in $P1_ENV_FILE}" "${AQUAOPS_P1_SECRETS_DIR:?set in $P1_ENV_FILE}"
: "${AQUAOPS_P1_STATE_DIR:?set in $P1_ENV_FILE}" "${AQUAOPS_DB_OWNER_USER:?set in $P1_ENV_FILE}"
AQUAOPS_DB_NAME="${AQUAOPS_DB_NAME:-aquaops}"
AQUAOPS_P1_EXPECTED_EVENTS="${AQUAOPS_P1_EXPECTED_EVENTS:-105408}"
# extra compose files (for example deploy/p1/compose.preview.yaml), colon separated
AQUAOPS_P1_EXTRA_COMPOSE="${AQUAOPS_P1_EXTRA_COMPOSE:-}"

log() { printf '%s  %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

dc() {
  local files=(-f "$P1_DIR/compose.public.yaml") f
  if [ -n "$AQUAOPS_P1_EXTRA_COMPOSE" ]; then
    IFS=: read -r -a extra <<<"$AQUAOPS_P1_EXTRA_COMPOSE"
    for f in "${extra[@]}"; do files+=(-f "$f"); done
  fi
  docker compose --project-name "$P1_PROJECT" --project-directory "$P1_DIR" --env-file "$P1_ENV_FILE" "${files[@]}" "$@"
}

# psql as the database owner over the container's local socket (no password leaves the container).
# SQL is passed on stdin, never as a command-line argument.
psql_owner() { dc exec -T timescaledb psql -X -v ON_ERROR_STOP=1 -U "$AQUAOPS_DB_OWNER_USER" -d "${1:-$AQUAOPS_DB_NAME}" -qtA; }

sql_value() { printf '%s\n' "$1" | psql_owner | tr -d '[:space:]'; }

require_secrets() {
  local s
  for s in db_owner_password db_app_password db_public_password; do
    [ -s "$AQUAOPS_P1_SECRETS_DIR/$s" ] || die "secret $AQUAOPS_P1_SECRETS_DIR/$s is missing or empty (run deploy/p1/scripts/gen-secrets.sh)"
  done
  # compose resolves every declared secret file; an empty tunnel token is fine until the tunnel is enabled
  [ -e "$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token" ] || die "missing $AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token (gen-secrets.sh creates an empty one)"
}

require_dirs() {
  local d
  for d in "$AQUAOPS_P1_DATA_ROOT/timescaledb" "$AQUAOPS_P1_DATA_ROOT/redpanda"; do
    [ -d "$d" ] || die "missing data directory $d (run deploy/p1/host-setup/setup-host.sh or create it with the documented owner)"
  done
  mkdir -p "$AQUAOPS_P1_STATE_DIR/reports" "$AQUAOPS_P1_STATE_DIR/backups"
}

build_image() {
  local args=()
  [ -n "${AQUAOPS_EXTRA_CA:-}" ] && args=(--secret "id=extra_ca,src=${AQUAOPS_EXTRA_CA}")
  DOCKER_BUILDKIT=1 docker build -q "${args[@]}" -t "aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public}" \
    -f "$REPO_DIR/docker/Dockerfile" "$REPO_DIR" >/dev/null
}

# Start the long-running services. Never starts the replay (profile "init").
stack_up() {
  dc up -d --wait timescaledb redpanda
  dc run --rm migrate
  local svc=(consumer dashboard)
  [ "${AQUAOPS_P1_TUNNEL:-0}" = "1" ] && svc+=(cloudflared)
  dc --profile tunnel up -d --wait --no-deps "${svc[@]}"
}

dashboard_health() {
  dc exec -T dashboard python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=5).read().decode())"
}

# Host ports published by any container of this project (must be empty except an explicit preview override).
published_ports() {
  docker ps --filter "label=com.docker.compose.project=$P1_PROJECT" --format '{{.Names}} {{.Ports}}' | awk '$2 ~ /->/ {print}'
}
