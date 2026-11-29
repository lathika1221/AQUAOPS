"""EMR Serverless backfill + reconciliation job on local PySpark (logic only; not EMR itself)."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyspark")
pytest.importorskip("moto")

from aquaops_aws import lake  # noqa: E402
from aquaops_aws.spark import backfill as bf  # noqa: E402
from aquaops_aws.spark.jobs import emr_backfill_reconcile as emr, glue_telemetry_etl  # noqa: E402
from aquaops_stream import p0  # noqa: E402
from aquaops_stream.replay.cli import interleave  # noqa: E402
from aquaops_stream.replay.datasets import StreamSpec, row_events  # noqa: E402
from tests.p2.conftest import FIXTURES  # noqa: E402
from tests.p2.lakehelpers import build_lake  # noqa: E402

LANDING = FIXTURES / "landing"


@pytest.fixture(scope="module")
def spark():
    from aquaops_aws.spark.session import get_spark
    return get_spark("aquaops-tests", "local", shuffle_partitions=4)


def p1_events(start: str, end: str) -> list[dict]:
    """The P1 replay events for the landing fixture files (P1 code path, not the Spark mapping)."""
    cfg = p0.load_cfg()
    streams = []
    for f in sorted(LANDING.glob("*.csv.gz")):
        var, site, mode = f.name[:-7].split("_", 2)
        spec = StreamSpec(site, mode, "fault_injected" if var == "eval" else "clean")
        df = pd.read_csv(f, parse_dates=["time_utc"])
        df["sequence_no"] = np.arange(len(df))
        df = df[(df.time_utc >= start) & (df.time_utc <= end)].reset_index(drop=True)
        streams.append((spec, row_events(spec, df, "replay-p2-test", "open-meteo-archive", "era5", p0.supply_setpoint_c(cfg, mode))))
    out = list(interleave(streams))
    for e in out:                       # the producer stamps this at publish; fixed here for determinism
        e["ingestion_time_utc"] = e["event_time_utc"].replace("Z", ".000000Z")
    return out


def _landing(root: Path) -> None:
    dst = root / lake.LANDING_HISTORICAL
    dst.mkdir(parents=True)
    for f in LANDING.glob("*.csv.gz"):
        shutil.copy(f, dst / f.name)


def test_historical_mapping_matches_p1_row_events(spark, tmp_path):
    _landing(tmp_path)
    rows = bf.historical_rows(spark, str(tmp_path), "2024-01-10", "2024-01-10T23:00:00", "2026-11-28T00:00:00Z")
    got = {r["event_id"]: r.asDict() for r in rows.collect()}
    want = p1_events("2024-01-10", "2024-01-10 23:00")
    assert len(got) == len(want) == 48
    for ev in want:
        g = got[ev["event_id"]]
        for k, v in ev.items():
            if k == "cooling_power_kw":                # derived; Python 3.12 sum() is compensated
                assert g[k] == pytest.approx(v, rel=1e-12, abs=1e-12)
            elif k not in ("replay_id", "ingestion_time_utc"):                     # provenance label, not part of the event identity
                assert g[k] == v, (k, g[k], v)
        assert g["replay_id"] == "historical-backfill"


def test_backfill_reconciles_with_streaming_path(moto_aws, spark, tmp_path):
    root = tmp_path / "lake"
    build_lake(str(root), p1_events("2024-01-01", "2024-01-31 23:00"))
    assert glue_telemetry_etl.run({"lake-root": str(root), "ingest-dates": "all", "run-id": "g"})["status"] == "succeeded"
    _landing(root)
    args = {"lake-root": str(root), "start": "2023-12-01", "end": "2024-01-31T23:00:00", "compare-start": "2024-01-01",
            "compare-end": "2024-01-31", "run-id": "e1", "shuffle-partitions": "4"}
    with pytest.raises(RuntimeError, match="injected"):
        emr.run({**args, "fail-after": "score"})                    # attempt 1 fails after writing scores
    rep = emr.run(args)                                             # attempt 2 (retry) overwrites the same partitions
    rec = rep["reconciliation"]
    assert rep["status"] == "succeeded", rec
    assert rec["telemetry"] == {"both": 1488, "backfill_only": 0, "streaming_only": 0, "value_mismatch": 0, "passed": True}
    assert rec["scores"]["compared"] == 2 * (744 - 603) and rec["scores"]["max_abs_diff"] < 1e-9 and rec["scores"]["alarm_mismatches"] == 0
    assert rec["gold_glue_vs_emr"]["passed"] and rec["gold_glue_vs_emr"]["rows"] == 62
    assert rec["dimension_join_unmatched"] == 0
    assert rep["plans"]["silver_read"]["partition_filters"] and rep["plans"]["silver_read"]["pushed_filters"]
    assert rep["plans"]["dimension_join"]["broadcast_hash_join"] and rep["plans"]["score"]["adaptive"]
    silver = spark.read.parquet(str(root / lake.SILVER_TELEMETRY))
    assert silver.count() == 2 * (31 + 31) * 24 and silver.select("event_id").distinct().count() == silver.count()
    # December came only from the backfill; January keeps the Kinesis copies (they arrived first)
    by = {(r.source, r.m): r["count"] for r in silver.withColumn("m", silver.event_date.substr(1, 7)).groupBy("source", "m").count().collect()}
    assert by == {("historical_backfill", "2023-12"): 1488, ("kinesis", "2024-01"): 1488}
    scores = spark.read.parquet(str(root / lake.SILVER_BACKFILL_SCORES))
    assert scores.count() == 2976 and scores.select("event_id").distinct().count() == 2976
