"""Streaming vs batch P0 detector on the real P0 processed datasets (2024 test year, all 12 streams).

Needs the processed datasets (`make data`, ~30 s); skipped when they are absent.
"""
from __future__ import annotations

import pytest

from aquaops_stream.detection.equivalence import compare
from aquaops_stream.replay.datasets import resolve_streams

SPECS = resolve_streams("all", "all", "all")
pytestmark = pytest.mark.skipif(not all(s.path.exists() for s in SPECS), reason="P0 processed datasets not generated (make data)")


@pytest.mark.parametrize("spec", SPECS, ids=lambda s: f"{s.site}-{s.mode}-{s.variant}")
def test_stream_equals_batch_on_test_year(spec):
    r = compare(spec, "2024-01-01", "2024-12-31 23:00", restart_every=1000)
    assert r["n_events"] == 8784
    assert r["undefined_score_positions_identical"]
    assert r["n_score_outside_tolerance"] == 0, r
    assert r["alarm_mismatches"] == 0, r
    assert r["equivalent"]
