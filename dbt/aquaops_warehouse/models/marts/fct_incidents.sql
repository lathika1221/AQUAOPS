{{ wh_config(dist='all') }}
-- Current state of every incident (from the Aurora CDC snapshot) with its human-action summary.
select
    {{ dbt.hash('i.facility_id') }}  as facility_key,
    i.site                            as location_key,
    i.cooling_mode                    as cooling_mode_key,
    cast(extract(year from i.first_observed) * 1000000 + extract(month from i.first_observed) * 10000
         + extract(day from i.first_observed) * 100 + extract(hour from i.first_observed) as bigint) as first_observed_time_key,
    i.incident_id, i.category, i.title, i.severity, i.status,
    i.first_observed, i.last_observed, i.cleared_at, i.hours_active, i.peak_score, i.detector_version,
    i.acknowledged_by, i.first_ack_at, i.hours_to_first_ack, i.action_count,
    i.requires_human_approval, i.automated_action_taken, i.synthetic,
    i.replicated_commit_ts
from {{ ref('int_incident_lifecycle') }} i
