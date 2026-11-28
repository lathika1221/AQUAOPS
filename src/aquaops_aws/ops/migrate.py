"""Apply the Aurora operational migrations (db/aurora/migrations) and seed reference data.

    python -m aquaops_aws.ops.migrate --dsn postgresql://... [--seed]          # direct connection
    migrate_data_api(...)                                                        # RDS Data API (AWS, from Airflow)

Each file runs once (``ops.schema_migrations``) inside a transaction. The Data API executes
one statement per call, so files are split on statement boundaries outside ``$$`` bodies.
Seeds come from the P0 configuration (sites, facility design, set points), never hand-typed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterator

from aquaops_stream.settings import ROOT

MIGRATIONS = ROOT / "db" / "aurora" / "migrations"
CLIMATE = {"phoenix": "hot-arid", "dublin": "temperate-oceanic", "chennai": "hot-humid"}


def split_statements(sql: str) -> list[str]:
    out, buf, in_dollar = [], [], False
    for line in sql.splitlines():
        stripped = line.strip()
        if not in_dollar and (not stripped or stripped.startswith("--")) and not buf:
            continue
        buf.append(line)
        if line.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        if not in_dollar and stripped.endswith(";"):
            stmt = "\n".join(buf).strip()
            if stmt.rstrip(";").strip():
                out.append(stmt)
            buf = []
    if "".join(buf).strip():
        out.append("\n".join(buf).strip())
    return out


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS.glob("A*.sql"), key=lambda p: int(re.match(r"A(\d+)", p.name).group(1)))


def seed_statements() -> Iterator[tuple[str, dict[str, Any]]]:
    from aquaops_stream import p0
    from aquaops_stream.contracts.telemetry import facility_id
    from aquaops_stream.detection.model import load_all
    from aquaops_stream.settings import MODES, SITES
    cfg = p0.load_cfg()
    models = load_all()
    w = cfg["weather"]
    for s in SITES:
        m = w["sites"][s]
        yield ("INSERT INTO ops.locations (site, display_name, latitude, longitude, local_tz, climate, weather_source, weather_model) "
               "VALUES (:site, :name, :lat, :lon, :tz, :climate, :src, :model) ON CONFLICT (site) DO UPDATE SET "
               "display_name = EXCLUDED.display_name, latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, "
               "local_tz = EXCLUDED.local_tz, climate = EXCLUDED.climate, weather_source = EXCLUDED.weather_source, "
               "weather_model = EXCLUDED.weather_model",
               {"site": s, "name": m["name"], "lat": float(m["latitude"]), "lon": float(m["longitude"]), "tz": m["local_tz"],
                "climate": CLIMATE[s], "src": w["source"], "model": w["model"]})
        for v in ("clean", "fault_injected"):
            fid = facility_id(s, v)
            yield ("INSERT INTO ops.facilities (facility_id, site, dataset_variant, display_name, it_design_kw) "
                   "VALUES (:fid, :site, :v, :name, :kw) ON CONFLICT (facility_id) DO UPDATE SET display_name = EXCLUDED.display_name, "
                   "it_design_kw = EXCLUDED.it_design_kw",
                   {"fid": fid, "site": s, "v": v, "name": f"Simulated facility, {m['name']} ({v.replace('_', '-')})",
                    "kw": float(cfg["facility"]["it_power_design_kw"])})
            for mode in MODES:
                design = {k: v2 for k, v2 in cfg[{"chiller_tower": "chiller", "warm_water": "warm_water"}[mode]].items()}
                yield ("INSERT INTO ops.cooling_systems (facility_id, cooling_mode, supply_setpoint_c, design, detector_version) "
                       "VALUES (:fid, :mode, :sp, CAST(:design AS jsonb), :dv) ON CONFLICT (facility_id, cooling_mode) DO UPDATE SET "
                       "supply_setpoint_c = EXCLUDED.supply_setpoint_c, design = EXCLUDED.design, "
                       "detector_version = EXCLUDED.detector_version, "
                       "config_version = ops.cooling_systems.config_version + "
                       "CASE WHEN (ops.cooling_systems.design, ops.cooling_systems.detector_version, ops.cooling_systems.supply_setpoint_c) "
                       "IS DISTINCT FROM (EXCLUDED.design, EXCLUDED.detector_version, EXCLUDED.supply_setpoint_c) THEN 1 ELSE 0 END",
                       {"fid": fid, "mode": mode, "sp": p0.supply_setpoint_c(cfg, mode), "design": json.dumps(design, sort_keys=True),
                        "dv": models[(s, mode)].detector_version})


def _pg(sql: str) -> str:
    return re.sub(r"(?<!:):(\w+)", r"%(\1)s", sql)


def migrate_psycopg(conn: Any, seed: bool = False) -> list[str]:
    applied = []
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS ops")
        cur.execute("CREATE TABLE IF NOT EXISTS ops.schema_migrations (version text PRIMARY KEY, sha256 text NOT NULL, "
                    "applied_at timestamptz NOT NULL DEFAULT now())")
        cur.execute("SELECT version, sha256 FROM ops.schema_migrations")
        done = dict(cur.fetchall())
    for f in migration_files():
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        if f.name in done:
            if done[f.name] != sha:
                raise RuntimeError(f"migration {f.name} changed after it was applied")
            continue
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(f.read_text())
            cur.execute("INSERT INTO ops.schema_migrations (version, sha256) VALUES (%s, %s)", (f.name, sha))
        applied.append(f.name)
    if seed:
        with conn.transaction(), conn.cursor() as cur:
            for sql, params in seed_statements():
                cur.execute(_pg(sql), params)
    return applied


def migrate_data_api(client: Any, cluster_arn: str, secret_arn: str, database: str, seed: bool = False) -> list[str]:  # pragma: no cover
    """Same as ``migrate_psycopg`` through the RDS Data API (Aurora in private subnets, no bastion)."""
    kw = {"resourceArn": cluster_arn, "secretArn": secret_arn, "database": database}
    ex = lambda sql, tx=None, params=None: client.execute_statement(  # noqa: E731
        sql=sql, **kw, **({"transactionId": tx} if tx else {}), **({"parameters": params} if params else {}))
    ex("CREATE SCHEMA IF NOT EXISTS ops")
    ex("CREATE TABLE IF NOT EXISTS ops.schema_migrations (version text PRIMARY KEY, sha256 text NOT NULL, "
       "applied_at timestamptz NOT NULL DEFAULT now())")
    done = {r[0]["stringValue"]: r[1]["stringValue"] for r in ex("SELECT version, sha256 FROM ops.schema_migrations")["records"]}
    applied = []
    for f in migration_files():
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        if f.name in done:
            if done[f.name] != sha:
                raise RuntimeError(f"migration {f.name} changed after it was applied")
            continue
        tx = client.begin_transaction(**kw)["transactionId"]
        try:
            for stmt in split_statements(f.read_text()):
                ex(stmt, tx)
            ex("INSERT INTO ops.schema_migrations (version, sha256) VALUES (:v, :s)", tx,
               [{"name": "v", "value": {"stringValue": f.name}}, {"name": "s", "value": {"stringValue": sha}}])
            client.commit_transaction(resourceArn=cluster_arn, secretArn=secret_arn, transactionId=tx)
        except Exception:
            client.rollback_transaction(resourceArn=cluster_arn, secretArn=secret_arn, transactionId=tx)
            raise
        applied.append(f.name)
    if seed:
        from aquaops_aws.ops.incidents import DataApiIncidentSink
        for sql, params in seed_statements():
            ex(sql, None, [{"name": k, "value": DataApiIncidentSink._field(v)} for k, v in params.items()])
    return applied


def main() -> None:                                          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(prog="python -m aquaops_aws.ops.migrate")
    ap.add_argument("--dsn", default=os.environ.get("AQUAOPS_OPS_DSN"))
    ap.add_argument("--seed", action="store_true")
    a = ap.parse_args()
    import psycopg
    with psycopg.connect(a.dsn) as conn:
        print(json.dumps({"applied": migrate_psycopg(conn, a.seed), "seeded": a.seed}))


if __name__ == "__main__":
    main()
