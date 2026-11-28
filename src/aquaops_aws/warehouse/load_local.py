"""LOCAL ONLY: load lake tables into PostgreSQL schemas that stand in for Redshift Spectrum.

On AWS the warehouse reads the same tables in place through external schemas
(``infra/redshift/external_schemas.sql``); nothing is copied. Locally, PostgreSQL cannot read
Parquet, so this loader copies each table into ``lake_silver`` / ``lake_gold`` with the same
column names, which lets the identical dbt models run against both.
"""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.dataset as ds

from aquaops_aws import lake
from aquaops_aws.cdc.tables import PRIMARY_KEYS

TABLES = {("lake_silver", "telemetry"): lake.SILVER_TELEMETRY, ("lake_silver", "anomaly_scores"): lake.SILVER_SCORES,
          ("lake_gold", "facility_daily"): lake.GOLD_FACILITY_DAILY,
          **{("lake_silver", f"ops_{t}"): f"{lake.SILVER}/ops_{t}" for t in PRIMARY_KEYS}}


def pg_type(t: pa.DataType) -> str:
    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_integer(t):
        return "bigint"
    if pa.types.is_floating(t):
        return "double precision"
    if pa.types.is_timestamp(t):
        return "timestamptz" if t.tz else "timestamp"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_dictionary(t):
        return pg_type(t.value_type)
    return "text"


def read_table(path: Path) -> pa.Table:
    part = ds.partitioning(flavor="hive")
    tbl = ds.dataset(str(path), format="parquet", partitioning=part, exclude_invalid_files=True).to_table()
    cols = []
    for name in tbl.column_names:
        c = tbl.column(name)
        if pa.types.is_dictionary(c.type):
            c = c.cast(c.type.value_type)
        if name == "event_date" and not pa.types.is_date(c.type):
            c = c.cast(pa.string()).cast(pa.date32())
        cols.append(c)
    return pa.table(cols, names=tbl.column_names)


def load(conn: Any, lake_root: str) -> dict[str, int]:
    out = {}
    with conn.cursor() as cur:
        for (schema, name), rel in TABLES.items():
            path = Path(lake_root) / rel
            if not path.exists():
                continue
            tbl = read_table(path)
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            cur.execute(f"DROP TABLE IF EXISTS {schema}.{name} CASCADE")
            cols = ", ".join(f'"{f.name}" {pg_type(f.type)}' for f in tbl.schema)
            cur.execute(f"CREATE TABLE {schema}.{name} ({cols})")
            names = ", ".join(f'"{n}"' for n in tbl.column_names)
            with cur.copy(f"COPY {schema}.{name} ({names}) FROM STDIN") as cp:
                for row in tbl.to_pylist():
                    cp.write_row([json.dumps(v) if isinstance(v, (dict, list)) else v for v in row.values()])
            out[f"{schema}.{name}"] = tbl.num_rows
    conn.commit()
    return out


def main() -> None:                                    # pragma: no cover - CLI
    import psycopg
    ap = argparse.ArgumentParser()
    ap.add_argument("--lake-root", required=True)
    ap.add_argument("--dsn", required=True)
    a = ap.parse_args()
    with psycopg.connect(a.dsn) as c:
        print(json.dumps(load(c, a.lake_root), indent=2))


if __name__ == "__main__":
    main()
