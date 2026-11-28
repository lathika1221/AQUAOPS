"""Replay producer: dataset-to-event mapping, deterministic interleaving, seeded test-traffic injection."""
from __future__ import annotations

import pandas as pd

from aquaops_stream.contracts.telemetry import decode_and_validate, encode, iso_us
from aquaops_stream.replay.cli import Injector, default_replay_id, interleave
from aquaops_stream.replay.datasets import MEAS_MAP, OPER_MAP, StreamSpec, row_events


def frame(n: int = 5) -> pd.DataFrame:
    d = {"time_utc": pd.date_range("2024-01-01", periods=n, freq="h"), "thermal_feasible": ["True"] * (n - 1) + ["False"],
         "sequence_no": range(n)}
    for c in set(MEAS_MAP.values()) | set(OPER_MAP.values()):
        d[c] = [10.0] * n
    d["m_t_wb_c"] = [8.0] * n
    d["cop"] = [float("nan")] * n
    # truth and labels exist in P0 datasets but must never be mapped
    d["leak_kg_h"] = [999.0] * n
    d["label_fault"] = [True] * n
    return pd.DataFrame(d)


def test_row_events_are_valid_and_exclude_truth():
    spec = StreamSpec("phoenix", "warm_water", "fault_injected")
    evs = list(row_events(spec, frame(), "r1", "open-meteo-archive", "era5", 32.0))
    assert len(evs) == 5
    for e in evs:
        assert not any(k.startswith("label_") or k == "leak_kg_h" for k in e)
        e["ingestion_time_utc"] = iso_us(pd.Timestamp.now(tz="UTC").to_pydatetime())
        decode_and_validate(encode(e))
    assert evs[0]["cop"] is None and evs[-1]["thermal_feasible"] is False and evs[0]["supply_setpoint_c"] == 32.0
    assert evs[0]["facility_id"] == "sim-phoenix-fault_injected" and evs[0]["synthetic"] is True


def test_interleave_is_time_ordered_and_keeps_stream_order():
    a = StreamSpec("dublin", "warm_water", "clean")
    b = StreamSpec("chennai", "chiller_tower", "clean")
    streams = [(s, row_events(s, frame(4), "r", "x", "y", 14.0)) for s in (a, b)]
    out = list(interleave(streams))
    times = [e["event_time_utc"] for e in out]
    assert times == sorted(times) and len(out) == 8
    for fid in ("sim-dublin-clean", "sim-chennai-clean"):
        seq = [e["sequence_no"] for e in out if e["facility_id"] == fid]
        assert seq == sorted(seq)


def test_default_replay_id_is_deterministic():
    p = {"sites": ["dublin"], "modes": ["warm_water"], "dataset": "clean", "start": "2024-01-01", "end": "2024-12-31", "speed": 1}
    assert default_replay_id(p) == default_replay_id({**p, "speed": 60})


def test_injector_is_seeded():
    def go(seed):
        inj = Injector(seed, 0.2, 0.2, 0.2, 0.2, 0.2)
        out = []
        for i in range(50):
            out += inj.apply(i, b"k", {"event_time_utc": f"2024-01-01T{i % 24:02d}:00:00Z", "makeup_kg_h": 1.0, "n": i})
        return out + inj.drain(), inj.counts
    assert go(1) == go(1)
    assert go(1) != go(2)
