#!/usr/bin/env bash
# Logical backup of the P1 public demonstration database (TimescaleDB is the system of record;
# the Redpanda log is transient and can be regenerated from the committed data with init.sh --reset).
#
#   deploy/p1/scripts/backup.sh            -> $AQUAOPS_P1_STATE_DIR/backups/aquaops-<UTC>.dump (+ .sha256, .json)
#
# Keeps the newest $AQUAOPS_P1_BACKUP_KEEP backups (default 7). Copy backups off the host yourself
# (for example to an object-storage bucket the owner controls); this script never uploads anything.
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"
require_dirs

TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$AQUAOPS_P1_STATE_DIR/backups/aquaops-$TS.dump"
umask 077
log "dumping $AQUAOPS_DB_NAME (custom format)"
dc exec -T timescaledb pg_dump -U "$AQUAOPS_DB_OWNER_USER" -d "$AQUAOPS_DB_NAME" -Fc >"$OUT.partial"
mv "$OUT.partial" "$OUT"
( cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" >"$(basename "$OUT").sha256" )
# row counts at backup time, so restore.sh can verify the restored database
printf '%s\n' "SELECT json_build_object('telemetry_events', (SELECT count(*) FROM telemetry_events),
  'anomaly_scores', (SELECT count(*) FROM anomaly_scores), 'anomaly_incidents', (SELECT count(*) FROM anomaly_incidents),
  'schema_migrations', (SELECT max(version) FROM schema_migrations),
  'timescaledb', (SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'))" | psql_owner >"$OUT.json"
log "backup: $OUT ($(du -h "$OUT" | cut -f1)); counts $(cat "$OUT.json")"

KEEP="${AQUAOPS_P1_BACKUP_KEEP:-7}"
# names embed the UTC timestamp, so reverse name order is newest first
mapfile -t old < <(find "$AQUAOPS_P1_STATE_DIR/backups" -maxdepth 1 -name 'aquaops-*.dump' | sort -r | tail -n +"$((KEEP + 1))")
for f in "${old[@]}"; do
  rm -f -- "$f" "$f.sha256" "$f.json"
  log "pruned old backup $(basename "$f")"
done
