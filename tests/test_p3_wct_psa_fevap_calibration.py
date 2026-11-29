"""P3.3 offline tests: calibration of the P0 f_evap level and slope on the PSA dataset."""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from external import wct_psa as w
from external import wct_psa_benchmark as bm
from external import wct_psa_fevap_calibration as cal
from p3_repro import assert_same_report

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "external" / "wct_psa"
CONFIG = ROOT / "experiments" / "p0.yaml"
REPORTS = ROOT / "reports" / "p3"
OUTPUTS = ["wct_psa_fevap_calibration.md", "wct_psa_fevap_calibration_summary.json",
           "wct_psa_fevap_calibration_metrics.csv", "wct_psa_fevap_calibration_predictions.csv",
           "wct_psa_fevap_calibration_bootstrap.csv", "wct_psa_fevap_candidate_params.yaml"]
BOOTSTRAP_CSV = "wct_psa_fevap_calibration_bootstrap.csv"
SUMMARY_JSON = "wct_psa_fevap_calibration_summary.json"

_spec = importlib.util.spec_from_file_location("calibrate_wct_psa_fevap", ROOT / "scripts" / "calibrate_wct_psa_fevap.py")
cal_script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal_script)  # type: ignore[union-attr]


@pytest.fixture(scope="module")
def p0() -> bm.P0Snapshot:
    return bm.load_p0(CONFIG)


def _frame(tamb, q_kw, t_mean, p0):
    from physics.properties import latent_heat_vaporization_kj_kg
    return pd.DataFrame({"q_water_kw": q_kw, "t_water_mean_c": t_mean,
                         "h_fg_kj_kg": latent_heat_vaporization_kj_kg(np.asarray(t_mean), clip=p0.tower.latent_heat_clip_kj_kg)})


def _synthetic(p0, theta, n=60, seed=0, **ov):
    rng = np.random.default_rng(seed)
    tamb = rng.uniform(8, 40, n)
    b = _frame(tamb, rng.uniform(50, 200, n), rng.uniform(30, 40, n), p0)
    return tamb, b, cal.predict_e(np.array(theta), tamb, b, p0, **ov)


# ---------------------------------------------------------------- model and fit mechanics
def test_with_f_evap_changes_only_two_fields(p0):
    q = cal.with_f_evap(p0, 0.9, 0.01)
    a, b = dataclasses.asdict(p0.tower), dataclasses.asdict(q.tower)
    assert {k for k in a if a[k] != b[k]} == {"f_evap_ref", "f_evap_slope_per_c"}
    assert q.chiller == p0.chiller and q.config_sha256 == p0.config_sha256
    assert p0.tower.f_evap_ref == 0.80 and p0.tower.f_evap_slope_per_c == 0.006    # P0 snapshot untouched


def test_predict_matches_benchmark_code_path(p0, tmp_path):
    from test_p3_wct_psa import _fixture_archive
    arc = w.load_archive(_fixture_archive(tmp_path))
    obs = w.observations(arc)
    c = bm.build_cohort(obs, w.flag_records(obs, w.derived(obs), arc.attrs), arc.attrs)
    b = bm.benchmark_evaporation(c, cal.with_f_evap(p0, 0.91, 0.009))
    got = cal.predict_e(np.array([0.91, 0.009]), c.Tamb.to_numpy(float), b, p0)
    np.testing.assert_allclose(got, b.e_pred_kg_h.to_numpy(), rtol=1e-12)


@pytest.mark.parametrize("theta", [(0.88, 0.010), (0.70, 0.002), (0.93, 0.015)])
def test_fit_recovers_known_parameters(p0, theta):
    tamb, b, e = _synthetic(p0, theta)
    r = cal.fit(tamb, b, e, p0)
    assert r.theta == pytest.approx(theta, abs=1e-6) and r.loss == pytest.approx(0.0, abs=1e-8)


