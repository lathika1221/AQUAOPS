#!/usr/bin/env bash
# One-time, idempotent initialization of the AQUAOPS P1 public demonstration.
#
#   deploy/p1/scripts/init.sh                       full initialization (105,408 simulated events, once)
#   deploy/p1/scripts/init.sh --smoke               one stream-month (744 events): CI / quick local check
#   deploy/p1/scripts/init.sh --reset --confirm aquaops-public
#                                                   explicit reseed: empties the operational tables and the
#                                                   Redpanda topics/consumer group, then initializes again
#
# Steps: 1 dependencies, 2 migrations + roles, 3 P0-derived datasets, 4 committed P1 models,
# 5 one full synthetic replay (skipped when the data are already loaded), 6 persistence check,
# 7 dashboard health, 8 validation report in $AQUAOPS_P1_STATE_DIR/reports.
#
# The replay never runs on container or VM restart: it is a profile-gated one-off service that only
# this script starts, and only when the database does not already hold the expected events.
# All data are SIMULATED (synthetic = true); nothing here describes a real data centre.
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"

SCOPE=full; RESET=0; CONFIRM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --smoke) SCOPE=smoke ;;
    --reset) RESET=1 ;;
    --confirm) CONFIRM="${2:-}"; shift ;;
    *) sed -n '2,15p' "$0"; exit 2 ;;
  esac
  shift
done

if [ "$SCOPE" = smoke ]; then
  EXPECTED=744
  WHERE="facility_id = 'sim-dublin-fault_injected' AND cooling_mode = 'warm_water' AND event_time >= '2024-01-01' AND event_time < '2024-02-01'"
  REPLAY_ARGS=(replay --site dublin --mode warm_water --dataset fault-injected --speed 0 --start 2024-01-01 --end 2024-01-31)
else
  EXPECTED="$AQUAOPS_P1_EXPECTED_EVENTS"
  WHERE="true"
  REPLAY_ARGS=(replay --site all --mode all --dataset both --speed 0)
fi
REPLAY_TIMEOUT_S="${AQUAOPS_P1_REPLAY_TIMEOUT_S:-3600}"

require_secrets
require_dirs
exec 9>"$AQUAOPS_P1_STATE_DIR/init.lock"
flock -n 9 || die "another init.sh is running (lock $AQUAOPS_P1_STATE_DIR/init.lock)"

TS="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT_JSON="$AQUAOPS_P1_STATE_DIR/reports/p1-validation-$TS.json"
REPORT_MD="$AQUAOPS_P1_STATE_DIR/reports/p1-validation-$TS.md"
STEPS_FILE="$(mktemp)"; trap 'rm -f "$STEPS_FILE"' EXIT
step() { log "==> $1"; printf '%s\t%s\t%s\n' "$(date -u +%s)" "$1" "${2:-}" >>"$STEPS_FILE"; }
counts() {
  sql_value "SELECT (SELECT count(*) FROM telemetry_events WHERE $WHERE) || ',' || (SELECT count(*) FROM anomaly_scores WHERE $WHERE)"
}

if [ "$RESET" = 1 ]; then
  [ "$CONFIRM" = "$P1_PROJECT" ] || die "reset deletes all replayed data: rerun with --reset --confirm $P1_PROJECT"
  step "reset: stopping consumer, dashboard and tunnel"
  dc --profile tunnel stop consumer dashboard cloudflared >/dev/null 2>&1 || true
  dc up -d --wait timescaledb redpanda
  step "reset: emptying operational tables (schema, roles and migrations are kept)"
  psql_owner <<'SQL'
TRUNCATE telemetry_events, anomaly_scores, anomaly_incidents, pipeline_checkpoints, replay_runs,
         data_quality_events, consumer_health;
