"""P3.2 offline tests: benchmark of unchanged P0 tower physics on the PSA dataset."""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from external import wct_psa as w
from external import wct_psa_benchmark as bm
from p3_repro import assert_same_report
from test_p3_wct_psa import ROW_A, ROW_B, ROW_C, _fixture_archive

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "external" / "wct_psa"
CONFIG = ROOT / "experiments" / "p0.yaml"

_spec = importlib.util.spec_from_file_location("benchmark_wct_psa", ROOT / "scripts" / "benchmark_wct_psa.py")
bench_script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench_script)  # type: ignore[union-attr]


@pytest.fixture(scope="module")
def p0() -> bm.P0Snapshot:
    return bm.load_p0(CONFIG)


def _cohort(tmp_path, **kw):
    arc = w.load_archive(_fixture_archive(tmp_path, **kw))
    obs = w.observations(arc)
    flags = w.flag_records(obs, w.derived(obs), arc.attrs)
    return obs, bm.build_cohort(obs, flags, arc.attrs)


def _stull(t, rh):  # independent copy of Stull (2011) for hand checks
    return (t * np.arctan(0.151977 * np.sqrt(rh + 8.313659)) + np.arctan(t + rh) - np.arctan(rh - 1.676331)
            + 0.00391838 * rh**1.5 * np.arctan(0.023101 * rh) - 4.686035)


# ---------------------------------------------------------------- pinned P0 parameters
def test_p0_snapshot_is_pinned_and_unchanged(p0):
    assert p0.config_sha256 == bm.P0_CONFIG_SHA256
    t = p0.table()
    assert t["chiller.tower_approach_c"] == 4.0 and t["chiller.min_condenser_water_c"] == 18.0
    assert t["tower.range_c"] == 5.5 and t["tower.cp_water_kj_kgk"] == 4.186
    assert t["tower.f_evap_ref"] == 0.80 and t["tower.f_evap_slope_per_c"] == 0.006
    assert t["tower.latent_heat_clip_kj_kg"] == [2380.0, 2460.0]


def test_changed_config_is_refused(tmp_path):
    cfg = tmp_path / "p0.yaml"
    cfg.write_text(CONFIG.read_text().replace("tower_approach_c: 4.0", "tower_approach_c: 9.0", 1))
    with pytest.raises(ValueError, match="P0 config changed"):
        bm.load_p0(cfg)


# ---------------------------------------------------------------- equations vs hand calculation
def test_temperature_predictions_match_hand_calculation(tmp_path, p0):
    _, c = _cohort(tmp_path)
    a = bm.benchmark_temperature(c, p0).set_index("complete_row")
    for _, r in c.iterrows():
        twb = _stull(float(r.Tamb), float(r.HR))
        tout = max(twb + 4.0, 18.0)
        got = a.loc[r.complete_row]
        assert got.t_wb_c == pytest.approx(twb, abs=1e-9)
        assert got.tout_pred_c == pytest.approx(tout, abs=1e-9)
        assert got.tin_pred_c == pytest.approx(tout + 5.5, abs=1e-9)
        assert got.floor_active == (twb + 4.0 < 18.0)
        assert got.tin_err_k == pytest.approx(got.tout_err_k + got.range_err_k, abs=1e-9)


def test_floor_is_applied(tmp_path, p0):
    cold = dict(ROW_B, Tamb=8.0, HR=50.0)
    _, c = _cohort(tmp_path, exp1=[cold], exp2=[cold], exp3=[ROW_A])
    a = bm.benchmark_temperature(c, p0)
    assert bool(a.loc[0, "floor_active"]) and a.loc[0, "tout_pred_c"] == 18.0


def test_evaporation_matches_hand_calculation(tmp_path, p0):
    _, c = _cohort(tmp_path)
    b = bm.benchmark_evaporation(c, p0)
    r = c[c.campaign == "Exp3"].iloc[0]                      # ROW_A: Tin 40, Tout 32, q 15, Tamb 25
    got = b[b.complete_row == r.complete_row].iloc[0]
    rho = 1000.0 * (1.0 - (40.0 + 288.9414) / (508929.2 * (40.0 + 68.12963)) * (40.0 - 3.9863) ** 2)
    q_kw = 15.0 * rho * 4.186 * 8.0 / 3600.0
    tk = 36.0 + 273.15
    hfg = min(max(1.91846e6 * (tk / (tk - 33.91)) ** 2 / 1000.0, 2380.0), 2460.0)
    f = 0.80 + 0.006 * (25.0 - 25.0)
    e_pred = f * q_kw * 3600.0 / hfg
    e_meas = 180.0 * bm.makeup_kg_per_l()
    assert got.q_water_kw == pytest.approx(q_kw, rel=1e-12)
    assert got.h_fg_kj_kg == pytest.approx(hfg, rel=1e-12)
    assert got.f_evap_p0 == pytest.approx(f)
    assert got.e_pred_kg_h == pytest.approx(e_pred, rel=1e-12)
    assert got.e_meas_kg_h == pytest.approx(e_meas, rel=1e-12)
    assert got.f_evap_implied == pytest.approx(e_meas * hfg / (q_kw * 3600.0), rel=1e-12)
    assert 0.9970 < bm.makeup_kg_per_l() < 0.9972