def test_fit_respects_bounds_and_reports_them(p0):
    tamb, b, e = _synthetic(p0, (0.80, 0.006))
    r = cal.fit(tamb, b, e * 3.0, p0)            # far above anything f <= 0.95 can produce
    assert r.theta[0] == pytest.approx(cal.BOUNDS["f_evap_ref"][1]) and r.bound_active["f_evap_ref"]


def test_level_only_keeps_slope(p0):
    tamb, b, e = _synthetic(p0, (0.85, 0.006))
    r = cal.fit(tamb, b, e, p0, fixed_slope=0.006)
    assert r.theta == pytest.approx((0.85, 0.006), abs=1e-6)


def _bootstrap_fixture(p0, theta=(0.91, 0.009), n_fit=40, n_hold=12, seed=7):
    """Controlled cohort: noisy evaporation from known parameters, some rows above the clip."""
    rng = np.random.default_rng(seed)
    n = n_fit + n_hold
    tamb = rng.uniform(10, 38, n)
    b = _frame(tamb, rng.uniform(60, 200, n), rng.uniform(30, 40, n), p0)
    b["e_meas_kg_h"] = cal.predict_e(np.array(theta), tamb, b, p0) + rng.normal(0, 3.0, n)
    fit_rows = np.arange(n) < n_fit
    c = pd.DataFrame({"Tamb": tamb, "in_exp2_dev": fit_rows, "rated_flow": True, "in_exp3_holdout": ~fit_rows})
    return c, b


def test_bootstrap_same_seed_is_bit_identical_in_one_run(p0):
    c, b = _bootstrap_fixture(p0)
    point = cal.fit_from_cohort(c, b, p0)
    a1 = cal.bootstrap(c, b, p0, point, n=60, seed=cal.BOOTSTRAP_SEED)
    a2 = cal.bootstrap(c, b, p0, point, n=60, seed=cal.BOOTSTRAP_SEED)
    pd.testing.assert_frame_equal(a1, a2, check_exact=True)
    assert a1["draw"].tolist() == list(range(60)) and np.isfinite(a1.to_numpy(float)).all()
    other = cal.bootstrap(c, b, p0, point, n=60, seed=cal.BOOTSTRAP_SEED + 1)
    assert not other[list(cal.PARAMS)].equals(a1[list(cal.PARAMS)])      # the seed drives the resampling
    assert np.median(a1.f_evap_ref) == pytest.approx(0.91, abs=0.01)     # draws centre on the true level


def test_paired_bootstrap_identical_models_is_zero():
    e = np.linspace(100, 200, 17)
    r = cal.holdout_paired_bootstrap(e, e + 5, e + 5, n=50)
    assert r["mae"]["ci95"] == [0.0, 0.0] and r["mae"]["share_draws_improved"] == 0.0


# ---------------------------------------------------------------- real dataset (committed, offline)
real = pytest.mark.skipif(not (RAW / "manifest.json").exists(), reason="PSA dataset not fetched")


@pytest.fixture(scope="module")
def real_frames(p0):
    sys.path.insert(0, str(ROOT / "scripts"))
    from audit_wct_psa import DATASET_DIR
    arc = w.load_archive(RAW / "original" / DATASET_DIR / "data")
    obs = w.observations(arc)
    c = bm.build_cohort(obs, w.flag_records(obs, w.derived(obs), arc.attrs), arc.attrs)
    return c, bm.benchmark_evaporation(c, p0)


@real
def test_fit_set_is_exp2_rated_only(real_frames):
    c, _ = real_frames
    m = cal.fit_mask(c)
    assert m.sum() == 92
    assert set(c.loc[m, "campaign"]) == {"Exp2"} and c.loc[m, "rated_flow"].all()
    assert not c.loc[m, "is_duplicate_copy"].any() and not c.loc[m, "in_exp3_holdout"].any()


