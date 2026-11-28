# Telemetry event contract: `aquaops.telemetry` v1

Topic: `aquaops.telemetry.raw.v1` · key: `facility_id|cooling_mode` · value: UTF-8 JSON object.
Machine-readable form: [`telemetry_v1.schema.json`](telemetry_v1.schema.json) (generated from
`src/aquaops_stream/contracts/telemetry.py`, which is the source of truth).

## Identity and provenance (all required)

| field | type | notes |
|---|---|---|
| `schema_version` | string | `"1.0"`; the consumer accepts major version 1 |
| `event_id` | string | `sha256("1|facility_id|cooling_mode|event_time_utc")[:32]`; the consumer recomputes and rejects a mismatch |
| `facility_id` | string | `sim-<site>-<clean or fault_injected>` |
| `site` | enum | `phoenix`, `dublin`, `chennai` |
| `cooling_mode` | enum | `chiller_tower`, `warm_water` |
| `dataset_variant` | enum | `clean`, `fault_injected` (which P0 dataset was replayed) |
| `event_time_utc` | ISO-8601 | measurement hour; must carry a zero UTC offset and be hour-aligned |
| `ingestion_time_utc` | ISO-8601 | stamped by the producer at publish (microseconds) |
| `replay_id` | string | replay that published the event (not part of the identity) |
| `sequence_no` | integer | row index in the source dataset |
| `synthetic` | `true` | required to be `true` |
| `weather_source`, `weather_model` | string | `open-meteo-archive`, `era5` |

## Metered channels (required; detector inputs)

| field | unit | P0 source column |
|---|---|---|
| `p_it_kw` | kW | `m_p_it_kw` |
| `makeup_kg_h` | kg/h | `m_makeup_kg_h` (site withdrawal) |
| `blowdown_kg_h` | kg/h | `m_blowdown_kg_h` (discharge) |
| `blowdown_cmd_kg_h` | kg/h | `blowdown_cmd_kg_h` (controller output) |
| `conductivity_us_cm` | µS/cm | `m_conductivity_us_cm` |
| `t_db_c`, `t_wb_c` | °C | `m_t_db_c`, `m_t_wb_c` |
| `rh_pct` | % | `m_rh_pct` |

## Operating values (optional; simulated BMS, noise-free)

`t_supply_c`, `supply_setpoint_c`, `supply_shortfall_c`, `thermal_feasible`, `q_cooling_kw`,
`cop` (null in warm-water mode), `w_compressor_kw`, `p_chw_pump_kw`, `p_cw_pump_kw`,
`p_tower_fan_kw`, `p_dry_fan_kw`, `cooling_power_kw` (sum of compressor, pump and fan power).

## Never on the operational topic

Ground-truth labels (`label_fault`, `label_type`, `label_event`) are rejected with reason
`forbidden_field`. Unobservable plant truth (true evaporation, drift, leak flow, evaporative
fraction) is not mapped by the producer. Evaporation and drift shown on the dashboard are the
consumer's **model estimates** from the P0 nominal model on measured inputs.

## Validation and rejection reasons

Decoding uses `json.loads` only (no pickle, eval or dynamic import; `NaN`/`Infinity` literals are
refused). Unknown fields are dropped and never stored. Rejected messages go to
`aquaops.telemetry.dlq.v1` with one of these reasons:

`empty_payload`, `payload_too_large` (>16 KiB), `malformed_json`, `missing_schema_version`,
`invalid_schema_version`, `unsupported_schema_version`, `forbidden_field`,
`missing_required_field`, `missing_required_measurement`, `invalid_type`, `out_of_range`,
`synthetic_flag_required`, `unknown_site`, `unknown_cooling_mode`, `unknown_dataset_variant`,
`invalid_timestamp` (unparseable, no or non-UTC offset, not hour-aligned, before 2000, or more
than 5 minutes in the future), `physically_inconsistent` (wet bulb > dry bulb + 0.5 K),
`event_id_mismatch`, `partition_key_mismatch`, `no_model`.

## DLQ envelope (`aquaops.telemetry.dlq.v1`)

```json
{"dlq_schema_version": "1.0", "dlq_id": "<sha256(dlq|topic|partition|offset)[:32]>", "reason": "malformed_json",
 "detail": "...", "source_topic": "aquaops.telemetry.raw.v1", "source_partition": 2, "source_offset": 1234,
 "source_key": "sim-dublin-clean|warm_water", "received_at": "2026-11-28T11:32:01.123456Z", "consumer_id": "...",
 "payload_encoding": "utf-8", "payload": "<original bytes, or base64 when not UTF-8>"}
```

## Alerts (`aquaops.alerts.v1`)

Key `incident_id`; value with `alert_type` (`incident_opened`, `incident_escalated`,
`incident_cleared`), category, severity, status, facility, times, `synthetic: true`,
`requires_human_approval: true`, `automated_action_taken: false`.

## Example event

```json
{"schema_version":"1.0","event_id":"5d0c…","facility_id":"sim-chennai-fault_injected","site":"chennai",
 "cooling_mode":"chiller_tower","dataset_variant":"fault_injected","event_time_utc":"2024-03-04T07:00:00Z",
 "replay_id":"replay-1a2b3c4d5e6f","sequence_no":19207,"synthetic":true,"weather_source":"open-meteo-archive",
 "weather_model":"era5","p_it_kw":7731.0,"makeup_kg_h":15420.0,"blowdown_kg_h":3881.0,"blowdown_cmd_kg_h":3912.0,
 "conductivity_us_cm":1612.0,"t_db_c":31.4,"t_wb_c":23.9,"rh_pct":52.1,"t_supply_c":14.0,"supply_shortfall_c":0.0,
 "q_cooling_kw":7824.0,"cop":6.1,"w_compressor_kw":1283.0,"p_chw_pump_kw":93.9,"p_cw_pump_kw":91.1,"p_tower_fan_kw":61.5,
 "p_dry_fan_kw":0.0,"supply_setpoint_c":14.0,"thermal_feasible":true,"cooling_power_kw":1529.5,
 "ingestion_time_utc":"2026-11-28T11:39:01.512345Z"}
```
(values illustrative of the format; real values come from the P0 datasets.)
