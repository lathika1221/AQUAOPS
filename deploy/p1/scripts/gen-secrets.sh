#!/usr/bin/env bash
# Create the P1 public deployment's database passwords as files (Docker secrets).
#
#   sudo deploy/p1/scripts/gen-secrets.sh
#
# Existing non-empty files are never overwritten (use rotate-credentials.sh to change one).
# The directory is root:docker 0750. Each file is 0444 because the containers read it as their own
# non-root users (postgres uid 70, app uid 10001, cloudflared uid 65532); host users outside the
# docker group cannot reach it because of the directory mode.
#
# The Cloudflare tunnel token is NOT generated: the owner pastes it from the Cloudflare dashboard
# into "$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token" (an empty placeholder is created).
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"

umask 077
# root:docker 0750: the admin user (docker group, which is root-equivalent anyway) can start the stack;
# other host users cannot reach the files.
if [ "$(id -u)" = 0 ] && getent group docker >/dev/null 2>&1; then
  install -d -m 0750 -o root -g docker "$AQUAOPS_P1_SECRETS_DIR"
else
  install -d -m 0700 "$AQUAOPS_P1_SECRETS_DIR"     # non-root run (local smoke test): owned by the caller
fi
for s in db_owner_password db_app_password db_public_password; do
  f="$AQUAOPS_P1_SECRETS_DIR/$s"
  if [ -s "$f" ]; then
    log "keep existing $s"
    continue
  fi
  # 48 hex characters: no quoting issues in SQL literals or connection strings
  tmp="$(mktemp "$AQUAOPS_P1_SECRETS_DIR/.$s.XXXXXX")"
  python3 -c 'import secrets; print(secrets.token_hex(24))' >"$tmp"
  chmod 0444 "$tmp"
  mv -f "$tmp" "$f"
  log "created $s"
done
t="$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token"
if [ ! -e "$t" ]; then
  : >"$t"
  chmod 0444 "$t"
  log "created empty cloudflare_tunnel_token placeholder: paste the tunnel token into it before enabling the tunnel"
fi
log "secrets directory: $AQUAOPS_P1_SECRETS_DIR (never commit or copy these files off the host)"
