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


def bootstrap_roles(owner: DbSettings) -> None:
    """Create or update the login users for the pipeline and the dashboard (passwords from the environment)."""
    users = [(env("AQUAOPS_DB_APP_USER"), env("AQUAOPS_DB_APP_PASSWORD"), "aquaops_writer"),
             (env("AQUAOPS_DB_READER_USER"), env("AQUAOPS_DB_READER_PASSWORD"), "aquaops_dashboard")]
    conn = connect(owner, autocommit=True)
    with conn, conn.cursor() as cur:
        for user, pw, group in users:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,))
            verb = "ALTER" if cur.fetchone() else "CREATE"
            cur.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE").format(
                sql.Identifier(user), sql.Literal(pw)))
            cur.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(user)))
    conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m aquaops_stream.storage.migrate")
    ap.add_argument("--bootstrap-roles", action="store_true", help="create pipeline and dashboard login users")
    a = ap.parse_args()
    owner = DbSettings.from_env("owner")
    applied = migrate(owner)
    print("applied: " + (", ".join(applied) if applied else "nothing (schema up to date)"))
    if a.bootstrap_roles:
        bootstrap_roles(owner)
        print("roles: pipeline and dashboard users present")


if __name__ == "__main__":
    main()
