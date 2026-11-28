"""Event contract v1: validation and rejection reasons (fast, no infrastructure)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from aquaops_stream.contracts import telemetry as C
from p1_helpers import make_event, payload


def reason(raw: bytes | None) -> str:
    with pytest.raises(C.ValidationError) as e:
        C.decode_and_validate(raw)
    return e.value.reason


def test_valid_event_roundtrip():
    ev = make_event(5)
    t = C.decode_and_validate(payload(ev))
    assert t.event_id == ev["event_id"]
    assert t.event_time == datetime(2024, 1, 1, 5, tzinfo=timezone.utc)
    assert t.key == "sim-chennai-fault_injected|chiller_tower"
    assert t.raw["synthetic"] is True


def test_event_id_is_deterministic_and_identity_based():
    a = C.make_event_id("sim-dublin-clean", "warm_water", "2024-03-01T05:00:00Z")
    assert a == C.make_event_id("sim-dublin-clean", "warm_water", "2024-03-01T05:00:00Z")
    assert a != C.make_event_id("sim-dublin-clean", "chiller_tower", "2024-03-01T05:00:00Z")
    assert a != C.make_event_id("sim-dublin-fault_injected", "warm_water", "2024-03-01T05:00:00Z")
    # the replay id is not part of the identity: replaying again yields the same id
    assert make_event(3, replay_id="r1")["event_id"] == make_event(3, replay_id="r2")["event_id"]


@pytest.mark.parametrize("mutate,expected", [
    (lambda e: e.pop("makeup_kg_h"), "missing_required_measurement"),
    (lambda e: e.update(conductivity_us_cm=None), "missing_required_measurement"),
    (lambda e: e.pop("replay_id"), "missing_required_field"),
    (lambda e: e.update(makeup_kg_h="12"), "invalid_type"),
    (lambda e: e.update(makeup_kg_h=True), "invalid_type"),
    (lambda e: e.update(makeup_kg_h=-5.0), "out_of_range"),
    (lambda e: e.update(rh_pct=140.0), "out_of_range"),
    (lambda e: e.update(synthetic=False), "synthetic_flag_required"),
    (lambda e: e.update(site="atlantis"), "unknown_site"),
    (lambda e: e.update(cooling_mode="immersion"), "unknown_cooling_mode"),
    (lambda e: e.update(schema_version="2.0"), "unsupported_schema_version"),
    (lambda e: e.pop("schema_version"), "missing_schema_version"),
    (lambda e: e.update(label_fault=True), "forbidden_field"),
    (lambda e: e.update(event_id="0" * 32), "event_id_mismatch"),
    (lambda e: e.update(t_wb_c=e["t_db_c"] + 3), "physically_inconsistent"),
])
def test_rejections(mutate, expected):
    ev = make_event(1)
    mutate(ev)
    assert reason(json.dumps(ev).encode()) == expected


@pytest.mark.parametrize("value", ["2024-01-01T05:00:00", "2024-01-01T10:30:00+05:30", "yesterday", "2024-01-01T05:30:00Z",
                                   "1990-01-01T00:00:00Z"])
def test_invalid_timestamps(value):
    ev = make_event(5)
    ev["event_time_utc"] = value
    assert reason(json.dumps(ev).encode()) == "invalid_timestamp"


def test_future_timestamp_rejected():
    future = (datetime.now(timezone.utc) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    ev = make_event(0, t0=future)
    assert reason(payload(ev)) == "invalid_timestamp"


@pytest.mark.parametrize("raw,expected", [
    (None, "empty_payload"), (b"{not json", "malformed_json"), (b"[1,2]", "malformed_json"), (b"\xff\xfe", "malformed_json"),
    (b'{"schema_version":"1.0","p_it_kw":NaN}', "malformed_json"), (b"x" * (C.MAX_PAYLOAD_BYTES + 1), "payload_too_large"),
])
def test_malformed_payloads(raw, expected):
    assert reason(raw) == expected


def test_unknown_fields_are_dropped_not_stored():
    ev = make_event(2, __class__="os.system", extra_field=1)
    t = C.decode_and_validate(payload(ev))
    assert "__class__" not in t.raw and "extra_field" not in t.raw
    assert set(t.raw) == {f.name for f in C.FIELDS}


def test_json_schema_lists_required_fields():
    js = C.json_schema()
    assert "makeup_kg_h" in js["required"] and "event_id" in js["required"]
    assert js["properties"]["synthetic"] == {"const": True}
    assert not any(k.startswith("label_") for k in js["properties"])