TRUNCATE telemetry_daily;
SQL
  step "reset: deleting Redpanda topics and the consumer group offsets"
  for t in aquaops.telemetry.raw.v1 aquaops.telemetry.dlq.v1 aquaops.alerts.v1; do
    dc exec -T redpanda rpk topic delete "$t" >/dev/null 2>&1 || true
  done
  dc exec -T redpanda rpk group delete "${AQUAOPS_CONSUMER_GROUP:-aquaops-stream-v1}" >/dev/null 2>&1 || true
fi

step "1/8 dependencies: TimescaleDB and Redpanda"
dc up -d --wait timescaledb redpanda

step "2/8 migrations and least-privilege roles (public read-only user, no acknowledgement user)"
dc run --rm migrate

step "3/8 P0-derived datasets from the committed ERA5 cache (regenerated only if missing)"
dc --profile init run --rm prepare | tail -n 3

step "4/8 committed P1 detector models"
MODELS="$(dc run --rm --no-deps -T --entrypoint python consumer -c '
import hashlib, json
from aquaops_stream.detection.model import load_model
from aquaops_stream.settings import MODES, SITES, models_dir
out = {}
for s in SITES:
    for m in MODES:
        load_model(s, m)
        p = models_dir() / f"physics_residual_{s}_{m}.json"
        out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
print(json.dumps(out))')"
log "    $(echo "$MODELS" | tail -n 1)"

step "5/8 long-running services (consumer, dashboard)"
stack_up

BEFORE="$(counts)"
if [ "${BEFORE%%,*}" -ge "$EXPECTED" ] && [ "${BEFORE##*,}" -ge "$EXPECTED" ]; then
  step "5/8 initial replay SKIPPED: database already holds $BEFORE (telemetry,scores) >= $EXPECTED events" skipped
  REPLAYED=0
else
  step "5/8 initial synthetic replay: ${REPLAY_ARGS[*]} (database had $BEFORE)" replayed
  dc --profile init run --rm replay "${REPLAY_ARGS[@]}" --replay-id "public-$SCOPE-$TS" | tail -n 14
  REPLAYED=1
fi

step "6/8 waiting until telemetry and scores are persisted (expected $EXPECTED)"
# Resource samples while the consumer works through the replay (peak memory per container is reported).
SAMPLES="$(mktemp)"; trap 'rm -f "$STEPS_FILE" "$SAMPLES"' EXIT
sample() {
  local ids
  mapfile -t ids < <(dc ps -q)
  docker stats --no-stream --format '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' "${ids[@]}" >>"$SAMPLES" 2>/dev/null || true
}
deadline=$(( $(date +%s) + REPLAY_TIMEOUT_S ))
while :; do
  sample
  NOW="$(counts)"
  if [ "${NOW%%,*}" -ge "$EXPECTED" ] && [ "${NOW##*,}" -ge "$EXPECTED" ]; then break; fi
  [ "$(date +%s)" -lt "$deadline" ] || die "timeout: telemetry,scores = $NOW, expected $EXPECTED"
  sleep 5
done
log "    telemetry,scores = $NOW"
# peak CPU% and memory per container over the samples (docker stats units: KiB/MiB/GiB)
STATS="$(python3 - "$SAMPLES" <<'PY'
import re, sys
peak = {}
unit = {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "kB": 1 / 1024, "MB": 1, "GB": 1024}
for line in open(sys.argv[1]):
    try:
        name, cpu, mem = line.rstrip("\n").split("\t")
        m = re.match(r"([\d.]+)\s*([A-Za-z]+)\s*/\s*([\d.]+)\s*([A-Za-z]+)", mem)
        used = float(m.group(1)) * unit[m.group(2)]
        limit = float(m.group(3)) * unit[m.group(4)]
        c = float(cpu.rstrip("%"))
    except (ValueError, AttributeError, KeyError):
        continue
    p = peak.setdefault(name, [0.0, 0.0, limit, 0])
    p[0], p[1], p[3] = max(p[0], c), max(p[1], used), p[3] + 1
