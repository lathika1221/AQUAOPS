#!/usr/bin/env bash
# Kept for existing docs and habits: same as `scripts/p2_build_image.sh lambda [--push <repo>]`.
exec "$(dirname "$0")/p2_build_image.sh" lambda "$@"
