"""End-to-end run on the analytic TEST FIXTURE (not weather data) + reproducibility."""
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from evaluation.pipeline import build_realisation, run
from fixtures import small_config
from simulation.facility import Facility
from weather.openmeteo import load_site_weather


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("p0")
    return small_config(tmp)


def test_realisation_is_seed_deterministic(small):
    _, cfg = small
    fac = Facility.from_cfg(cfg)
    w, _ = load_site_weather(Path(cfg["weather"]["cache_dir"]), "testsite", cfg["weather"]["start_date"], cfg["weather"]["end_date"], cfg["weather"]["model"])
    a = build_realisation(cfg, fac, "testsite", w, "chiller_tower", "typical", 0)
    b = build_realisation(cfg, fac, "testsite", w, "chiller_tower", "typical", 0)
    c = build_realisation(cfg, fac, "testsite", w, "chiller_tower", "typical", 1)
    np.testing.assert_array_equal(a.meas["m_makeup_kg_h"], b.meas["m_makeup_kg_h"])
    assert not np.array_equal(a.meas["m_makeup_kg_h"], c.meas["m_makeup_kg_h"])
    assert a.truth_df["synthetic"].all()


def test_full_pipeline_runs_and_is_reproducible(small, tmp_path):
    p, cfg = small
    run(p)
    rep = Path(cfg["output"]["reports_dir"])
    files = ["minimum_detectable_leak.csv", "detection_by_fault.csv", "forecast_performance.csv", "climate_comparison.csv"]
    first = {f: _digest(rep / f) for f in files}
    for f in ("RESULTS.md", "figures/water_balance_residual_testsite.png", "figures/detection_probability_vs_leak.png",
              "figures/sensitivity_mdl_by_scenario.png", "run_metadata.json"):
        assert (rep / f).exists(), f
    proc = Path(cfg["output"]["processed_dir"])
    clean = pd.read_csv(proc / "clean_testsite_chiller_tower.csv.gz")
    ev = pd.read_csv(proc / "eval_testsite_chiller_tower.csv.gz")
    assert clean.synthetic.all() and ev.synthetic.all()
    assert not clean.label_fault.any() and ev.label_fault.any()
    for col in ("makeup_kg_h", "blowdown_kg_h", "evap_kg_h", "drift_kg_h", "leak_kg_h", "m_makeup_kg_h"):
        assert (clean[col] >= 0).all() and (ev[col] >= 0).all()
    run(p)
    assert {f: _digest(rep / f) for f in files} == first