@real
def test_holdout_and_non_fit_rows_cannot_move_the_fit(real_frames, p0):
    c, b = real_frames
    ref = cal.fit_from_cohort(c, b, p0).theta
    b2 = b.copy()
    other = ~cal.fit_mask(c)
    b2.loc[other, "e_meas_kg_h"] = np.random.default_rng(1).uniform(0, 1000, other.sum())
    b2.loc[other, "q_water_kw"] *= 3.0
    assert cal.fit_from_cohort(c, b2, p0).theta == ref


@real
def test_fit_is_global_minimum_on_grid(real_frames, p0):
    c, b = real_frames
    r = cal.fit_from_cohort(c, b, p0)
    m = cal.fit_mask(c)
    t, bf = c.loc[m, "Tamb"].to_numpy(float), b.loc[m].reset_index(drop=True)
    e = bf.e_meas_kg_h.to_numpy()
    (lo0, hi0), (lo1, hi1) = cal.BOUNDS["f_evap_ref"], cal.BOUNDS["f_evap_slope_per_c"]
    grid = min(float(((cal.predict_e(np.array([a, s]), t, bf, p0) - e) ** 2).sum())
               for a in np.linspace(lo0, hi0, 81) for s in np.linspace(lo1, hi1, 81))
    assert r.loss <= grid + 1e-9


@real
def test_baseline_reproduces_p32(real_frames):
    s = json.loads((REPORTS / "wct_psa_fevap_calibration_summary.json").read_text())
    p32 = json.loads((REPORTS / "wct_psa_benchmark_summary.json").read_text())["headline"]
    pairs = {"exp2_fit": "rated_flow/exp2_dev", "exp2_dev_all": "full/exp2_dev",
             "exp3_holdout": "full/exp3_holdout", "exp3_holdout_rated": "rated_flow/exp3_holdout"}
    for mine, theirs in pairs.items():
        for qty in ("evaporation", "f_evap"):
            a, b = s["headline"][f"p0_baseline/{mine}/{qty}"], p32[f"{theirs}/{qty}"]
            assert a["n"] == b["n"]
            for k in ("bias", "mae", "rmse"):
                assert a[k] == pytest.approx(b[k], abs=1e-5)


@real
def test_candidate_file_is_labelled_and_consistent():
    y = yaml.safe_load((REPORTS / "wct_psa_fevap_candidate_params.yaml").read_text())
    s = json.loads((REPORTS / "wct_psa_fevap_calibration_summary.json").read_text())
    assert y["status"] == "candidate_not_adopted" and y["synthetic"] is False
    assert set(y["overlay"]) == set(cal.PARAMS)
    assert set(y["overlay"]) <= {f.name for f in dataclasses.fields(bm.TowerParams)}
    for k in cal.PARAMS:
        assert y["overlay"][k] == pytest.approx(s["fit"]["point"][k], abs=1e-4)
        lo, hi = y["bootstrap_ci95"][k]
        assert lo <= y["overlay"][k] <= hi
    assert y["p0_config_sha256"] == bm.P0_CONFIG_SHA256


@real
def test_outputs_reproducible_and_p0_config_untouched(tmp_path):
    before = hashlib.sha256(CONFIG.read_bytes()).hexdigest()
    cal_script.run(RAW, tmp_path, CONFIG)
    assert hashlib.sha256(CONFIG.read_bytes()).hexdigest() == before == bm.P0_CONFIG_SHA256
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(OUTPUTS)
    for n in OUTPUTS:
        if n == BOOTSTRAP_CSV:
            continue    # raw refits: not compared row by row across machines, checked below instead
        assert_same_report(tmp_path / n, REPORTS / n)   # numbers: at most one unit in the last written digit
    _check_bootstrap_draws(tmp_path / BOOTSTRAP_CSV, tmp_path / SUMMARY_JSON, REPORTS / BOOTSTRAP_CSV)


