#!/usr/bin/env bash
# AQUAOPS P1 one-command demo: infrastructure -> data -> model -> consumer -> replay -> dashboard.
#
#   scripts/demo.sh                 full demo: all 3 sites x 2 cooling modes, fault-injected 2024 data, paced replay
#   scripts/demo.sh --fast          same data, unpaced (finishes in a few minutes)
#   scripts/demo.sh --smoke         CI smoke test: one month of one stream, then checks and exits
#   scripts/demo.sh --down          stop the stack (keeps data volumes); add -v to docker compose down to delete them
#
# All telemetry is SIMULATED. The platform monitors only; it never controls equipment.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-}"

if [ "$MODE" = "--down" ]; then docker compose down; exit 0; fi
[ -f .env ] || { cp .env.example .env; echo "created .env from .env.example (local development credentials)"; }
set -a; . ./.env; set +a
export PYTHONPATH=src
export AQUAOPS_UID="${AQUAOPS_UID:-$(id -u)}" AQUAOPS_GID="${AQUAOPS_GID:-$(id -g)}"   # owner of ./data for the prepare step

echo "==> 1/6 building the application image and starting Redpanda + TimescaleDB"
BUILD_ARGS=()
[ -n "${AQUAOPS_EXTRA_CA:-}" ] && BUILD_ARGS=(--secret "id=extra_ca,src=${AQUAOPS_EXTRA_CA}")
DOCKER_BUILDKIT=1 docker build -q "${BUILD_ARGS[@]}" -t aquaops-app:p1 -f docker/Dockerfile . >/dev/null
docker compose up -d --wait redpanda timescaledb

echo "==> 2/6 database migrations and least-privilege roles"
docker compose run --rm migrate

echo "==> 3/6 P0 processed datasets (regenerated from the committed ERA5 cache if missing)"
docker compose run --rm prepare | tail -n 3

echo "==> 4/6 detector models (fit 2022, calibrate 2023; committed in models/, re-fit with: make models)"
ls models/physics_residual_*.json | sed 's/^/    /'

echo "==> 5/6 starting the streaming consumer and the dashboard"
docker compose up -d --wait consumer dashboard

echo "==> 6/6 replaying simulated telemetry into Redpanda"
case "$MODE" in
  --smoke)   # counts only the replayed stream and month, so existing data does not matter
    docker compose run --rm replay replay --site dublin --mode warm_water --dataset fault-injected --speed 0 \
      --start 2024-01-01 --end 2024-01-31 --replay-id smoke | tail -n 14
    for i in $(seq 1 60); do
      n=$(docker compose exec -T timescaledb psql -U "$AQUAOPS_DB_OWNER_USER" -d "$AQUAOPS_DB_NAME" -tAc \
          "select count(*) from anomaly_scores where facility_id='sim-dublin-fault_injected' and cooling_mode='warm_water' and event_time >= '2024-01-01' and event_time < '2024-02-01'")
      [ "$n" = "744" ] && break; sleep 2
    done
    echo "scores stored: $n (expected 744)"; [ "$n" = "744" ]
    curl -fsS http://localhost:8501/_stcore/health && echo " dashboard healthy"
    docker compose run --rm replay replay --site dublin --mode warm_water --dataset fault-injected --speed 0 \
      --start 2024-01-01 --end 2024-01-31 --replay-id smoke-again >/dev/null
    sleep 10
    t=$(docker compose exec -T timescaledb psql -U "$AQUAOPS_DB_OWNER_USER" -d "$AQUAOPS_DB_NAME" -tAc \
        "select count(*) from telemetry_events where facility_id='sim-dublin-fault_injected' and cooling_mode='warm_water' and event_time >= '2024-01-01' and event_time < '2024-02-01'")
    echo "telemetry rows after replaying the same month twice: $t (expected 744)"; [ "$t" = "744" ]
    ;;
  --fast)
    docker compose run --rm replay replay --site all --mode all --dataset both --speed 0 | tail -n 14 ;;
  *)
    echo "    paced replay (3600x: one simulated hour per second per stream) running in the background;"
    echo "    stop it with: docker compose stop replay"
    docker compose run -d --rm --name aquaops-replay replay replay --site all --mode all --dataset fault-injected --speed 3600 >/dev/null ;;
esac

echo
echo "Dashboard: http://localhost:8501   (simulated data; monitoring only)"
echo "Logs:      docker compose logs -f consumer"
command -v xdg-open >/dev/null 2>&1 && [ -z "$MODE" ] && xdg-open http://localhost:8501 >/dev/null 2>&1 || true