# ---------------------------------------------------------------- no calibration
def test_predictions_do_not_depend_on_targets(tmp_path, p0):
    _, c = _cohort(tmp_path)
    a0, b0 = bm.benchmark_temperature(c, p0), bm.benchmark_evaporation(c, p0)
    c2 = c.copy()
    c2["Tin"] = c2["Tin"] + np.float32(3.0)
    c2["Tout"] = c2["Tout"] - np.float32(2.0)
    np.testing.assert_array_equal(bm.benchmark_temperature(c2, p0)["tout_pred_c"], a0["tout_pred_c"])
    c3 = c.copy()
    c3["q_w_lost"] = c3["q_w_lost"] * np.float32(5.0)
    np.testing.assert_array_equal(bm.benchmark_evaporation(c3, p0)["e_pred_kg_h"], b0["e_pred_kg_h"])
    np.testing.assert_array_equal(bm.benchmark_evaporation(c3, p0)["f_evap_p0"], b0["f_evap_p0"])


def test_benchmark_leaves_parameters_and_config_untouched(tmp_path, p0):
    before_cfg = CONFIG.read_bytes()
    before = p0.table()
    _, c = _cohort(tmp_path)
    a, b = bm.benchmark_temperature(c, p0), bm.benchmark_evaporation(c, p0)
    bm.uncertainty(c, a, b, p0)
    assert p0.table() == before and CONFIG.read_bytes() == before_cfg


# ---------------------------------------------------------------- cohort and duplicates
def test_duplicate_kept_in_exp3_and_excluded_from_exp2_dev(tmp_path):
    obs, c = _cohort(tmp_path, exp1=[ROW_B], exp2=[ROW_C, ROW_A], exp3=[ROW_A, ROW_B])
    assert (c.campaign == "Exp1").sum() == 0 and len(c) == 4
    dup = c[c.is_duplicate_copy]
    assert dup[["campaign", "campaign_row"]].values.tolist() == [["Exp2", 1]]
    assert c.in_combined_distinct.sum() == 3 and c.in_exp2_dev.sum() == 1 and c.in_exp3_holdout.sum() == 2
    assert (c.in_exp2_dev.sum() + c.in_exp3_holdout.sum()) == c.in_combined_distinct.sum()
    g = c[c.dup_group == dup.dup_group.iloc[0]]
    assert set(g.campaign) == {"Exp2", "Exp3"}                # provenance of both copies kept


