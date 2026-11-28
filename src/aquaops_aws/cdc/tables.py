"""Replicated operational tables: primary keys (required by DMS for UPDATE/DELETE) and DMS columns."""
from __future__ import annotations

SCHEMA = "ops"
PRIMARY_KEYS: dict[str, list[str]] = {
    "locations": ["site"],
    "facilities": ["facility_id"],
    "cooling_systems": ["facility_id", "cooling_mode"],
    "incidents": ["incident_id"],
    "incident_actions": ["action_id"],
    "audit_log": ["audit_id"],
    "cdc_heartbeat": ["heartbeat_id"],
}
# columns DMS adds to every S3 record (task settings: IncludeOpForFullLoad, TimestampColumnName,
# and a transformation rule adding $AR_H_CHANGE_SEQ / $AR_H_STREAM_POSITION header columns)
OP, COMMIT_TS, CHANGE_SEQ, STREAM_POS = "Op", "dms_commit_ts", "dms_change_seq", "dms_stream_position"
DMS_COLS = [OP, COMMIT_TS, CHANGE_SEQ, STREAM_POS]
FULL_LOAD_SEQ = "0" * 35          # full-load rows carry no change sequence; they precede every CDC change
