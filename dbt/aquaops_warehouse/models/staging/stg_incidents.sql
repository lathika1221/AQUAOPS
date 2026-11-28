select
    incident_id, facility_id, site, cooling_mode, category, title, severity, status,
    cast(first_observed as timestamp)   as first_observed,
    cast(last_observed as timestamp)    as last_observed,
    cast(cleared_at as timestamp)       as cleared_at,
    hours_active, peak_score, detector_version,
    requires_human_approval, automated_action_taken,
    acknowledged_by,
    cast(acknowledged_at as timestamp)  as acknowledged_at,
    synthetic,
    cast(_commit_ts as timestamp)       as replicated_commit_ts
from {{ source('lake_silver', 'ops_incidents') }}
where not _deleted