for n, (c, m, lim, k) in sorted(peak.items()):
    print(f"{n}\tpeak CPU {c:.0f}%\tpeak memory {m:.0f} MiB of {lim:.0f} MiB limit\t{k} samples")
PY
)"

step "7/8 dashboard health"
HEALTH="$(dashboard_health)"
[ "$HEALTH" = "ok" ] || die "dashboard health endpoint returned: $HEALTH"
PORTS="$(published_ports)"
if [ -n "$PORTS" ] && [ -z "$AQUAOPS_P1_EXTRA_COMPOSE" ]; then die "containers publish host ports: $PORTS"; fi

# Database-enforced read-only check with the public dashboard's own credentials. Each statement
# runs in a transaction that is always rolled back, so nothing can change even if a check failed.
RO="$(dc exec -T dashboard python - <<'PY'
import json
import psycopg
from aquaops_stream.settings import DbSettings
c = psycopg.connect(**DbSettings.from_env("public").connect_kwargs())
c.execute("SET default_transaction_read_only = off"); c.commit()
checks = {
    "insert": "INSERT INTO replay_runs (replay_id, started_at, status, parameters) VALUES ('x', now(), 'r', '{}')",
    "update": "UPDATE anomaly_incidents SET status = 'closed'",
    "delete": "DELETE FROM telemetry_events",
    "ddl": "CREATE TABLE public.x_ro_check (a int)",
    "base_table_read": "SELECT 1 FROM public.anomaly_incidents LIMIT 1",
}
out = {}
for k, q in checks.items():
    try:
        c.execute(q)
        out[k] = "ALLOWED"
    except psycopg.errors.InsufficientPrivilege:
        out[k] = "refused"
    except psycopg.Error as e:
        out[k] = f"refused ({type(e).__name__})"
    finally:
        c.rollback()
out["select_view"] = c.execute("SELECT count(*) FROM telemetry_events").fetchone()[0]
print(json.dumps(out))
PY
)"
echo "$RO" | grep -q ALLOWED && die "public role could write: $RO"
log "    public role: $RO"

step "8/8 validation report"
DETAIL="$(printf '%s\n' "SELECT json_build_object(
  'per_stream', (SELECT json_agg(x ORDER BY x.facility_id, x.cooling_mode) FROM (
      SELECT facility_id, cooling_mode, count(*) AS telemetry, min(event_time) AS first_event, max(event_time) AS last_event
      FROM telemetry_events GROUP BY 1, 2) x),
  'scores', (SELECT count(*) FROM anomaly_scores),
  'alarms', (SELECT count(*) FROM anomaly_scores WHERE alarm),
  'incidents', (SELECT json_object_agg(status, n) FROM (SELECT status, count(*) AS n FROM anomaly_incidents GROUP BY 1) i),
  'dq', (SELECT json_object_agg(category, n) FROM (SELECT category, count(*) AS n FROM data_quality_events GROUP BY 1) d),
  'replay_runs', (SELECT json_agg(r ORDER BY r.started_at) FROM (SELECT replay_id, status, started_at, finished_at,
      events_planned, events_published, publish_failures, producer_throughput_eps FROM replay_runs) r),
  'non_synthetic_rows', (SELECT count(*) FROM telemetry_events WHERE NOT synthetic),
  'migrations', (SELECT json_agg(version ORDER BY version) FROM schema_migrations))" | psql_owner)"
