#!/usr/bin/env bash
# Capture LOCAL VALIDATION evidence from a running, initialized P1 read-only stack (local Docker only).
#
#   deploy/p1/scripts/demo-evidence.sh <out-dir> --confirm <compose project>   all checks (07 replaces the database)
#   deploy/p1/scripts/demo-evidence.sh <out-dir> --skip-restore [--skip-replay]  read-mostly checks, no restore
#
# Run it after the stack holds the full synthetic dataset (see docs/LOCAL_DEMO_RUNBOOK.md). It uses the
# same settings as the other deploy/p1 scripts (AQUAOPS_P1_ENV_FILE, AQUAOPS_P1_PROJECT) and writes one
# text file per check plus SUMMARY.md into <out-dir>. Every check reads real command output; nothing is
# typed in by hand. All data are SIMULATED (synthetic = true).
#
# Checks (each PASS or FAIL in SUMMARY.md):
#   01 service status and container health      05 replay idempotency (full second replay, same rows)
#   02 synthetic dataset record counts          06 restart and recovery (consumer crash, DB restart, stack restart)
#   03 database role permissions (catalogue)    07 backup and restore (counts and fingerprints match)
#   04 read-only behaviour (live write attempts as the public dashboard user)
#
# Changes data only in step 07, which REPLACES the database with its own fresh backup (same content).
# Never prints passwords: they stay in the secrets directory and inside the containers.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=deploy/p1/scripts/lib.sh
. "$HERE/lib.sh"

OUT="${1:-}"; [ -n "$OUT" ] || { sed -n '2,19p' "$0"; exit 2; }; shift
SKIP_REPLAY=0; SKIP_RESTORE=0; CONFIRM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-replay) SKIP_REPLAY=1 ;;
    --skip-restore) SKIP_RESTORE=1 ;;
    --confirm) CONFIRM="${2:-}"; shift ;;
    *) die "unknown option $1" ;;
  esac
  shift
done
if [ "$SKIP_RESTORE" = 0 ] && [ "$CONFIRM" != "$P1_PROJECT" ]; then
  die "check 07 drops and restores the database: add --confirm $P1_PROJECT (or use --skip-restore)"
fi
mkdir -p "$OUT"
require_secrets; require_dirs
EXPECTED="$AQUAOPS_P1_EXPECTED_EVENTS"
LABEL="LOCAL VALIDATION / SYNTHETIC DATA. Local Docker on one machine; not a cloud deployment."
RESULTS=()
pass() { RESULTS+=("| $1 | PASS | $2 |"); log "PASS $1: $2"; }
fail() { RESULTS+=("| $1 | **FAIL** | $2 |"); log "FAIL $1: $2"; }
hdr() { printf '# %s\n# %s\n# generated %s, commit %s, compose project %s\n\n' "$1" "$LABEL" \
          "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)" "$P1_PROJECT"; }

# telemetry,scores,incidents counts and order-independent content fingerprints (score_time and other
# wall-clock columns are excluded, so a replay that changed nothing gives identical fingerprints)
STATE_SQL="SELECT (SELECT count(*) FROM telemetry_events) || ' ' || (SELECT count(*) FROM anomaly_scores) || ' ' ||
  (SELECT count(*) FROM anomaly_incidents) || ' ' ||
  (SELECT md5(string_agg(event_id || '|' || event_time, ',' ORDER BY event_id, event_time)) FROM telemetry_events) || ' ' ||
  (SELECT md5(string_agg(event_id || '|' || detector_version || '|' || coalesce(anomaly_score::text, 'null') || '|' || alarm,
          ',' ORDER BY event_id, detector_version, event_time)) FROM anomaly_scores) || ' ' ||
  (SELECT coalesce(md5(string_agg(incident_id || '|' || status || '|' || hours_active, ',' ORDER BY incident_id)), 'none')
     FROM anomaly_incidents)"
