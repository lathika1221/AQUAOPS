"""Cross-phase acceptance guards (P3.5 integration scope).

These tests encode boundaries the project has committed to, so that a later change cannot
silently cross them:

* the P3.3 evaporative-fraction calibration stays a candidate that no P0/P1/P2 code loads;
* P3 reads the same pinned P0 configuration that produced the committed P0 results;
* no secret-bearing or state files are tracked (`.env`, Terraform state, tfvars, keys).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / "reports" / "p3" / "wct_psa_fevap_candidate_params.yaml"
P0_CONFIG_SHA256 = "cc632b3e2ef0d2c2c367e88de63b8b33cbebf365b4b4de5f8787114bfd10eb49"
# the only files allowed to mention the candidate file: its generator and its test
ALLOWED = {"scripts/calibrate_wct_psa_fevap.py", "tests/test_p3_wct_psa_fevap_calibration.py",
           "tests/test_project_boundaries.py"}


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return out.splitlines()


def test_candidate_is_not_adopted() -> None:
    y = yaml.safe_load(CANDIDATE.read_text())
    assert y["status"] == "candidate_not_adopted"
    assert y["p0_config_sha256"] == P0_CONFIG_SHA256
    p0 = yaml.safe_load((ROOT / "experiments" / "p0.yaml").read_text())["tower"]
    for k, v in y["p0_values"].items():
        assert p0[k] == v, f"p0.yaml tower.{k} differs from the P0 value the candidate was compared with"
    for k, v in y["overlay"].items():
        assert p0[k] != v, f"p0.yaml tower.{k} equals the candidate value: adoption needs an owner decision"


def test_no_runtime_code_loads_the_candidate() -> None:
    hits = []
    for rel in _tracked():
        if not rel.endswith((".py", ".yaml", ".yml", ".sql", ".tf", ".sh")) or rel in ALLOWED:
            continue
        if rel.startswith("reports/"):
            continue
        p = ROOT / rel
        if p.is_file() and "wct_psa_fevap_candidate" in p.read_text(errors="ignore"):
            hits.append(rel)
    assert hits == [], f"candidate parameters referenced from {hits}"


@pytest.mark.parametrize("suffix", [".env", ".tfstate", ".tfstate.backup", ".tfvars", ".pem", ".key"])
def test_no_secret_or_state_files_tracked(suffix: str) -> None:
    bad = [f for f in _tracked() if f.endswith(suffix) and not f.endswith(".example")]
    assert bad == [], f"tracked files that must stay local: {bad}"
