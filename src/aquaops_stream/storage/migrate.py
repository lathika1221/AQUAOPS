"""Apply SQL migrations in db/migrations in version order, once each, with checksums.

    python -m aquaops_stream.storage.migrate --bootstrap-roles     # owner credentials from the environment

Each migration runs in its own transaction. An applied migration whose file has
changed is refused (migrations are append-only).
"""
from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path

from psycopg import sql

from aquaops_stream.settings import ROOT, DbSettings, env
from aquaops_stream.storage.db import connect, with_retry

MIGRATIONS = ROOT / "db" / "migrations"
NAME = re.compile(r"^V(\d{3})__([a-z0-9_]+)\.sql$")


def migration_files(path: Path = MIGRATIONS) -> list[tuple[int, str, Path]]:
    out = []
    for p in sorted(path.glob("V*.sql")):
        m = NAME.match(p.name)
        if not m:
            raise ValueError(f"bad migration file name {p.name}")
        out.append((int(m.group(1)), m.group(2), p))
    return out


def migrate(owner: DbSettings, path: Path = MIGRATIONS) -> list[str]:
    conn = with_retry(lambda: connect(owner), attempts=20, base_s=1.0, cap_s=5.0)
    applied_now = []
    with conn:
        with conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                version integer PRIMARY KEY, name text NOT NULL, sha256 text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now())""")
            conn.commit()
            cur.execute("SELECT version, sha256 FROM schema_migrations")
            done = dict(cur.fetchall())
        for version, name, p in migration_files(path):
            body = p.read_text()
            digest = hashlib.sha256(body.encode()).hexdigest()
            if version in done:
                if done[version] != digest:
                    raise RuntimeError(f"migration V{version:03d} changed after it was applied; add a new migration instead")
                continue
            with conn.transaction(), conn.cursor() as cur:
                cur.execute(body)  # type: ignore[arg-type]   # trusted file from the repository
                cur.execute("INSERT INTO schema_migrations (version, name, sha256) VALUES (%s, %s, %s)", (version, name, digest))
            applied_now.append(p.name)
    conn.close()
    return applied_now


# The schema with the public views comes first; base tables are not readable by this role anyway.
PUBLIC_SEARCH_PATH = ("aquaops_public", "public")
PUBLIC_ROLE_SETTINGS = {
    "default_transaction_read_only": "on",
    "statement_timeout": "20s",
    "idle_in_transaction_session_timeout": "60s",
}
PUBLIC_CONNECTION_LIMIT = 20


def bootstrap_roles(owner: DbSettings) -> None:
    """Create or update the login users (passwords from the environment).

    The pipeline user is always required. The dashboard user (read + incident acknowledgement) is
    created when AQUAOPS_DB_READER_USER is set (always in local development). The public read-only
    demo user is created only when AQUAOPS_DB_PUBLIC_USER is set (deploy/p1).
    """
    users = [(env("AQUAOPS_DB_APP_USER"), env("AQUAOPS_DB_APP_PASSWORD"), "aquaops_writer")]
    if env("AQUAOPS_DB_READER_USER", ""):
        users.append((env("AQUAOPS_DB_READER_USER"), env("AQUAOPS_DB_READER_PASSWORD"), "aquaops_dashboard"))
    conn = connect(owner, autocommit=True)
    with conn, conn.cursor() as cur:
        for user, pw, group in users:
            _login(cur, user, pw, group)
    conn.close()
    if env("AQUAOPS_DB_PUBLIC_USER", ""):
        bootstrap_public_user(owner, env("AQUAOPS_DB_PUBLIC_USER"), env("AQUAOPS_DB_PUBLIC_PASSWORD"))


def _login(cur, user: str, pw: str, group: str) -> None:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,))
    verb = "ALTER" if cur.fetchone() else "CREATE"
    cur.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE").format(
        sql.Identifier(user), sql.Literal(pw)))
    cur.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(user)))


def bootstrap_public_user(owner: DbSettings, user: str, pw: str) -> None:
    """Login user for the public read-only dashboard: member of aquaops_public_reader only."""
    reserved = {owner.user, env("AQUAOPS_DB_APP_USER", ""), env("AQUAOPS_DB_READER_USER", "")}
    if user in reserved:
        raise RuntimeError("AQUAOPS_DB_PUBLIC_USER must be a separate user, not the owner, pipeline or dashboard user")
    conn = connect(owner, autocommit=True)
    with conn, conn.cursor() as cur:
        _login(cur, user, pw, "aquaops_public_reader")
        ident = sql.Identifier(user)
        cur.execute(sql.SQL("ALTER ROLE {} CONNECTION LIMIT {}").format(ident, sql.Literal(PUBLIC_CONNECTION_LIMIT)))
        # the public user must be a member of the public group only
        cur.execute("""SELECT g.rolname FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
                       JOIN pg_roles u ON u.oid = m.member WHERE u.rolname = %s""", (user,))
        for (g,) in cur.fetchall():
            if g != "aquaops_public_reader":
                cur.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(g), ident))
        cur.execute(sql.SQL("ALTER ROLE {} SET search_path = {}").format(
            ident, sql.SQL(", ").join(sql.Identifier(x) for x in PUBLIC_SEARCH_PATH)))
        for k, v in PUBLIC_ROLE_SETTINGS.items():
            cur.execute(sql.SQL("ALTER ROLE {} SET {} = {}").format(ident, sql.Identifier(k), sql.Literal(v)))
    conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.storage.migrate")
    ap.add_argument("--bootstrap-roles", action="store_true",
                    help="create the pipeline, dashboard and (if configured) public read-only login users")
    a = ap.parse_args()
    owner = DbSettings.from_env("owner")
    applied = migrate(owner)
    print("applied: " + (", ".join(applied) if applied else "nothing (schema up to date)"))
    if a.bootstrap_roles:
        bootstrap_roles(owner)
        print("roles: login users present" + (" (including the public read-only user)" if env("AQUAOPS_DB_PUBLIC_USER", "") else ""))


if __name__ == "__main__":
    main()