state() { printf '%s\n' "$STATE_SQL" | psql_owner | tr -s '[:space:]' ' ' | sed 's/ $//'; }
show_state() { local s; read -r -a s <<<"$1"; printf 'telemetry_events=%s anomaly_scores=%s anomaly_incidents=%s\ntelemetry_md5=%s\nscores_md5=%s\nincidents_md5=%s\n' "${s[@]}"; }
lag() { dc exec -T redpanda rpk group describe "${AQUAOPS_CONSUMER_GROUP:-aquaops-stream-v1}" 2>/dev/null | awk '$1=="TOTAL-LAG"{print $2}'; }
wait_caught_up() {   # consumer lag 0 for two consecutive checks
  local _ ok=0 l
  for _ in $(seq 1 360); do
    l="$(lag)"; if [ "$l" = "0" ]; then ok=$((ok + 1)); [ $ok -ge 2 ] && return 0; else ok=0; fi; sleep 5
  done
  return 1
}
wait_healthy() {   # $1 = service
  local _ st
  for _ in $(seq 1 60); do
    st="$(docker inspect -f '{{.State.Health.Status}}' "${P1_PROJECT}-$1-1" 2>/dev/null || echo missing)"
    [ "$st" = healthy ] && return 0; sleep 3
  done
  return 1
}

# ---------------------------------------------------------------- 01 service status and health
F="$OUT/01_service_status.txt"
{ hdr "01 service status and container health"
  echo "\$ deploy/p1/scripts/p1.sh status"; "$HERE/p1.sh" status 2>&1
  echo; echo "\$ docker ps (this compose project)"
  docker ps -a --filter "label=com.docker.compose.project=$P1_PROJECT" --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
  echo; echo "\$ docker inspect health"
  for s in timescaledb redpanda consumer dashboard; do
    printf '%-12s %s\n' "$s" "$(docker inspect -f '{{.State.Status}} health={{.State.Health.Status}} restarts={{.RestartCount}}' "${P1_PROJECT}-$s-1")"
  done
  echo; echo "\$ redpanda cluster health"; dc exec -T redpanda rpk cluster health
  echo; echo "\$ docker version / compose version"; docker version --format 'engine {{.Server.Version}} client {{.Client.Version}}'; docker compose version
} >"$F" 2>&1
unhealthy="$(awk '$1 ~ /^(timescaledb|redpanda|consumer|dashboard)$/ && $3 ~ /^health=/ && $3 != "health=healthy" {n++} END {print n+0}' "$F")"
# Published ports: none, or (with the compose.preview.yaml override) the dashboard on the loopback address only.
PUB="$(published_ports)"
EXPOSED="$(printf '%s\n' "$PUB" | tr ' ,' '\n' | grep -- '->' | grep -v '^127\.0\.0\.1:' || true)"
if [ -z "$PUB" ]; then PUBNOTE="no host ports published"
else PUBNOTE="only loopback preview published ($(printf '%s' "$PUB" | awk '{print $2}' | paste -sd ' ' -))"; fi
if [ "$unhealthy" = 0 ] && [ -z "$EXPOSED" ] && { [ -z "$PUB" ] || [ -n "$AQUAOPS_P1_EXTRA_COMPOSE" ]; }; then pass "01 services" "4/4 long-running services healthy; $PUBNOTE"
else fail "01 services" "unhealthy services: $unhealthy, or a host port is published (see $(basename "$F"))"; fi