DISK="$(du -sh "$AQUAOPS_P1_DATA_ROOT/timescaledb" "$AQUAOPS_P1_DATA_ROOT/redpanda" 2>/dev/null | tr '\t' ' ' | paste -sd ';' - || true)"
GIT_COMMIT="$(git -C "$REPO_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
IMAGE_ID="$(docker image inspect -f '{{.Id}}' "aquaops-app:${AQUAOPS_P1_IMAGE_TAG:-p1-public}" 2>/dev/null || echo unknown)"
R_SCOPE="$SCOPE" R_EXPECTED="$EXPECTED" R_REPLAYED="$REPLAYED" R_BEFORE="$BEFORE" R_AFTER="$NOW" R_GIT="$GIT_COMMIT" \
R_IMAGE_ID="$IMAGE_ID" R_MODELS="$(echo "$MODELS" | tail -n 1)" R_HEALTH="$HEALTH" R_PORTS="$PORTS" R_RO="$RO" \
R_DETAIL="$DETAIL" R_STATS="$STATS" R_DISK="$DISK" R_HOST="${AQUAOPS_P1_PUBLIC_HOSTNAME:-}" \
python3 - "$STEPS_FILE" "$REPORT_JSON" "$REPORT_MD" <<'PY'
import datetime, json, os, sys
E = os.environ
steps = [l.rstrip("\n").split("\t") for l in open(sys.argv[1]) if l.strip()]
rep = {
    "report": "AQUAOPS P1 public demonstration: deployment validation",
    "data_label": "SIMULATED facilities (synthetic = true); not real data-centre measurements",
    # This script validates the host-side stack only. It never checks the public URL, so it never reports LIVE.
    "status_label": "PREPARED AND TESTED LOCALLY" if not E["R_HOST"] else "HOST STACK VALIDATED; PUBLIC URL NOT VERIFIED BY THIS SCRIPT",
    "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    "scope": E["R_SCOPE"], "expected_events": int(E["R_EXPECTED"]), "replayed_now": E["R_REPLAYED"] == "1",
    "counts_before_telemetry_scores": E["R_BEFORE"], "counts_after_telemetry_scores": E["R_AFTER"],
    "git_commit": E["R_GIT"], "image_id": E["R_IMAGE_ID"], "models_sha256_16": json.loads(E["R_MODELS"]),
    "dashboard_health": E["R_HEALTH"], "published_host_ports": E["R_PORTS"].strip() or "none",
    "public_role_checks": json.loads(E["R_RO"]), "database": json.loads(E["R_DETAIL"]),
    "container_stats_after_replay": E["R_STATS"].strip().splitlines(), "data_dir_usage": E["R_DISK"],
    "steps": [{"utc": datetime.datetime.fromtimestamp(int(r[0]), datetime.timezone.utc).isoformat(timespec="seconds"),
               "step": r[1], "note": r[2] if len(r) > 2 else ""} for r in steps],
}
json.dump(rep, open(sys.argv[2], "w"), indent=2, default=str)
with open(sys.argv[3], "w") as f:
    f.write(f"# AQUAOPS P1 public demo validation ({rep['generated_utc']})\n\n")
    f.write(f"Status: **{rep['status_label']}**. Data: {rep['data_label']}.\n\n")
    for k in ("scope", "expected_events", "replayed_now", "counts_before_telemetry_scores", "counts_after_telemetry_scores",
              "git_commit", "image_id", "dashboard_health", "published_host_ports", "data_dir_usage"):
        f.write(f"- {k}: {rep[k]}\n")
    db = rep["database"]
    f.write(f"- public role checks: {rep['public_role_checks']}\n- incidents: {db.get('incidents')}\n")
    f.write(f"- alarms: {db.get('alarms')}\n- non-synthetic rows: {db.get('non_synthetic_rows')}\n")
    f.write(f"- migrations: {db.get('migrations')}\n\n## Steps\n\n")
    for s in rep["steps"]:
        f.write(f"- {s['utc']} {s['step']}\n")
    f.write("\n## Container resource peaks while the replay was processed (sampled every ~5 s; local measurement, not a capacity figure)\n\n```\n" + "\n".join(rep["container_stats_after_replay"]) + "\n```\n")
PY
log "report: $REPORT_MD"
log "done. The replay will not run again on restart; use --reset --confirm $P1_PROJECT to reseed."
