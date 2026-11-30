#!/usr/bin/env bash
# Rotate one credential of the P1 public deployment without downtime beyond a container restart.
#
#   sudo deploy/p1/scripts/rotate-credentials.sh app       pipeline login (consumer, replay)
#   sudo deploy/p1/scripts/rotate-credentials.sh public    public read-only dashboard login
#   sudo deploy/p1/scripts/rotate-credentials.sh owner     database owner (migrations, backups)
#   sudo deploy/p1/scripts/rotate-credentials.sh tunnel    re-reads a NEW token you already wrote to
#                                                          $AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token.new
#
# The new password is generated on the host, applied with ALTER ROLE (SQL sent on stdin, never on a
# command line), then the secret file is replaced atomically and only the services that use it are
# recreated. The old secret file is kept as <name>.previous (0400) until the next rotation.
set -euo pipefail
# shellcheck source=deploy/p1/scripts/lib.sh
. "$(dirname "$0")/lib.sh"
require_secrets

which="${1:-}"
case "$which" in
  app)    user="$AQUAOPS_DB_APP_USER";    file=db_app_password;    services=(consumer) ;;
  public) user="$AQUAOPS_DB_PUBLIC_USER"; file=db_public_password; services=(dashboard) ;;
  owner)  user="$AQUAOPS_DB_OWNER_USER";  file=db_owner_password;  services=() ;;
  tunnel)
    new="$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token.new"
    [ -s "$new" ] || die "write the new token (from the Cloudflare dashboard) to $new first"
    cur="$AQUAOPS_P1_SECRETS_DIR/cloudflare_tunnel_token"
    cp -p "$cur" "$cur.previous" && chmod 0400 "$cur.previous"
    chmod 0444 "$new" && mv -f "$new" "$cur"
    dc --profile tunnel up -d --force-recreate --no-deps cloudflared
    log "tunnel token replaced; revoke the old token in Cloudflare once the tunnel shows healthy"
    exit 0 ;;
  *) sed -n '2,13p' "$0"; exit 2 ;;
esac

umask 077
cur="$AQUAOPS_P1_SECRETS_DIR/$file"
tmp="$(mktemp "$AQUAOPS_P1_SECRETS_DIR/.$file.XXXXXX")"
python3 -c 'import secrets; print(secrets.token_hex(24))' >"$tmp"
pw="$(cat "$tmp")"
[[ "$pw" =~ ^[0-9a-f]{48}$ ]] || die "generated password has an unexpected format"
printf 'ALTER ROLE "%s" PASSWORD %s;\n' "$user" "'$pw'" | psql_owner >/dev/null
unset pw
cp -p "$cur" "$cur.previous" && chmod 0400 "$cur.previous"
chmod 0444 "$tmp" && mv -f "$tmp" "$cur"
log "password for $user changed in the database and in $cur"
if [ "${#services[@]}" -gt 0 ]; then
  dc up -d --wait --force-recreate --no-deps "${services[@]}"
  log "recreated: ${services[*]}"
fi
[ "$which" = owner ] && log "the owner password is read by migrate (next run) and by TimescaleDB only at first initialization"
log "done"