# ---------------------------------------------------------------- 02 dataset record counts
F="$OUT/02_dataset_counts.txt"
{ hdr "02 synthetic dataset record counts (expected $EXPECTED events = 3 sites x 2 modes x 2 datasets x 8,784 h)"
  psql_owner <<'SQL'
SELECT 'facility_id|cooling_mode|telemetry|scores|first_event|last_event';
SELECT t.facility_id || '|' || t.cooling_mode || '|' || t.n || '|' || coalesce(s.n, 0) || '|' || t.lo || '|' || t.hi
FROM (SELECT facility_id, cooling_mode, count(*) n, min(event_time)::date lo, max(event_time)::date hi FROM telemetry_events GROUP BY 1, 2) t
LEFT JOIN (SELECT facility_id, cooling_mode, count(*) n FROM anomaly_scores GROUP BY 1, 2) s USING (facility_id, cooling_mode)
ORDER BY t.facility_id, t.cooling_mode;
SQL
  echo; psql_owner <<'SQL'
SELECT 'total telemetry_events: ' || count(*) FROM telemetry_events;
SELECT 'total anomaly_scores:   ' || count(*) FROM anomaly_scores;
SELECT 'alarm scores:           ' || count(*) FROM anomaly_scores WHERE alarm;
SELECT 'non-synthetic rows (must be 0): ' || (SELECT count(*) FROM telemetry_events WHERE NOT synthetic) + (SELECT count(*) FROM anomaly_scores WHERE NOT synthetic);
SELECT 'incidents ' || status || ': ' || count(*) FROM anomaly_incidents GROUP BY status ORDER BY status;
SELECT 'data-quality events ' || category || ': ' || count(*) FROM data_quality_events GROUP BY category ORDER BY category;
SELECT 'replay run ' || replay_id || ': ' || status || ', published ' || coalesce(events_published, 0) FROM replay_runs ORDER BY started_at;
SELECT 'schema migrations: ' || string_agg(version::text, ', ' ORDER BY version) FROM schema_migrations;
SQL
} >"$F" 2>&1
read -r T S _ <<<"$(state)"
NS="$(sql_value "SELECT (SELECT count(*) FROM telemetry_events WHERE NOT synthetic) + (SELECT count(*) FROM anomaly_scores WHERE NOT synthetic)")"
if [ "$T" = "$EXPECTED" ] && [ "$S" = "$EXPECTED" ] && [ "$NS" = 0 ]; then pass "02 dataset" "$T telemetry events and $S scores (expected $EXPECTED); 0 non-synthetic rows"
else fail "02 dataset" "telemetry $T, scores $S, non-synthetic $NS (expected $EXPECTED, $EXPECTED, 0)"; fi

# ---------------------------------------------------------------- 03 role permissions (catalogue)
F="$OUT/03_db_permissions.txt"
{ hdr "03 database roles and privileges (from the PostgreSQL catalogue)"
  psql_owner <<'SQL'
SELECT 'role|login|superuser|createdb|createrole|bypassrls|member_of';
SELECT r.rolname || '|' || r.rolcanlogin || '|' || r.rolsuper || '|' || r.rolcreatedb || '|' || r.rolcreaterole || '|' || r.rolbypassrls || '|' ||
       coalesce((SELECT string_agg(g.rolname, ',') FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid WHERE m.member = r.oid), '-')
FROM pg_roles r WHERE r.rolname LIKE 'aquaops%' ORDER BY 1;
SQL
  echo; echo "Table privileges of the public read-only group role (aquaops_public_reader):"
  psql_owner <<'SQL'
SELECT 'schema.table|SELECT|INSERT|UPDATE|DELETE|TRUNCATE';
SELECT n.nspname || '.' || c.relname || '|' ||
       has_table_privilege('aquaops_public_reader', c.oid, 'SELECT') || '|' || has_table_privilege('aquaops_public_reader', c.oid, 'INSERT') || '|' ||
       has_table_privilege('aquaops_public_reader', c.oid, 'UPDATE') || '|' || has_table_privilege('aquaops_public_reader', c.oid, 'DELETE') || '|' ||
       has_table_privilege('aquaops_public_reader', c.oid, 'TRUNCATE')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname IN ('public', 'aquaops_public') AND c.relkind IN ('r', 'v', 'p') ORDER BY n.nspname, c.relname;
SQL
  echo; echo "Login user settings:"
  psql_owner <<'SQL'
SELECT r.rolname || ': ' || coalesce(array_to_string(s.setconfig, ', '), '(none)')
FROM pg_roles r LEFT JOIN pg_db_role_setting s ON s.setrole = r.oid WHERE r.rolname LIKE 'aquaops%' AND r.rolcanlogin ORDER BY 1;
SQL
} >"$F" 2>&1
PRIV="$(sql_value "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname IN ('public','aquaops_public') AND c.relkind IN ('r','v','p') AND (
    has_table_privilege('aquaops_public_reader', c.oid, 'INSERT') OR has_table_privilege('aquaops_public_reader', c.oid, 'UPDATE') OR
    has_table_privilege('aquaops_public_reader', c.oid, 'DELETE') OR has_table_privilege('aquaops_public_reader', c.oid, 'TRUNCATE') OR
    (n.nspname = 'public' AND has_table_privilege('aquaops_public_reader', c.oid, 'SELECT')))")"
