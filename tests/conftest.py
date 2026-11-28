from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from simulation.facility import Facility  # noqa: E402


@pytest.fixture(scope="session")
def cfg() -> dict:
    return yaml.safe_load((ROOT / "experiments" / "p0.yaml").read_text())


@pytest.fixture(scope="session")
def fac(cfg: dict) -> Facility:
    return Facility.from_cfg(cfg)
