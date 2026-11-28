"""Single reproducible P0 experiment command.

    python experiments/run_p0.py --config experiments/p0.yaml          # full run
    python experiments/run_p0.py --config experiments/p0.yaml --quick  # smaller Monte Carlo
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from evaluation.pipeline import run  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="experiments/p0.yaml")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--sites", nargs="*", default=None)
    a = ap.parse_args()
    run(a.config, quick=a.quick, sites=a.sites)