if [ "$PRIV" = 0 ]; then pass "03 permissions" "public reader: no write privilege anywhere; SELECT only on aquaops_public views"
else fail "03 permissions" "$PRIV relations grant the public reader write access or base-table reads"; fi

# ---------------------------------------------------------------- 04 read-only behaviour (live)
F="$OUT/04_readonly_behaviour.txt"
RO="$(dc exec -T dashboard python - <<'PY'
import json
import psycopg
from aquaops_stream.settings import DbSettings
c = psycopg.connect(**DbSettings.from_env("public").connect_kwargs())
out = {"connected_as": c.execute("SELECT current_user").fetchone()[0],
       "default_transaction_read_only": c.execute("SHOW default_transaction_read_only").fetchone()[0]}
c.rollback()
c.execute("SET default_transaction_read_only = off"); c.commit()   # remove the session guard: test the GRANTs alone
checks = {
    "insert telemetry_events": "INSERT INTO telemetry_events (event_id) VALUES ('x')",
    "insert replay_runs": "INSERT INTO replay_runs (replay_id, started_at, status, parameters) VALUES ('x', now(), 'r', '{}')",
    "update anomaly_incidents (acknowledge)": "UPDATE anomaly_incidents SET status = 'acknowledged'",
    "delete telemetry_events": "DELETE FROM telemetry_events",
    "truncate anomaly_scores": "TRUNCATE anomaly_scores",
    "create table": "CREATE TABLE public.x_ro_check (a int)",
    "create table in aquaops_public": "CREATE TABLE aquaops_public.x_ro_check (a int)",
    "read base table public.anomaly_incidents": "SELECT 1 FROM public.anomaly_incidents LIMIT 1",
    "create role": "CREATE ROLE x_ro_check",
}
for k, q in checks.items():
    try:
        c.execute(q); out[k] = "ALLOWED"
    except psycopg.Error as e:
        out[k] = f"refused ({type(e).__name__})"
    finally:
        c.rollback()
out["select view telemetry_events (rows visible)"] = c.execute("SELECT count(*) FROM telemetry_events").fetchone()[0]
c.rollback()
print(json.dumps(out, indent=2))
PY
)"
{ hdr "04 read-only behaviour: live write attempts with the public dashboard's own database login"
  echo "Each statement runs in its own transaction and is always rolled back. The session-level"
  echo "default_transaction_read_only guard is switched off first, so the result shows what the"
  echo "database GRANTs alone allow."; echo
  echo "$RO"; echo
  echo "Dashboard container settings relevant to read-only mode:"
  # shellcheck disable=SC2016  # expanded inside the container, on purpose
  dc exec -T dashboard sh -c 'echo "AQUAOPS_PUBLIC_READONLY=$AQUAOPS_PUBLIC_READONLY"; echo "AQUAOPS_DB_PUBLIC_USER=$AQUAOPS_DB_PUBLIC_USER"; echo "reader/acknowledgement user configured: ${AQUAOPS_DB_READER_USER:-no}"'
} >"$F" 2>&1
if echo "$RO" | grep -q '"ALLOWED"'; then fail "04 read-only" "a write was ALLOWED for the public user (see $(basename "$F"))"
elif echo "$RO" | grep -q '"default_transaction_read_only": "on"'; then pass "04 read-only" "9/9 write or base-table attempts refused by the database; public views readable"
else fail "04 read-only" "session read-only guard not on for the public user"; fi

# ---------------------------------------------------------------- 05 replay idempotency
F="$OUT/05_replay_idempotency.txt"
if [ "$SKIP_REPLAY" = 1 ]; then
  echo "skipped (--skip-replay)" >"$F"; RESULTS+=("| 05 replay idempotency | skipped | --skip-replay |")
