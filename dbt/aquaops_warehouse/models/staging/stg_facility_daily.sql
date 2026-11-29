select
    facility_id, site, cooling_mode, dataset_variant, cast(event_date as date) as event_date,
    hours_observed, completeness_ratio, makeup_m3, blowdown_m3, consumption_m3_est, mean_conductivity_us_cm,
    it_energy_mwh, cooling_energy_mwh, water_intensity_l_per_kwh, mean_t_wb_c, max_t_db_c,
    scored_hours, alarm_hours, max_anomaly_score, late_events, synthetic
from {{ source('lake_gold', 'facility_daily') }}
