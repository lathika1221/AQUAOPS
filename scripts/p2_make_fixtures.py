"""Regenerate the deterministic P2 fixture datasets from the P0 processed data.

    python scripts/p2_make_fixtures.py          # needs `make data` first

* ``tests/p2/fixtures/telemetry_events_v1.jsonl.gz``: actual P1 contract events (all 12
  streams, 2024-01-01T00 .. 2024-01-02T23, fault-injected and clean), with a fixed
  ``ingestion_time_utc`` so the file is byte-for-byte reproducible.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aquaops_aws.ingest.kinesis_producer import replay_events  # noqa: E402
from aquaops_aws.objectstore import jsonl_gz  # noqa: E402
from aquaops_stream.contracts.telemetry import iso_us, parse_time  # noqa: E402

OUT = ROOT / "tests" / "p2" / "fixtures" / "telemetry_events_v1.jsonl.gz"
LANDING = ROOT / "tests" / "p2" / "fixtures" / "landing"
# two streams, 2023-12-01 .. 2024-01-31: enough history for the detector warm-up (348 h) inside January
LANDING_STREAMS = (("eval", "dublin", "warm_water"), ("clean", "chennai", "chiller_tower"))


def main() -> None:
    events = []
    for ds in ("fault-injected", "clean"):
        _, evs = replay_events("all", "all", ds, "2024-01-01", "2024-01-02", replay_id="replay-p2-fixture")
        events += evs
    events.sort(key=lambda e: (e["event_time_utc"], e["facility_id"], e["cooling_mode"]))
    for e in events:   # deterministic "publish" time: 90 s after the measurement hour
        e["ingestion_time_utc"] = iso_us(parse_time(e["event_time_utc"]) + timedelta(seconds=90))
    OUT.write_bytes(jsonl_gz(events))
    print(f"wrote {len(events)} events to {OUT.relative_to(ROOT)}")
    import gzip

    import pandas as pd

    from aquaops_stream.replay.datasets import USECOLS
    from aquaops_stream.settings import processed_dir
    LANDING.mkdir(parents=True, exist_ok=True)
    for var, site, mode in LANDING_STREAMS:
        df = pd.read_csv(processed_dir() / f"{var}_{site}_{mode}.csv.gz", usecols=USECOLS, dtype=str)
        df = df[(df.time_utc >= "2023-12-01") & (df.time_utc < "2024-02-01")][USECOLS]
        out = LANDING / f"{var}_{site}_{mode}.csv.gz"
        with gzip.GzipFile(out, "wb", mtime=0) as fh:          # deterministic bytes
            fh.write(df.to_csv(index=False).encode())
        print(f"wrote {len(df)} rows to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
