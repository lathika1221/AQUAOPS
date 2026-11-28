import numpy as np
import pytest

from detection.detectors import PhysicsResidual, StaticThreshold, alarm_episodes, calibrate_threshold, persistent
from detection.features import rolling_mean
from evaluation.metrics import event_metrics, false_alarms_per_30d, minimum_detectable, point_metrics
from faults.events import FaultEvent


def test_persistence_and_episodes():
    x = np.array([0, 1, 1, 1, 0, 1, 1, 0, 1, 1, 1, 1], bool)
    p = persistent(x, 3)
    assert p.tolist() == [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 1]
    assert alarm_episodes(p) == 2


def test_rolling_mean():
    r = rolling_mean(np.arange(6.0), 3)
    assert np.isnan(r[:2]).all() and r[2:].tolist() == [1, 2, 3, 4]


def test_calibration_meets_budget():
    rng = np.random.default_rng(0)
    s = rolling_mean(rng.normal(size=24 * 365), 6)
    th = calibrate_threshold(s, 3, 1.0)
    rate = false_alarms_per_30d(persistent(np.nan_to_num(s, nan=-np.inf) > th, 3))
    assert rate <= 1.0 + 1e-9
    assert false_alarms_per_30d(persistent(np.nan_to_num(s, nan=-np.inf) > th * 0.8, 3)) > rate


def test_point_and_event_metrics():
    label = np.zeros(100, bool)
    label[20:40] = True
    alarm = np.zeros(100, bool)
    alarm[25:30] = True
    alarm[70:72] = True
    pm = point_metrics(alarm, label)
    assert (pm["tp"], pm["fp"], pm["fn"]) == (5, 2, 15)
    assert pm["precision"] == pytest.approx(5 / 7) and pm["recall"] == pytest.approx(0.25)
    ev = [FaultEvent("e", "leak", 20, 40, 100.0), FaultEvent("n", "fan_staging", 60, 75, 0.97, False)]
    rows, summ = event_metrics(alarm, ev, grace_h=5)
    assert rows.loc[0, "detected"] and rows.loc[0, "delay_h"] == 5
    assert not rows.loc[1, "detected"] and rows.loc[1, "alarm_during_event"]
    assert summ["false_alarm_episodes"] == 1


def test_minimum_detectable_interpolation():
    m = [0, 100, 200, 400, 800]
    p = [0.05, 0.1, 0.5, 0.85, 0.95]
    assert minimum_detectable(m, p, 0.9) == pytest.approx(600.0)
    assert np.isnan(minimum_detectable(m, [0, 0.1, 0.2, 0.3, 0.4], 0.9))
    assert minimum_detectable(m, [1, 0.95, 1, 1, 1], 0.9) == 100     # zero magnitude excluded


def test_physics_detector_finds_injected_offset():
    rng = np.random.default_rng(3)
    n = 24 * 120
    e = 13000 + 2000 * np.sin(np.arange(n) * 2 * np.pi / 24)
    def feats(leak):
        rw = 0.03 * e + rng.normal(0, 200, n) + leak
        return {"r_water_kg_h": rw, "e_hat_kg_h": e, "r_valve_kg_h": rng.normal(0, 30, n), "r_cond": rng.normal(0, 0.01, n),
                "m_net_kg_h": e + rw}
    det = PhysicsResidual(window=12).fit(feats(0.0))
    det.calibrate(feats(0.0), 1.0)
    leak = np.zeros(n)
    leak[2000:2100] = 600.0
    al = det.alarms(feats(leak))
    assert al[2000:2130].any()
    assert det.coef[1] == pytest.approx(0.03, abs=0.005)    # learned evaporation-model bias
    st = StaticThreshold().fit(feats(0.0))
    st.calibrate(feats(0.0), 1.0)
    assert np.isfinite(st.threshold)


def test_wilson_and_mdl_analysis():
    from evaluation.metrics import mdl_analysis, wilson_interval

    lo, hi = wilson_interval(np.array([0, 20, 40]), np.array([40, 40, 40]))
    assert lo[0] == 0 and hi[2] == 1 and lo[1] < 0.5 < hi[1]
    assert lo[2] == pytest.approx(0.9124, abs=1e-3)           # 40/40 -> Wilson lower bound ~0.912
    m = [0, 100, 200, 400, 800, 1600]
    n = [200] * 6
    # non-monotone curve: dips below target after first crossing
    k = [10, 40, 186, 176, 200, 200]
    r = mdl_analysis(m, k, n, 0.9)
    assert r["n_monotonicity_violations"] == 1
    assert 100 < r["mdl_point"] <= 400                         # isotonic fit pools the dip (0.93, 0.88 -> 0.905)
    assert r["mdl_conservative"] == 800 and r["status"] == "established"
    weak = mdl_analysis(m, [0, 1, 2, 3, 4, 37], [40] * 6, 0.9)
    assert weak["status"] == "unstable" and np.isnan(weak["mdl_conservative"])
    none = mdl_analysis(m, [0, 1, 2, 3, 4, 5], [40] * 6, 0.9)
    assert none["status"] == "not_reached"
