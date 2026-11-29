{{ config(materialized='incremental', unique_key=['event_id', 'detector_version'], incremental_strategy='delete+insert') }}
{{ wh_config(dist='facility_key', sort=['event_time']) }}
select
    {{ dbt.hash('s.facility_id') }}  as facility_key,
    s.site                            as location_key,
    s.cooling_mode                    as cooling_mode_key,
    cast(extract(year from s.event_time) * 1000000 + extract(month from s.event_time) * 10000
         + extract(day from s.event_time) * 100 + extract(hour from s.event_time) as bigint) as time_key,
    s.event_id,
    s.detector_version,
    s.event_time,
    s.event_date,
    s.anomaly_score,
    s.calibrated_threshold,
    s.anomaly_score / nullif(s.calibrated_threshold, 0) as score_to_threshold,
    s.anomaly_status,
    s.alarm,
    s.warmup_complete,
    s.dominant_residual,
    s.data_quality_status,
    s.synthetic
from {{ ref('stg_anomaly_scores') }} s
{% if is_incremental() %}
where s.event_date >= (select {{ dbt.dateadd('day', -var('late_arrival_lookback_days'), 'max(event_date)') }} from {{ this }})
{% endif %}
