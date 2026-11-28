import numpy as np
import pandas as pd
import pytest

from faults.events import FaultEvent, events_frame, events_to_arrays, generate_schedule
from simulation.rng import rng_for


def test_labels_and_arrays():
    evs = [FaultEvent("a", "leak", 10, 20, 500.0), FaultEvent("b", "stuck_blowdown", 30, 35, 0.0),
           FaultEvent("c", "makeup_meter_drift", 40, 64, 2.4), FaultEvent("d", "fan_staging", 70, 80, 0.97, False, {"power_mult": 1.3})]
    a = events_to_arrays(evs, 100)
    assert a.leak_lph[10:20].tolist() == [500.0] * 10 and a.leak_lph[:10].sum() == 0 and a.leak_lph[20:].sum() == 0
    assert a.stuck[30:35].all() and not a.stuck[35]
    assert a.meter_mult[63] == pytest.approx(1 + 0.024 * 24 / 24)
    assert a.meter_mult[64] == 1.0
    assert a.f_evap_mult[75] == 0.97 and a.fan_power_mult[75] == 1.3
    assert a.label_fault[10:20].all() and a.label_fault[30:35].all() and a.label_fault[40:64].all()
    assert not a.label_fault[70:80].any()                     # normal event is not a fault
    assert set(a.label_type[70:80]) == {"fan_staging"}
    assert a.label_fault.sum() == 10 + 5 + 24


def test_invalid_events():
    with pytest.raises(ValueError):
        FaultEvent("x", "fire", 0, 1, 1.0)
    with pytest.raises(ValueError):
        FaultEvent("x", "leak", 5, 5, 1.0)


def test_schedule_reproducible_non_overlapping(cfg):
    sc = cfg["faults"]["evaluation_schedule"]
    s1 = generate_schedule(sc, 8784, rng_for(1, "s"))
    s2 = generate_schedule(sc, 8784, rng_for(1, "s"))
    s3 = generate_schedule(sc, 8784, rng_for(2, "s"))
    assert s1 == s2 and s1 != s3
    n_expected = sc["n_leak"] + sc["n_stuck_blowdown"] + sc["n_meter_drift"] + sc["n_fan_staging"]
    assert len(s1) == n_expected
    for e1, e2 in zip(s1, s1[1:]):
        assert e2.start_idx >= e1.end_idx + sc["min_gap_h"]
    t = pd.date_range("2024-01-01", periods=8784, freq="h")
    fr = events_frame(s1, t, "site", "mode")
    assert {"event_id", "fault_type", "start_time_utc", "end_time_utc", "severity", "severity_units", "is_fault"} <= set(fr.columns)
    assert fr.synthetic.all()
    assert (fr.end_time_utc > fr.start_time_utc).all()
