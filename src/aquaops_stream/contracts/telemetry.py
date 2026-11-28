"""Versioned telemetry event contract (schema ``aquaops.telemetry`` v1).

Events are flat JSON objects encoded as UTF-8. Decoding uses ``json.loads``
only: no pickle, no eval, no dynamic imports, so a payload can never execute
code. Validation is explicit and returns a machine-readable rejection reason
that the consumer forwards to the dead-letter queue.

Ground-truth fault labels (``label_*``) and unobservable plant truth
(true evaporation, drift, leak flow, evaporative fraction) are NOT part of the
contract: the consumer's detector only ever sees what a facility could meter.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from aquaops_stream.settings import MODES, SITES

SCHEMA_NAME = "aquaops.telemetry"
SCHEMA_VERSION = "1.0"
SUPPORTED_MAJOR = 1
MAX_PAYLOAD_BYTES = 16_384
MAX_FUTURE_SKEW = timedelta(minutes=5)
MIN_EVENT_TIME = datetime(2000, 1, 1, tzinfo=timezone.utc)
DATASET_VARIANTS = ("clean", "fault_injected")


@dataclass(frozen=True)
class Field:
    name: str
    kind: str                 # "str" | "float" | "bool" | "int" | "time"
    required: bool
    lo: float | None = None
    hi: float | None = None
    unit: str = ""
    doc: str = ""


IDENTITY = (
    Field("schema_version", "str", True, doc="'<major>.<minor>'; consumer accepts major 1"),
    Field("event_id", "str", True, doc="deterministic: sha256(facility_id|cooling_mode|event_time_utc)[:32]"),
    Field("facility_id", "str", True, doc="simulated facility identifier, e.g. sim-chennai-fault_injected"),
    Field("site", "str", True, doc="phoenix | dublin | chennai"),
    Field("cooling_mode", "str", True, doc="chiller_tower | warm_water"),
    Field("dataset_variant", "str", True, doc="clean | fault_injected (which P0 dataset the replay reads)"),
    Field("event_time_utc", "time", True, doc="measurement hour, ISO-8601 with offset, must be UTC and hour-aligned"),
    Field("ingestion_time_utc", "time", True, doc="time the producer published the event"),
    Field("replay_id", "str", True),
    Field("sequence_no", "int", True, lo=0, doc="row index in the source dataset"),
    Field("synthetic", "bool", True, doc="must be true: every event in this repository is simulated"),
    Field("weather_source", "str", True),
    Field("weather_model", "str", True),
)

# Metered channels the detector needs (P0 sensor layer, prefix m_ in the P0 datasets).
MEASUREMENTS = (
    Field("p_it_kw", "float", True, 0.0, 1e6, "kW", "measured IT electrical power"),
    Field("makeup_kg_h", "float", True, 0.0, 1e7, "kg/h", "measured tower makeup flow (= site withdrawal)"),
    Field("blowdown_kg_h", "float", True, 0.0, 1e7, "kg/h", "measured blowdown flow (= discharge)"),
    Field("blowdown_cmd_kg_h", "float", True, 0.0, 1e7, "kg/h", "blowdown controller command (digital output)"),
    Field("conductivity_us_cm", "float", True, 0.0, 1e5, "uS/cm", "measured basin conductivity"),
    Field("t_db_c", "float", True, -60.0, 65.0, "degC", "measured site dry-bulb temperature"),
    Field("t_wb_c", "float", True, -60.0, 45.0, "degC", "measured site wet-bulb temperature"),
    Field("rh_pct", "float", True, 0.0, 100.0, "%", "measured relative humidity"),
)

# Operating values reported by the (simulated) BMS. Optional: may be null.
OPERATING = (
    Field("t_supply_c", "float", False, -10.0, 80.0, "degC", "attainable facility / chilled-water supply temperature"),
    Field("supply_setpoint_c", "float", False, -10.0, 80.0, "degC", "supply temperature setpoint"),
    Field("supply_shortfall_c", "float", False, 0.0, 80.0, "K", "max(supply - setpoint, 0)"),
    Field("thermal_feasible", "bool", False, doc="false when the setpoint cannot be met"),
    Field("q_cooling_kw", "float", False, 0.0, 1e6, "kW"),
    Field("cop", "float", False, 0.0, 100.0, "-", "chiller COP (null in warm-water mode)"),
    Field("w_compressor_kw", "float", False, 0.0, 1e6, "kW"),
    Field("p_chw_pump_kw", "float", False, 0.0, 1e6, "kW"),
    Field("p_cw_pump_kw", "float", False, 0.0, 1e6, "kW"),
    Field("p_tower_fan_kw", "float", False, 0.0, 1e6, "kW"),
    Field("p_dry_fan_kw", "float", False, 0.0, 1e6, "kW"),
    Field("cooling_power_kw", "float", False, 0.0, 1e6, "kW", "sum of compressor, pump and fan power (cooling energy proxy)"),
)

FIELDS: tuple[Field, ...] = IDENTITY + MEASUREMENTS + OPERATING
FIELD_BY_NAME = {f.name: f for f in FIELDS}
MEASUREMENT_NAMES = tuple(f.name for f in MEASUREMENTS)
FORBIDDEN_PREFIXES = ("label_",)           # ground truth must never travel on the operational topic


class ValidationError(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_us(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_time(v: Any) -> datetime:
    if not isinstance(v, str):
        raise ValueError("not a string")
    t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timestamp has no UTC offset")
    if t.utcoffset() != timedelta(0):
        raise ValueError("timestamp offset is not UTC")
    return t.astimezone(timezone.utc)


def facility_id(site: str, variant: str) -> str:
    return f"sim-{site}-{variant}"


def stream_key(facility: str, mode: str) -> str:
    """Kafka partition key and detector-state key: one ordered stream per facility and cooling system."""
    return f"{facility}|{mode}"


def make_event_id(facility: str, mode: str, event_time_utc: str) -> str:
    h = hashlib.sha256(f"{SUPPORTED_MAJOR}|{facility}|{mode}|{event_time_utc}".encode()).hexdigest()
    return h[:32]


def encode(event: Mapping[str, Any]) -> bytes:
    return json.dumps(event, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _reject_constant(c: str) -> float:
    raise ValueError(f"non-finite number {c}")


@dataclass(frozen=True)
class TelemetryEvent:
    raw: dict[str, Any]
    event_time: datetime
    ingestion_time: datetime

    @property
    def event_id(self) -> str:
        return str(self.raw["event_id"])

    @property
    def key(self) -> str:
        return stream_key(self.raw["facility_id"], self.raw["cooling_mode"])

    def get(self, name: str, default: Any = None) -> Any:
        return self.raw.get(name, default)


def decode_and_validate(payload: bytes | None, now: datetime | None = None) -> TelemetryEvent:
    """Parse and validate one message. Raises ValidationError(reason, detail)."""
    if payload is None:
        raise ValidationError("empty_payload", "message has no value")
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValidationError("payload_too_large", f"{len(payload)} bytes > {MAX_PAYLOAD_BYTES}")
    try:
        obj = json.loads(payload.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as e:
        raise ValidationError("malformed_json", str(e)[:200]) from None
    if not isinstance(obj, dict):
        raise ValidationError("malformed_json", "top-level JSON value is not an object")
    sv = obj.get("schema_version")
    if not isinstance(sv, str) or not sv.split(".")[0].isdigit():
        raise ValidationError("missing_schema_version" if sv is None else "invalid_schema_version", repr(sv)[:50])
    if int(sv.split(".")[0]) != SUPPORTED_MAJOR:
        raise ValidationError("unsupported_schema_version", sv[:20])
    bad = [k for k in obj if isinstance(k, str) and k.startswith(FORBIDDEN_PREFIXES)]
    if bad:
        raise ValidationError("forbidden_field", f"ground-truth fields not allowed on the telemetry topic: {bad[:5]}")
    for f in FIELDS:
        v = obj.get(f.name)
        if v is None:
            if f.required:
                reason = "missing_required_measurement" if f in MEASUREMENTS else "missing_required_field"
                raise ValidationError(reason, f.name)
            continue
        if f.kind == "float":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValidationError("invalid_type", f"{f.name}={v!r:.40}")
            if (f.lo is not None and v < f.lo) or (f.hi is not None and v > f.hi):
                raise ValidationError("out_of_range", f"{f.name}={v} outside [{f.lo}, {f.hi}] {f.unit}")
        elif f.kind == "int":
            if isinstance(v, bool) or not isinstance(v, int) or (f.lo is not None and v < f.lo):
                raise ValidationError("invalid_type", f"{f.name}={v!r:.40}")
        elif f.kind == "bool":
            if not isinstance(v, bool):
                raise ValidationError("invalid_type", f"{f.name}={v!r:.40}")
        elif f.kind in ("str", "time"):
            if not isinstance(v, str) or not v or len(v) > 200:
                raise ValidationError("invalid_type", f"{f.name}")
    if obj["synthetic"] is not True:
        raise ValidationError("synthetic_flag_required", "synthetic must be true for simulated telemetry")
    if obj["site"] not in SITES:
        raise ValidationError("unknown_site", str(obj["site"])[:40])
    if obj["cooling_mode"] not in MODES:
        raise ValidationError("unknown_cooling_mode", str(obj["cooling_mode"])[:40])
    if obj["dataset_variant"] not in DATASET_VARIANTS:
        raise ValidationError("unknown_dataset_variant", str(obj["dataset_variant"])[:40])
    try:
        et = parse_time(obj["event_time_utc"])
    except ValueError as e:
        raise ValidationError("invalid_timestamp", f"event_time_utc: {e}") from None
    try:
        it = parse_time(obj["ingestion_time_utc"])
    except ValueError as e:
        raise ValidationError("invalid_timestamp", f"ingestion_time_utc: {e}") from None
    now = now or datetime.now(timezone.utc)
    if et < MIN_EVENT_TIME or et > now + MAX_FUTURE_SKEW or et > it + MAX_FUTURE_SKEW:
        raise ValidationError("invalid_timestamp", f"event_time_utc {iso(et)} outside plausible range")
    if et.minute or et.second or et.microsecond:
        raise ValidationError("invalid_timestamp", "event_time_utc must be hour-aligned (hourly telemetry)")
    if obj["t_wb_c"] > obj["t_db_c"] + 0.5:
        raise ValidationError("physically_inconsistent", "wet bulb above dry bulb")
    expected = make_event_id(obj["facility_id"], obj["cooling_mode"], iso(et))
    if obj["event_id"] != expected:
        raise ValidationError("event_id_mismatch", "event_id is not the deterministic id of facility/mode/time")
    clean = {f.name: obj.get(f.name) for f in FIELDS}          # unknown fields are dropped, never stored
    return TelemetryEvent(clean, et, it)


def json_schema() -> dict[str, Any]:
    """JSON Schema (draft 2020-12) rendering of the contract, for documentation and external producers."""
    kinds = {"str": {"type": "string"}, "float": {"type": "number"}, "bool": {"type": "boolean"},
             "int": {"type": "integer"}, "time": {"type": "string", "format": "date-time"}}
    props: dict[str, Any] = {}
    for f in FIELDS:
        p = dict(kinds[f.kind])
        if f.lo is not None:
            p["minimum"] = f.lo
        if f.hi is not None:
            p["maximum"] = f.hi
        desc = " ".join(x for x in (f.doc, f"[{f.unit}]" if f.unit else "") if x)
        if desc:
            p["description"] = desc
        if not f.required:
            p = {"anyOf": [p, {"type": "null"}]}
        props[f.name] = p
    props["synthetic"] = {"const": True}
    props["site"] = {"enum": list(SITES)}
    props["cooling_mode"] = {"enum": list(MODES)}
    props["dataset_variant"] = {"enum": list(DATASET_VARIANTS)}
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "aquaops.telemetry.v1",
            "title": "AQUAOPS simulated cooling-water telemetry event v1", "type": "object",
            "required": [f.name for f in FIELDS if f.required], "properties": props}
