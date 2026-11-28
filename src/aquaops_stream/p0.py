"""The single interface between P1 and the P0 research engine.

P1 never re-implements P0 physics, simulation, weather or detection. It imports
them from here so that the coupling is explicit and easy to audit.
"""
from __future__ import annotations

import hashlib
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from detection.detectors import PhysicsResidual, onsets, persistent  # noqa: F401  (re-exported)
from detection.features import nominal_water_model, residual_features, rolling_mean, rolling_median  # noqa: F401
from evaluation import metrics as p0_metrics  # noqa: F401
from evaluation.pipeline import build_realisation, split_indices  # noqa: F401
from faults.events import FaultEvent, events_frame, generate_schedule  # noqa: F401
from simulation.facility import Facility, energy  # noqa: F401
from simulation.rng import rng_for  # noqa: F401
from weather.openmeteo import load_site_weather  # noqa: F401

from aquaops_stream.settings import ROOT, p0_config_path


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text())


def load_cfg(path: str | Path | None = None) -> dict[str, Any]:
    return _load(str(path or p0_config_path()))


def config_sha256(path: str | Path | None = None) -> str:
    return hashlib.sha256(Path(path or p0_config_path()).read_bytes()).hexdigest()


def facility(cfg: dict[str, Any] | None = None) -> Facility:
    return Facility.from_cfg(cfg or load_cfg())


def supply_setpoint_c(cfg: dict[str, Any], mode: str) -> float:
    """Design supply temperature of the cooling loop (chilled water or warm facility water)."""
    return float(cfg["chiller"]["evap_leaving_c"] if mode == "chiller_tower" else cfg["warm_water"]["facility_supply_c"])


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"
