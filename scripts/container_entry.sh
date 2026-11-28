#!/bin/sh
# Entry point of the AQUAOPS application image. One role per container.
set -eu
role="${1:-consumer}"; [ $# -gt 0 ] && shift
case "$role" in
  migrate)   exec python -m aquaops_stream.storage.migrate --bootstrap-roles "$@" ;;
  prepare)   # regenerate the P0 processed datasets if they are missing (needs data/raw/weather)
             python -m aquaops_stream.replay.datasets check >/dev/null 2>&1 || python -m aquaops_stream.replay.datasets prepare
             exec python -m aquaops_stream.replay.datasets check ;;
  model)     exec python -m aquaops_stream.detection.model prepare "$@" ;;
  consumer)  exec python -m aquaops_stream.consumer "$@" ;;
  replay)    exec python -m aquaops_stream.replay "$@" ;;
  dashboard) exec streamlit run dashboard/app.py --server.address=0.0.0.0 --server.port=8501 \
                  --server.headless=true --browser.gatherUsageStats=false --client.toolbarMode=minimal "$@" ;;
  *)         exec "$role" "$@" ;;
esac