else
  { hdr "05 replay idempotency: replay the complete synthetic dataset a second time"
    wait_caught_up || echo "WARNING: consumer lag did not reach 0 before the test"
    BEFORE="$(state)"; echo "BEFORE second replay:"; show_state "$BEFORE"; echo
    echo "\$ docker compose run --rm replay replay --site all --mode all --dataset both --speed 0 --replay-id idempotency-<UTC>"
    dc --profile init run --rm replay replay --site all --mode all --dataset both --speed 0 \
      --replay-id "idempotency-$(date -u +%Y%m%dT%H%M%SZ)" 2>&1 | tail -n 14
    echo; echo "waiting until the consumer has processed every re-published message (consumer group lag 0)"
    wait_caught_up && echo "consumer lag: 0" || echo "TIMEOUT waiting for consumer lag 0"
    AFTER="$(state)"; echo; echo "AFTER second replay:"; show_state "$AFTER"
    echo; echo "duplicates recognised by the consumer (consumer_health, last row):"
    printf '%s\n' "SELECT row_to_json(h) FROM (SELECT consumer_id, reported_at, status, events_consumed, events_processed, duplicates, events_dlq, consumer_lag FROM consumer_health ORDER BY reported_at DESC LIMIT 1) h" | psql_owner
    echo "BEFORE_STATE=$BEFORE"; echo "AFTER_STATE=$AFTER"
  } >"$F" 2>&1
  B="$(sed -n 's/^BEFORE_STATE=//p' "$F")"; A="$(sed -n 's/^AFTER_STATE=//p' "$F")"
  if [ -n "$B" ] && [ "$B" = "$A" ] && grep -q '^consumer lag: 0' "$F"; then pass "05 replay idempotency" "second full replay ($EXPECTED events re-published): row counts and content fingerprints unchanged"
  else fail "05 replay idempotency" "state changed or consumer did not catch up (see $(basename "$F"))"; fi
fi

# ---------------------------------------------------------------- 06 restart and recovery
F="$OUT/06_restart_recovery.txt"
{ hdr "06 restart and recovery"
  BEFORE="$(state)"; RUNS0="$(sql_value 'SELECT count(*) FROM replay_runs')"
  echo "state before:"; show_state "$BEFORE"; echo "replay_runs=$RUNS0"; echo
  C="${P1_PROJECT}-consumer-1"; R0="$(docker inspect -f '{{.RestartCount}}' "$C")"
  echo "[a] consumer crash: SIGKILL to the consumer process from the host (restart policy unless-stopped)"
  kill -9 "$(docker inspect -f '{{.State.Pid}}' "$C")"
  for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.RestartCount}}' "$C")" != "$R0" ] && break; sleep 1; done
  echo "docker restarted the consumer: $(docker inspect -f 'status={{.State.Status}} started={{.State.StartedAt}}' "$C")"
  wait_healthy consumer && echo "consumer healthy again; restart count $R0 -> $(docker inspect -f '{{.RestartCount}}' "$C")" || echo "consumer NOT healthy"
  echo; echo "[b] database restart: docker restart of TimescaleDB while consumer and dashboard keep running"
  docker restart "${P1_PROJECT}-timescaledb-1" >/dev/null
  wait_healthy timescaledb && echo "timescaledb healthy again" || echo "timescaledb NOT healthy"
  sleep 20
  wait_healthy consumer && echo "consumer healthy after the database restart" || echo "consumer NOT healthy"
  echo "dashboard health: $(dashboard_health)"
  echo "new public-user query from the dashboard container after the restart: $(dc exec -T dashboard python -c '
