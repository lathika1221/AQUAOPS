"""Public read-only dashboard mode renders no mutation controls; local mode keeps incident review.

Runs the real dashboard script with Streamlit's AppTest and stubbed query functions, so it needs no
database. The database-level guarantee (writes refused for the public role) is tested separately in
tests/integration/test_it_public_readonly.py.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from aquaops_stream.app import queries as Q  # noqa: E402
from aquaops_stream.storage import db as dbmod  # noqa: E402

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
T = datetime(2024, 3, 1, tzinfo=timezone.utc)
VIEWS = ["Global overview", "Site monitoring", "Cooling intelligence", "Incident centre", "Research and evaluation",
         "Pipeline monitoring"]

INCIDENTS = pd.DataFrame([{
    "incident_id": "inc-1", "facility_id": "sim-dublin-fault_injected", "site": "dublin", "cooling_mode": "warm_water",
    "category": "potential_cooling_water_leak", "title": "Makeup above modelled demand", "severity": "high",
    "status": "open", "first_observed": T, "last_observed": T, "cleared_at": None, "hours_active": 5, "peak_score": 9.1,
    "detector_version": "v1", "acknowledged_by": None, "acknowledged_at": None, "synthetic": True}])
DETAIL = {**INCIDENTS.iloc[0].to_dict(), "evidence": {"z_water": 6.0}, "operator_note": None,
          "recommendations": {"interpretation": "simulated", "steps": [{"order": 1, "action": "inspect"}],
                              "approval_required": True, "approval_status": "pending", "automated_action": "none"},
          "requires_human_approval": True, "automated_action_taken": False}
EMPTY = pd.DataFrame()


@pytest.fixture()
def stub_queries(monkeypatch):
    calls: list[str] = []
    import streamlit as st
    st.cache_resource.clear()            # the dashboard caches its connection per process
    monkeypatch.setattr(dbmod, "connect", lambda *a, **k: type("C", (), {"closed": False, "broken": False})())
    monkeypatch.setattr(Q, "overview", lambda *a, **k: EMPTY)
    monkeypatch.setattr(Q, "streams", lambda *a, **k: EMPTY)
    monkeypatch.setattr(Q, "incidents", lambda *a, **k: INCIDENTS)
    monkeypatch.setattr(Q, "incident", lambda *a, **k: dict(DETAIL))
    monkeypatch.setattr(Q, "scores", lambda *a, **k: EMPTY)
    monkeypatch.setattr(Q, "research_tables", lambda: {})
    monkeypatch.setattr(Q, "pipeline_summary", lambda *a, **k: {
        "events_published": 0, "telemetry_rows": 0, "rejected": 0, "dlq": 0, "duplicates": 0, "late": 0, "gaps": 0,
        "scores": 0, "health": EMPTY, "publish_failures": 0, "last_processed": None})
    for name in ("latency", "dq_breakdown", "consumer_starts", "replay_runs"):
        monkeypatch.setattr(Q, name, lambda *a, **k: EMPTY)

    def no_writes(*a, **k):
        calls.append("acknowledge_incident")
        raise AssertionError("the public dashboard must never call a write query")
    monkeypatch.setattr(Q, "acknowledge_incident", no_writes)
    return calls


def _env(monkeypatch, public: bool) -> None:
    for role in ("PUBLIC", "READER"):
        monkeypatch.setenv(f"AQUAOPS_DB_{role}_USER", f"u_{role.lower()}")
        monkeypatch.setenv(f"AQUAOPS_DB_{role}_PASSWORD", "test-only")
    if public:
        monkeypatch.setenv("AQUAOPS_PUBLIC_READONLY", "1")
    else:
        monkeypatch.delenv("AQUAOPS_PUBLIC_READONLY", raising=False)


def _mutation_widgets(at: AppTest) -> dict[str, int]:
    return {"text_input": len(at.text_input), "text_area": len(at.text_area), "checkbox": len(at.checkbox),
            "button": len(at.button), "number_input": len(at.number_input)}


def _run_view(view: str) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    at.sidebar.radio[0].set_value(view).run()
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("view", VIEWS)
def test_public_dashboard_has_no_mutation_controls(monkeypatch, stub_queries, view):
    _env(monkeypatch, public=True)
    at = _run_view(view)
    assert _mutation_widgets(at) == {k: 0 for k in ("text_input", "text_area", "checkbox", "button", "number_input")}
    md = " ".join(m.value for m in at.markdown)
    assert "READ-ONLY PUBLIC DEMONSTRATION" in md          # read-only indicator on every view
    assert "SIMULATED FACILITY DATA" in md                 # simulated-data label stays visible
    assert stub_queries == []


def test_public_incident_centre_explains_disabled_review(monkeypatch, stub_queries):
    _env(monkeypatch, public=True)
    at = _run_view("Incident centre")
    assert any("Human review is disabled" in i.value for i in at.info)
    assert not any("Record review" in b.label for b in at.button)


def test_local_dashboard_keeps_incident_acknowledgement(monkeypatch, stub_queries):
    _env(monkeypatch, public=False)
    at = _run_view("Incident centre")
    assert [t.label for t in at.text_input] == ["Operator name"]
    assert [t.label for t in at.text_area] == ["Note (findings, decision)"]
    assert any(b.label == "Record review" for b in at.button)
    md = " ".join(m.value for m in at.markdown)
    assert "READ-ONLY PUBLIC DEMONSTRATION" not in md and "SIMULATED FACILITY DATA" in md


def test_public_mode_uses_the_public_database_role(monkeypatch, stub_queries):
    seen = []
    monkeypatch.setattr(dbmod, "connect", lambda s, *a, **k: seen.append(s.user) or
                        type("C", (), {"closed": False, "broken": False})())
    _env(monkeypatch, public=True)
    _run_view("Incident centre")
    assert seen and set(seen) == {"u_public"}
