#!/usr/bin/env bash
# Build a P2 container image with an immutable git-SHA tag, and optionally push it to ECR.
#
#   scripts/p2_build_image.sh lambda                    build aquaops-lambda:<sha12> (docker/lambda.Dockerfile)
#   scripts/p2_build_image.sh emr                       build aquaops-emr:<sha12>    (docker/emr.Dockerfile)
#   scripts/p2_build_image.sh <lambda|emr> --push <account>.dkr.ecr.<region>.amazonaws.com/aquaops-<env>-<lambda|emr>
#
# --push needs credentials for the approved account (owner-run, Stage 2 / Stage 3 only; never from CI).
# It refuses a dirty worktree, so the tag always names committed code, and it prints the image URI
# pinned by digest for terraform (-var lambda_image_uri=... / -var emr_image_uri=...).
# The ECR repositories are IMMUTABLE: an existing tag can never be overwritten.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
KIND=${1:-}; shift || true
# Lambda rejects an image index that carries BuildKit attestation manifests, so the lambda
# build turns provenance and SBOM off to get a single linux/amd64 image manifest.
ATTEST=()
case "$KIND" in
  lambda) FILE=docker/lambda.Dockerfile; ATTEST=(--provenance=false --sbom=false) ;;
  emr)    FILE=docker/emr.Dockerfile ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
TAG=$(git -C "$ROOT" rev-parse --short=12 HEAD)
SECRET=()
[[ -n "${AQUAOPS_EXTRA_CA:-}" ]] && SECRET=(--secret "id=extra_ca,src=$AQUAOPS_EXTRA_CA")
DOCKER_BUILDKIT=1 docker build "${SECRET[@]}" "${ATTEST[@]}" --platform linux/amd64 -f "$ROOT/$FILE" -t "aquaops-$KIND:$TAG" "$ROOT"
echo "built aquaops-$KIND:$TAG"
if [[ "${1:-}" == "--push" ]]; then
  REPO=${2:?usage: --push <account>.dkr.ecr.<region>.amazonaws.com/aquaops-<env>-$KIND}
  [[ "$REPO" =~ ^[0-9]{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/aquaops-[a-z0-9]+-$KIND$ ]] || { echo "unexpected repository $REPO" >&2; exit 2; }
  if ! git -C "$ROOT" diff --quiet || ! git -C "$ROOT" diff --cached --quiet; then
    echo "worktree has uncommitted changes: commit first so the tag names the code" >&2; exit 1
  fi
  ACCOUNT=${REPO%%.*}
  ACTUAL=$(aws sts get-caller-identity --query Account --output text)
  [[ "$ACTUAL" == "$ACCOUNT" ]] || { echo "credentials are for $ACTUAL, not $ACCOUNT" >&2; exit 1; }
  REGION=$(echo "$REPO" | cut -d. -f4)
  aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REPO%%/*}"
  docker tag "aquaops-$KIND:$TAG" "$REPO:$TAG"
  docker push "$REPO:$TAG"
  DIGEST=$(aws ecr describe-images --region "$REGION" --repository-name "${REPO#*/}" --image-ids imageTag="$TAG" \
           --query 'imageDetails[0].imageDigest' --output text)
  echo "${KIND}_image_uri = \"$REPO:$TAG\"        # tag"
  echo "${KIND}_image_uri = \"$REPO@$DIGEST\"     # same image pinned by digest"
fi
