#!/usr/bin/env bash
# Build the Lambda image (docker/lambda.Dockerfile), tag it with the git commit and, with
# --push <ecr-repository-url>, push it to ECR (needs credentials for the approved account).
# Then set lambda_image_uri in terraform.tfvars to the printed URI.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TAG=$(git -C "$ROOT" rev-parse --short=12 HEAD)
SECRET=()
[[ -n "${AQUAOPS_EXTRA_CA:-}" ]] && SECRET=(--secret "id=extra_ca,src=$AQUAOPS_EXTRA_CA")
DOCKER_BUILDKIT=1 docker build "${SECRET[@]}" -f "$ROOT/docker/lambda.Dockerfile" -t "aquaops-lambda:$TAG" "$ROOT"
echo "built aquaops-lambda:$TAG"
if [[ "${1:-}" == "--push" ]]; then
  REPO=${2:?usage: --push <account>.dkr.ecr.<region>.amazonaws.com/aquaops-<env>-lambda}
  REGION=$(echo "$REPO" | cut -d. -f4)
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REPO%%/*}"
  docker tag "aquaops-lambda:$TAG" "$REPO:$TAG"
  docker push "$REPO:$TAG"
  echo "lambda_image_uri = \"$REPO:$TAG\""
fi
