"""Glue Data Catalog table definitions and controlled schema evolution.

Table schemas are generated from code (the P1 contract and the lake transforms), committed as
JSON under ``infra/glue/tables/`` and declared in Terraform. A crawler may run for *discovery*
with ``UpdateBehavior = LOG`` (it reports, never changes tables). Changes are applied only by
``plan_update``/``apply_update``: additive nullable columns are allowed automatically; removed,
renamed or retyped columns are refused and need a reviewed migration (new table version).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aquaops_stream.contracts.telemetry import FIELDS
from aquaops_stream.settings import ROOT

TABLE_DIR = ROOT / "infra" / "glue" / "tables"
_HIVE = {"str": "string", "float": "double", "bool": "boolean", "int": "bigint", "time": "string"}


def _cols(pairs: list[tuple[str, str, str]]) -> list[dict[str, str]]:
    return [{"Name": n, "Type": t, "Comment": c} for n, t, c in pairs]


def telemetry_columns() -> list[tuple[str, str, str]]:
    base = [(f.name, _HIVE[f.kind], (f.doc or f.unit)[:250]) for f in FIELDS if f.name not in ("site", "cooling_mode")]
    return base + [("event_time", "timestamp", "event hour (UTC)"), ("ingestion_time", "timestamp", "producer publish time"),
                   ("arrival_time", "timestamp", "Kinesis approximate arrival (null for backfill)"),
                   ("kinesis_shard_id", "string", ""), ("kinesis_sequence_number", "string", ""),
                   ("raw_object", "string", "raw-zone object holding the original record"),
                   ("source", "string", "kinesis | historical_backfill"), ("is_late", "boolean", "arrived after a later hour of its stream")]


SCORE_COLUMNS = [("event_id", "string", ""), ("event_time", "string", ""), ("detector_version", "string", ""),
                 ("facility_id", "string", ""), ("anomaly_score", "double", "max |z| of defined components"),
                 ("calibrated_threshold", "double", ""), ("anomaly_status", "string", "warming_up|normal|elevated|alarm"),
                 ("alarm", "boolean", ""), ("warmup_complete", "boolean", ""), ("dominant_residual", "string", ""),
                 ("e_hat_kg_h", "double", "modelled evaporation"), ("d_hat_kg_h", "double", "modelled drift"),
                 ("data_quality_status", "string", ""), ("score_time", "string", ""), ("synthetic", "boolean", "")]

GOLD_DAILY = [("facility_id", "string", ""), ("site", "string", ""), ("cooling_mode", "string", ""), ("dataset_variant", "string", ""),
              ("hours_observed", "bigint", ""), ("makeup_m3", "double", ""), ("blowdown_m3", "double", ""),
              ("mean_conductivity_us_cm", "double", ""), ("it_energy_mwh", "double", ""), ("cooling_energy_mwh", "double", ""),
              ("mean_t_wb_c", "double", ""), ("max_t_db_c", "double", ""), ("scored_hours", "bigint", ""),
              ("alarm_hours", "bigint", ""), ("max_anomaly_score", "double", ""), ("late_events", "bigint", ""),
              ("weather_source", "string", ""), ("completeness_ratio", "double", ""), ("consumption_m3_est", "double", ""),
              ("water_intensity_l_per_kwh", "double", "makeup litres per IT kWh (synthetic)"), ("synthetic", "boolean", "")]

PART_SILVER = [("event_date", "date", ""), ("site", "string", ""), ("cooling_mode", "string", "")]


def definitions() -> dict[str, dict[str, Any]]:
    """zone.table -> {columns, partition_keys, format, location suffix}."""
    return {
        "bronze.telemetry": {"columns": _cols([c for c in telemetry_columns() if c[0] not in ("source", "is_late")]),
                             "partition_keys": _cols([("ingest_date", "string", ""), ("site", "string", ""),
                                                      ("cooling_mode", "string", "")]),
                             "format": "parquet", "location": "bronze/telemetry/"},
        "silver.telemetry": {"columns": _cols(telemetry_columns()), "partition_keys": _cols(PART_SILVER),
                             "format": "iceberg", "location": "silver/telemetry/"},
        "silver.anomaly_scores": {"columns": _cols(SCORE_COLUMNS), "partition_keys": _cols(PART_SILVER),
                                  "format": "iceberg", "location": "silver/anomaly_scores/"},
        "gold.facility_daily": {"columns": _cols(GOLD_DAILY), "partition_keys": _cols([("event_date", "date", "")]),
                                "format": "parquet", "location": "gold/facility_daily/"},
    }


def write_definitions(path: Path = TABLE_DIR) -> list[Path]:
    path.mkdir(parents=True, exist_ok=True)
    out = []
    for name, d in definitions().items():
        p = path / f"{name}.json"
        p.write_text(json.dumps(d, indent=2) + "\n")
        out.append(p)
    return out


def plan_update(current: list[dict[str, str]], desired: list[dict[str, str]]) -> dict[str, Any]:
    cur = {c["Name"]: c["Type"] for c in current}
    des = {c["Name"]: c["Type"] for c in desired}
    added = [n for n in des if n not in cur]
    removed = [n for n in cur if n not in des]
    retyped = [n for n in des if n in cur and des[n] != cur[n]]
    return {"added": added, "removed": removed, "retyped": retyped, "compatible": not removed and not retyped,
            "action": "none" if not (added or removed or retyped) else ("add_columns" if not removed and not retyped else "refuse")}


def apply_update(glue: Any, database: str, table: str, desired: list[dict[str, str]]) -> dict[str, Any]:  # pragma: no cover - AWS
    t = glue.get_table(DatabaseName=database, Name=table)["Table"]
    plan = plan_update(t["StorageDescriptor"]["Columns"], desired)
    if plan["action"] == "refuse":
        raise RuntimeError(f"incompatible schema change for {database}.{table}: {plan}")
    if plan["action"] == "add_columns":
        keep = {k: v for k, v in t.items() if k in ("Name", "Description", "Owner", "Retention", "StorageDescriptor",
                                                    "PartitionKeys", "TableType", "Parameters")}
        cols = t["StorageDescriptor"]["Columns"] + [c for c in desired if c["Name"] in plan["added"]]
        keep["StorageDescriptor"] = {**t["StorageDescriptor"], "Columns": cols}
        glue.update_table(DatabaseName=database, TableInput=keep)
    return plan


if __name__ == "__main__":
    for p in write_definitions():
        print(p.relative_to(ROOT))