from aquaops_stream.settings import DbSettings
import psycopg
print(psycopg.connect(**DbSettings.from_env("public").connect_kwargs()).execute("select count(*) from telemetry_events").fetchone()[0])')"
  echo; echo "[c] full stack stop and start: deploy/p1/scripts/p1.sh stop; deploy/p1/scripts/p1.sh up (must not replay)"
  "$HERE/p1.sh" stop >/dev/null 2>&1; echo "stopped: $(docker ps --filter "label=com.docker.compose.project=$P1_PROJECT" -q | wc -l) containers running"
  "$HERE/p1.sh" up 2>&1 | tail -n 1
  wait_caught_up && echo "consumer lag: 0" || echo "consumer lag did not reach 0"
  AFTER="$(state)"; RUNS1="$(sql_value 'SELECT count(*) FROM replay_runs')"
  echo; echo "state after:"; show_state "$AFTER"; echo "replay_runs=$RUNS1"
  echo "BEFORE_STATE=$BEFORE"; echo "AFTER_STATE=$AFTER"; echo "RUNS=$RUNS0->$RUNS1"
} >"$F" 2>&1
B="$(sed -n 's/^BEFORE_STATE=//p' "$F")"; A="$(sed -n 's/^AFTER_STATE=//p' "$F")"; RR="$(sed -n 's/^RUNS=//p' "$F")"
if [ "$B" = "$A" ] && [ "${RR%->*}" = "${RR#*->}" ] && ! grep -q 'NOT healthy' "$F" && grep -q '^dashboard health: ok' "$F"; then
  pass "06 restart recovery" "consumer SIGKILL, TimescaleDB restart and full stop/start: services healthy again, data unchanged, no replay started"
else fail "06 restart recovery" "see $(basename "$F")"; fi

# ---------------------------------------------------------------- 07 backup and restore
F="$OUT/07_backup_restore.txt"
if [ "$SKIP_RESTORE" = 1 ]; then
  echo "skipped (--skip-restore)" >"$F"; RESULTS+=("| 07 backup and restore | skipped | --skip-restore |")
else
  { hdr "07 backup and restore"
    BEFORE="$(state)"; echo "state before backup:"; show_state "$BEFORE"; echo
    echo "\$ deploy/p1/scripts/backup.sh"; "$HERE/backup.sh" 2>&1
    DUMP="$(find "$AQUAOPS_P1_STATE_DIR/backups" -maxdepth 1 -name 'aquaops-*.dump' | sort | tail -n 1)"
    echo; echo "backup file: $(basename "$DUMP") ($(du -h "$DUMP" | cut -f1)), sha256 $(cut -d' ' -f1 "$DUMP.sha256")"
    echo "manifest: $(cat "$DUMP.json")"
    echo; echo "\$ deploy/p1/scripts/restore.sh <dump> --confirm $P1_PROJECT"
    "$HERE/restore.sh" "$DUMP" --confirm "$P1_PROJECT" 2>&1 | grep -v -E '^ Container |^ Network ' || true
    wait_caught_up && echo "consumer lag: 0" || echo "consumer lag did not reach 0"
    AFTER="$(state)"; echo; echo "state after restore:"; show_state "$AFTER"
    echo "BEFORE_STATE=$BEFORE"; echo "AFTER_STATE=$AFTER"
  } >"$F" 2>&1
  B="$(sed -n 's/^BEFORE_STATE=//p' "$F")"; A="$(sed -n 's/^AFTER_STATE=//p' "$F")"
  if [ -n "$B" ] && [ "$B" = "$A" ] && grep -q 'restored counts match the backup' "$F"; then
    pass "07 backup and restore" "pg_dump backup with checksum; restore into a recreated database; counts and fingerprints identical"
  else fail "07 backup and restore" "see $(basename "$F")"; fi
fi

# ---------------------------------------------------------------- summary
{ echo "# AQUAOPS local demo evidence"; echo; echo "**$LABEL**"; echo
  echo "- generated: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "- commit: $(git -C "$REPO_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "- compose project: $P1_PROJECT; expected events: $EXPECTED"
  echo "- host: $(uname -sr), $(nproc) CPUs, $(awk '/MemTotal/{printf "%.1f GiB", $2/1048576}' /proc/meminfo) RAM; Docker $(docker version --format '{{.Server.Version}}')"
  echo; echo "| Check | Result | Detail |"; echo "|---|---|---|"; printf '%s\n' "${RESULTS[@]}"
} >"$OUT/SUMMARY.md"
cat "$OUT/SUMMARY.md"
! grep -q 'FAIL' "$OUT/SUMMARY.md"