# Reproducibility contract for the raw bootstrap draws (wct_psa_fevap_calibration_bootstrap.csv).
#
# Each draw refits the two parameters on a resampled fit set. In some draws the least-squares
# minimum lies on the kink where one fit row reaches P0's upper clip f_evap_max = 0.95. The loss is
# not differentiable there, and scipy's "trf" solver stops at its evaluation limit (status 0, nfev
# 200) without meeting its tolerances: 171 of 2000 draws have at least one such start, and in 7
# draws all three starts end this way. Observed: the bootstrap indices are identical, repeated runs
# on one machine are bit-identical, and the same commit with the same pinned library versions gave
# different stopping values on two GitHub runners (PR #8 head passed; on its merge commit draws 117
# and 1224 moved by about 3e-6 in f_evap_ref). A plausible explanation, not isolated: OpenBLAS is
# built with DYNAMIC_ARCH and picks kernels per CPU, and an unconverged run's stopping point is
# sensitive to such rounding. The runner CPUs were not captured.
#
# The raw draws are therefore not compared with another machine's committed draws. Instead the
# test checks what must hold on every machine: the schema, the draw count and indexes, finite
# values inside the fit bounds, and that the summary statistics written to the summary JSON are
# exactly what the generated draws give. The summary JSON itself (bootstrap intervals, medians,
# standard deviations), the markdown report and the candidate YAML stay under the strict
# cross-machine comparison above, so a change of reported precision in any bootstrap result
# still fails. Same-seed repeatability on one machine is tested with a fixture below.
#
# Tolerances below come from rounding only: the CSV and the JSON both round to 6 decimals, so a
# statistic recomputed from the CSV can differ from the JSON value by at most 5e-7 + 5e-7.
_ROUND_TOL = 1e-6 + 1e-12
# The parameter correlation is not a linear statistic, so the rounding bound above does not carry
# over. Measured on the committed outputs: |r(CSV) - r(JSON)| = 4.8e-6. Treating the 6-decimal
# rounding of the 2 x 2000 written parameters as independent uniform errors of +-5e-7, the
# first-order spread of r is sd 7.7e-6, and 2000 Monte Carlo re-roundings of the committed draws
# give |dr| median 5.2e-6, 99th percentile 1.9e-5, maximum 2.5e-5. A 1e-5 bound would therefore
# fail on roughly one machine in five from rounding alone, so it is not used. 3e-5 lies above
# every Monte Carlo case plus the 5e-7 JSON rounding, and is still 3x tighter than before (1e-4).
# A real change in the draws or the JSON value larger than that fails.
_CORR_TOL = 3e-5