def test_duplicate_choice_is_order_independent(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, c1 = _cohort(tmp_path / "a", exp1=[ROW_B], exp2=[ROW_A, ROW_C], exp3=[ROW_B, ROW_A])
    _, c2 = _cohort(tmp_path / "b", exp1=[ROW_B], exp2=[ROW_C, ROW_A], exp3=[ROW_A, ROW_B])
    for c in (c1, c2):
        is_a = (c["Tin"] == np.float32(ROW_A["Tin"])) & (c["q"] == np.float32(ROW_A["q"]))
        assert c.loc[is_a & c.in_combined_distinct, "campaign"].tolist() == ["Exp3"]
        assert c.loc[is_a & c.is_duplicate_copy, "campaign"].tolist() == ["Exp2"]


def test_views_select_expected_rows(tmp_path):
    _, c = _cohort(tmp_path, exp1=[ROW_B], exp2=[ROW_C, ROW_B], exp3=[ROW_A])
    full = bm.view_mask(c, "full", "combined_distinct")
    rated = bm.view_mask(c, "rated_flow", "combined_distinct")
    noflag = bm.view_mask(c, "excl_p31_flags", "combined_distinct")
    q = c["q"].to_numpy()
    assert full.sum() == 3
    assert (rated == (full & (q >= 9.8) & (q <= 25.0))).all() and rated.sum() == 2   # ROW_C has q = 8
    assert noflag.sum() == 2 and not noflag[(c.campaign == "Exp2") & (c.campaign_row == 0)].any()
    with pytest.raises(KeyError):
        bm.view_mask(c, "nonsense", "combined_distinct")


def test_original_values_unchanged(tmp_path, p0):
    obs, c = _cohort(tmp_path)
    before = c[list(w.FIELDS)].copy()
    a, b = bm.benchmark_temperature(c, p0), bm.benchmark_evaporation(c, p0)
    j = bm.joined(c, a, b, p0)
    bm.metrics_table(j)
    bm.uncertainty(c, a, b, p0)
    pd.testing.assert_frame_equal(c[list(w.FIELDS)], before)
    assert all(c[f].dtype == np.float32 for f in w.FIELDS)
    src = obs.set_index("complete_row").loc[c.complete_row, list(w.FIELDS)].reset_index(drop=True)
    pd.testing.assert_frame_equal(before.reset_index(drop=True), src)


# ---------------------------------------------------------------- metrics
def test_error_metrics_hand_values():
    r = bm.error_metrics([2.0, 4.0, 6.0, 9.0], [1.0, 5.0, 6.0, 5.0])   # errors 1, -1, 0, 4
    assert r["n"] == 4 and r["n_invalid"] == 0
    assert r["bias"] == pytest.approx(1.0) and r["mae"] == pytest.approx(1.5)
    assert r["rmse"] == pytest.approx(np.sqrt(18 / 4)) and r["wape"] == pytest.approx(6 / 17)
    assert r["median_ae"] == pytest.approx(1.0)
    assert r["p90_ae"] == pytest.approx(np.quantile([1, 1, 0, 4], 0.9))
    assert r["p95_ae"] == pytest.approx(np.quantile([1, 1, 0, 4], 0.95))


def test_error_metrics_edge_cases():
    e = bm.error_metrics([], [])
    assert e["n"] == 0 and all(e[k] is None for k in bm.METRIC_KEYS[2:])
    r = bm.error_metrics([1.0, np.nan, 3.0], [1.0, 2.0, np.inf])
    assert r["n"] == 1 and r["n_invalid"] == 2 and r["mae"] == 0.0
    assert bm.error_metrics([1.0, 2.0], [0.0, 0.0])["wape"] is None
    with pytest.raises(ValueError):
        bm.error_metrics([1.0], [1.0, 2.0])


def test_uncertainty_not_invented_outside_rated_flow(tmp_path, p0):
    _, c = _cohort(tmp_path)
    a, b = bm.benchmark_temperature(c, p0), bm.benchmark_evaporation(c, p0)
    u = bm.uncertainty(c, a, b, p0)
    low = (c["q"] < 9.8).to_numpy()
    assert low.any() and u.loc[low, "u_q_water_kw"].isna().all()
    assert u.loc[low, "e_within_k2__metadata"].isna().all()
    assert u.loc[~low, "u_q_water_kw"].notna().all()
    r = c[c.campaign == "Exp3"].index[0]                       # Tin 40, Tout 32 -> 0.23 K, 0.19 K
    assert u.loc[r, "u_tin_k"] == pytest.approx(0.23) and u.loc[r, "u_tout_k"] == pytest.approx(0.19)


# ---------------------------------------------------------------- real dataset (committed, offline)
real = pytest.mark.skipif(not (RAW / "manifest.json").exists(), reason="PSA dataset not fetched")


@real
def test_real_cohort_reconciles(tmp_path):
    s = json.loads((ROOT / "reports" / "p3" / "wct_psa_benchmark_summary.json").read_text())
    co = s["cohort"]
    assert (co["rows_exp2"], co["rows_exp3"], co["rows_total"]) == (115, 17, 132)
    assert (co["combined_distinct"], co["exp2_dev"], co["exp3_holdout"]) == (131, 114, 17)
    assert co["duplicates"] == [{"excluded": {"complete_row": 146, "campaign": "Exp2", "campaign_row": 113},
                                 "kept": {"complete_row": 164, "campaign": "Exp3", "campaign_row": 16}}]
    assert co["rated_flow_retained"] + co["rated_flow_excluded"] == 131
    assert s["p0_config_sha256"] == bm.P0_CONFIG_SHA256


@real
def test_benchmark_outputs_are_reproducible(tmp_path):
    bench_script.run(RAW, tmp_path, CONFIG)
    committed = ROOT / "reports" / "p3"
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(["wct_psa_benchmark.md", "wct_psa_benchmark_summary.json",
                            "wct_psa_benchmark_observations.csv", "wct_psa_benchmark_metrics.csv",
                            "wct_psa_benchmark_uncertainty.csv"])
    for n in names:
        assert_same_report(tmp_path / n, committed / n)   # numbers: at most one unit in the last written digit


@real
def test_benchmark_refuses_tampered_raw_file(tmp_path):
    raw = tmp_path / "raw"
    shutil.copytree(RAW, raw, ignore=shutil.ignore_patterns("archive", "media"))
    nc = raw / "original" / "wct_pilot_plant_dataset" / "data" / "Exp2.nc"
    data = bytearray(nc.read_bytes())
    data[-1] ^= 0xFF
    nc.write_bytes(bytes(data))
    with pytest.raises(SystemExit, match="SHA-256"):
        bench_script.run(raw, tmp_path / "out", CONFIG)
