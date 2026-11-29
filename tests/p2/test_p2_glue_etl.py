"""Glue ETL job (raw -> bronze/quarantine -> silver -> gold) on local PySpark.

Local Spark with Parquet tables. This verifies the job logic; it does not verify Glue
itself (job runtime, DPUs, Glue Data Catalog, Iceberg), which needs a run on AWS.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("pyspark")
pytest.importorskip("moto")

from aquaops_aws import lake  # noqa: E402
from aquaops_aws.spark.jobs import glue_telemetry_etl  # noqa: E402
from aquaops_stream.contracts.telemetry import encode, stream_key  # noqa: E402
from tests.p2.lakehelpers import build_lake  # noqa: E402


@pytest.fixture(scope="module")
def spark():
    from aquaops_aws.spark.session import get_spark
    s = get_spark("aquaops-tests", "local", shuffle_partitions=4)
    yield s


def _bad(events):
    e = dict(events[5]); e["t_wb_c"] = e["t_db_c"] + 3                        # physically inconsistent
    f = dict(events[6]); f["event_time_utc"] = f["event_time_utc"].replace("Z", "+05:30")
    g = dict(events[7])
    return [(stream_key(e["facility_id"], e["cooling_mode"]), encode(e)),
            (stream_key(f["facility_id"], f["cooling_mode"]), encode(f)),
            ("wrong|key", encode(g)),                                         # partition key mismatch
            ("k", b"\xff\xfe not utf8")]


def test_glue_etl_end_to_end_and_rerun_is_idempotent(moto_aws, spark, fixture_events, tmp_path):
    root = str(tmp_path / "lake")
    late = fixture_events[30]                                                   # re-sent after newer hours: duplicate
    store, _ = build_lake(root, fixture_events, _bad(fixture_events) + [(stream_key(late["facility_id"], late["cooling_mode"]), encode(late))])
    rep = glue_telemetry_etl.run({"lake-root": root, "ingest-dates": "all", "run-id": "t1"})
    assert rep["status"] == "succeeded"
    assert rep["raw"]["lines"] == len(fixture_events) + 5
    assert rep["quarantine"]["by_reason"] == {"physically_inconsistent": 1, "invalid_timestamp": 1,
                                              "partition_key_mismatch": 1, "malformed_json": 1}
    assert rep["silver_telemetry"]["duplicates_dropped"] == 1
    silver = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY))
    assert silver.count() == len(fixture_events) and silver.select("event_id").distinct().count() == len(fixture_events)
    assert silver.filter("synthetic = false").count() == 0
    parts = {(r.event_date.isoformat(), r.site, r.cooling_mode) for r in silver.select("event_date", "site", "cooling_mode").distinct().collect()}
    assert len(parts) == 2 * 3 * 2
    paths = sorted(p.relative_to(tmp_path / "lake").as_posix() for p in (tmp_path / "lake" / "silver" / "telemetry").rglob("*.parquet"))
    assert paths[0].startswith("silver/telemetry/event_date=2024-01-01/site=chennai/cooling_mode=chiller_tower/")
    assert len(paths) == len(parts), "one file per partition (no small files)"
    gold = spark.read.parquet(lake.join(root, lake.GOLD_FACILITY_DAILY))
    assert gold.count() == 12 * 2 and gold.filter("hours_observed != 24").count() == 0
    scores = spark.read.parquet(lake.join(root, lake.SILVER_SCORES))
    assert scores.count() == len(fixture_events)                                # every valid event scored once
    assert {q["rule"]: q["passed"] for q in rep["quality"]}["event_id_unique"]
    before = sorted(map(tuple, silver.orderBy("event_id").select("event_id", "makeup_kg_h", "is_late").collect()))
    g_before = sorted(map(tuple, gold.drop("weather_source").collect()))
    rep2 = glue_telemetry_etl.run({"lake-root": root, "ingest-dates": rep["silver_telemetry"] and "2026-11-27", "run-id": "t2"})
    silver2 = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY))
    assert sorted(map(tuple, silver2.orderBy("event_id").select("event_id", "makeup_kg_h", "is_late").collect())) == before
    assert sorted(map(tuple, spark.read.parquet(lake.join(root, lake.GOLD_FACILITY_DAILY)).drop("weather_source").collect())) == g_before
    assert rep2["silver_telemetry"]["duplicates_dropped"] == len(fixture_events) + 1  # existing rows win, nothing new
    report = json.loads(Path(root, "reports/glue_telemetry_etl/run_id=t1/report.json").read_text())
    assert report["zones"]["raw/telemetry"]["objects"] >= 3


def test_late_event_is_flagged(moto_aws, spark, fixture_events, tmp_path):
    root = str(tmp_path / "lake")
    one = [e for e in fixture_events if e["facility_id"] == "sim-dublin-clean" and e["cooling_mode"] == "warm_water"]
    order = one[:10] + one[11:20] + [one[10]] + one[20:]                       # hour 10 arrives after hour 19
    build_lake(root, order)
    glue_telemetry_etl.run({"lake-root": root, "ingest-dates": "all", "run-id": "late"})
    silver = spark.read.parquet(lake.join(root, lake.SILVER_TELEMETRY))
    late = [r.event_time_utc for r in silver.filter("is_late").collect()]
    assert late == [one[10]["event_time_utc"]]
