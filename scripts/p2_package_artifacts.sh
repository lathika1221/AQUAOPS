#!/usr/bin/env bash
# Package the Spark job code for Glue and EMR Serverless into dist/p2/:
#   pkg/aquaops_src.zip   src/ (P0 packages + aquaops_stream + aquaops_aws) for --extra-py-files / spark.submit.pyFiles
#   jobs/*.py             entry-point scripts
# With --upload s3://<artifacts-bucket> the files are copied there (needs AWS credentials
# for the approved account; nothing is uploaded by default).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/dist/p2"
rm -rf "$OUT" && mkdir -p "$OUT/pkg" "$OUT/jobs"
(cd "$ROOT/src" && find . -name '__pycache__' -prune -o -name '*.py' -print | sort | zip -q -X -@ "$OUT/pkg/aquaops_src.zip")
cp "$ROOT"/src/aquaops_aws/spark/jobs/{glue_telemetry_etl,glue_cdc_apply,emr_backfill_reconcile}.py "$OUT/jobs/"
(cd "$OUT" && find . -type f ! -name MANIFEST.sha256 | sort | xargs sha256sum > MANIFEST.sha256)
echo "packaged:"; cat "$OUT/MANIFEST.sha256"
if [[ "${1:-}" == "--upload" ]]; then
  DEST=${2:?usage: --upload s3://bucket}
  aws sts get-caller-identity --query Account --output text
  aws s3 cp --recursive "$OUT" "$DEST/" --exclude MANIFEST.sha256
  aws s3 cp "$OUT/MANIFEST.sha256" "$DEST/MANIFEST.sha256"
fi
