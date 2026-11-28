"""Source-to-target reconciliation of replicated operational tables.

Compares the Aurora table (source) with the CDC snapshot in the lake (target, live rows):
row counts, keys missing on either side, and rows whose canonical content differs.
Canonical form: timestamps as UTC microseconds, floats by ``repr``, JSON with sorted keys.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any, Iterable

from aquaops_aws.cdc.emulator import canonical_json


def canon(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, datetime):
        if v.tzinfo is None:                     # Spark/Parquet timestamps are UTC-adjusted but read back naive
            v = v.replace(tzinfo=timezone.utc)
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if hasattr(v, "to_pydatetime"):
        return canon(v.to_pydatetime())
    if isinstance(v, float):
        return None if math.isnan(v) else repr(v)
    if isinstance(v, (dict, list)):
        return canonical_json(v)
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return canonical_json(v)
        except ValueError:
            return v
    return v if isinstance(v, (str, bool, int)) else str(v)


def row_hash(row: dict[str, Any], cols: list[str]) -> str:
    return hashlib.sha256(json.dumps([canon(row.get(c)) for c in cols], separators=(",", ":")).encode()).hexdigest()


def reconcile_table(table: str, source: Iterable[dict[str, Any]], target: Iterable[dict[str, Any]], pk: list[str],
                    cols: list[str], sample: int = 5) -> dict[str, Any]:
    src = {tuple(r[k] for k in pk): r for r in source}
    tgt = {tuple(r[k] for k in pk): r for r in target}
    missing = sorted(set(src) - set(tgt))
    extra = sorted(set(tgt) - set(src))
    diff = [k for k in set(src) & set(tgt) if row_hash(src[k], cols) != row_hash(tgt[k], cols)]
    return {"table": table, "source_rows": len(src), "target_rows": len(tgt), "missing_in_target": len(missing),
            "extra_in_target": len(extra), "content_mismatch": len(diff),
            "sample_missing": [list(map(str, k)) for k in missing[:sample]],
            "sample_mismatch": [list(map(str, k)) for k in sorted(diff)[:sample]],
            "passed": not missing and not extra and not diff}
