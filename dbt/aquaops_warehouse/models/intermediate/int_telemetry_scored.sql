-- Telemetry joined to its streaming detector score (one detector version per stream at a time).
select
    t.*,
    s.detector_version,
    s.anomaly_score,
    s.calibrated_threshold,
    s.anomaly_status,
    s.alarm,
    s.warmup_complete,
    s.dominant_residual,
    s.e_hat_kg_h,
    s.d_hat_kg_h
from {{ ref('stg_telemetry') }} t
left join {{ ref('stg_anomaly_scores') }} s
    on s.event_id = t.event_id and s.event_date = t.event_date
