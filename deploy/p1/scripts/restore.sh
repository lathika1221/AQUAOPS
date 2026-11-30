#!/usr/bin/env bash
# Restore the P1 public demonstration database from a backup.sh dump. REPLACES the current database.
#
#   deploy/p1/scripts/restore.sh <path/to/aquaops-<UTC>.dump> --confirm aquaops-public
#
# Steps: verify checksum -> stop consumer/dashboard/tunnel -> recreate the database ->
# timescaledb_pre_restore -> pg_restore -> timescaledb_post_restore -> migrations + roles (no-op on
# the same schema; recreates login users on a new host) -> delete the consumer group (re-read from the
# earliest retained offset, deduplicated by the restored checkpoints) -> start -> verify row counts.
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"

DUMP="${1:-}"; [ "${2:-}" = "--confirm" ] && CONFIRM="${3:-}" || CONFIRM=""
[ -f "$DUMP" ] || die "usage: restore.sh <dump> --confirm $P1_PROJECT"
[ "$CONFIRM" = "$P1_PROJECT" ] || die "restore replaces the database: add --confirm $P1_PROJECT"
require_secrets; require_dirs

if [ -f "$DUMP.sha256" ]; then
  ( cd "$(dirname "$DUMP")" && sha256sum -c "$(basename "$DUMP").sha256" ) || die "checksum mismatch for $DUMP"
else
  log "WARNING: no $DUMP.sha256; restoring without checksum verification"
fi

log "stopping consumer, dashboard and tunnel"
dc --profile tunnel stop consumer dashboard cloudflared >/dev/null 2>&1 || true
dc up -d --wait timescaledb redpanda

log "recreating database $AQUAOPS_DB_NAME"
psql_owner postgres <<SQL
DROP DATABASE IF EXISTS "$AQUAOPS_DB_NAME" WITH (FORCE);
CREATE DATABASE "$AQUAOPS_DB_NAME" OWNER "$AQUAOPS_DB_OWNER_USER";
SQL
# group roles are cluster objects referenced by the dump's GRANTs; create them first on a new host
psql_owner <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_writer') THEN CREATE ROLE aquaops_writer NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_dashboard') THEN CREATE ROLE aquaops_dashboard NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_public_reader') THEN
    CREATE ROLE aquaops_public_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; END IF;
END $$;
CREATE EXTENSION IF NOT EXISTS timescaledb;
SELECT timescaledb_pre_restore();
SQL

log "pg_restore"
dc exec -T timescaledb pg_restore -U "$AQUAOPS_DB_OWNER_USER" -d "$AQUAOPS_DB_NAME" --no-owner --role="$AQUAOPS_DB_OWNER_USER" \
  --exit-on-error <"$DUMP" || {
  printf '%s\n' "SELECT timescaledb_post_restore();" | psql_owner >/dev/null || true
  die "pg_restore failed"
}
printf '%s\n' "SELECT timescaledb_post_restore();" | psql_owner >/dev/null

if [ -f "$DUMP.json" ]; then
  want="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["telemetry_events"], d["anomaly_scores"], d["anomaly_incidents"])' "$DUMP.json")"
  got="$(printf '%s\n' "SELECT (SELECT count(*) FROM telemetry_events) || ' ' || (SELECT count(*) FROM anomaly_scores) || ' ' || (SELECT count(*) FROM anomaly_incidents)" | psql_owner)"
  [ "$want" = "$got" ] || die "restored counts ($got) differ from the backup manifest ($want)"
  log "restored counts match the backup: telemetry scores incidents = $got"
fi

log "migrations and login users"
dc run --rm migrate

# Deleting the consumer group makes the consumer start again from the earliest retained offset
# (auto.offset.reset=earliest). Events already in the restored database are recognised as duplicates
# by the restored checkpoints, and events newer than the backup are processed again, so the
# database converges to the state of the topic.
dc exec -T redpanda rpk group delete "${AQUAOPS_CONSUMER_GROUP:-aquaops-stream-v1}" >/dev/null 2>&1 || true

stack_up
log "counts after the consumer restarted: $(sql_value "SELECT (SELECT count(*) FROM telemetry_events) || ',' || (SELECT count(*) FROM anomaly_scores)")"
log "dashboard health: $(dashboard_health)"