def _check_bootstrap_draws(csv_path: Path, summary_path: Path, committed_csv: Path) -> None:
    head = csv_path.read_text(encoding="utf-8").splitlines()[0]
    assert head == committed_csv.read_text(encoding="utf-8").splitlines()[0]
    bs = pd.read_csv(csv_path)
    assert list(bs.columns) == ["draw", *cal.PARAMS, "exp3_bias_kg_h", "exp3_mae_kg_h", "exp3_rmse_kg_h"]
    assert len(bs) == cal.BOOTSTRAP_N and bs["draw"].tolist() == list(range(cal.BOOTSTRAP_N))
    assert np.isfinite(bs.drop(columns="draw").to_numpy(float)).all()
    for k in cal.PARAMS:
        lo, hi = cal.BOUNDS[k]
        assert bs[k].between(lo, hi).all(), k
    assert (bs["exp3_mae_kg_h"] >= 0).all() and (bs["exp3_rmse_kg_h"] >= bs["exp3_mae_kg_h"] - _ROUND_TOL).all()

    s = json.loads(summary_path.read_text())
    assert s["bootstrap_n"] == cal.BOOTSTRAP_N and s["bootstrap_seed"] == cal.BOOTSTRAP_SEED
    js = s["fit"]["bootstrap"]
    for col in ("f_evap_ref", "f_evap_slope_per_c", "exp3_bias_kg_h", "exp3_mae_kg_h", "exp3_rmse_kg_h"):
        v = bs[col].to_numpy(float)
        assert js[col]["ci95"] == pytest.approx([np.percentile(v, cal.CI[0]), np.percentile(v, cal.CI[1])],
                                                abs=_ROUND_TOL), col
        assert js[col]["median"] == pytest.approx(np.median(v), abs=_ROUND_TOL), col
        assert js[col]["sd"] == pytest.approx(v.std(ddof=1), abs=_ROUND_TOL), col
    r = np.corrcoef(bs.f_evap_ref, bs.f_evap_slope_per_c)[0, 1]
    assert js["param_correlation"] == pytest.approx(r, abs=_CORR_TOL)
    p0 = bm.load_p0(CONFIG).tower
    assert js["share_slope_above_p0"] == (bs.f_evap_slope_per_c > p0.f_evap_slope_per_c).mean()
    assert js["share_ref_above_p0"] == (bs.f_evap_ref > p0.f_evap_ref).mean()
    # Same definition as scripts/calibrate_wct_psa_fevap.py (share_bound_hit).
    (r_lo, r_hi), (s_lo, s_hi) = cal.BOUNDS["f_evap_ref"], cal.BOUNDS["f_evap_slope_per_c"]
    hit = ((bs.f_evap_ref <= r_lo + 1e-6) | (bs.f_evap_ref >= r_hi - 1e-6)
           | (bs.f_evap_slope_per_c <= s_lo + 1e-6) | (bs.f_evap_slope_per_c >= s_hi - 1e-6))
    assert js["share_bound_hit"] == pytest.approx(float(hit.mean()), abs=_ROUND_TOL)


def test_bootstrap_draw_checks_accept_committed_and_reject_tampering(tmp_path):
    csv, js = REPORTS / BOOTSTRAP_CSV, REPORTS / SUMMARY_JSON
    _check_bootstrap_draws(csv, js, csv)                                   # committed outputs are consistent
    bs = pd.read_csv(csv)
    bad = tmp_path / BOOTSTRAP_CSV
    bs.iloc[:-1].to_csv(bad, index=False, float_format="%.6f")             # a draw missing
    with pytest.raises(AssertionError):
        _check_bootstrap_draws(bad, js, csv)
    shifted = bs.copy()
    shifted["f_evap_ref"] += 0.001                                          # all draws moved: JSON no longer matches
    shifted.to_csv(bad, index=False, float_format="%.6f")
    with pytest.raises(AssertionError):
        _check_bootstrap_draws(bad, js, csv)
    out = bs.copy()
    out.loc[5, "f_evap_slope_per_c"] = 0.05                                 # outside the fit bounds
    out.to_csv(bad, index=False, float_format="%.6f")
    with pytest.raises(AssertionError):
        _check_bootstrap_draws(bad, js, csv)


@pytest.mark.parametrize("key, value", [
    ("share_bound_hit", 0.0005),                       # one draw in 2000 wrongly reported at a bound
    ("param_correlation", None),                       # correlation moved by 1e-4 (filled in below)
    ("param_correlation_down", None),                  # and by -1e-4
])
def test_bootstrap_summary_tampering_is_rejected(tmp_path, key, value):
    csv, js_path = REPORTS / BOOTSTRAP_CSV, REPORTS / SUMMARY_JSON
    s = json.loads(js_path.read_text())
    b = s["fit"]["bootstrap"]
    if key == "share_bound_hit":
        b[key] = value
    else:
        b["param_correlation"] = round(b["param_correlation"] + (1e-4 if key == "param_correlation" else -1e-4), 6)
    bad = tmp_path / SUMMARY_JSON
    bad.write_text(json.dumps(s))
    with pytest.raises(AssertionError):
        _check_bootstrap_draws(csv, bad, csv)
