{{ wh_config(dist='even', sort=['event_time']) }}
select
    event_id,
    facility_id,
    site,
    cooling_mode,
    dataset_variant,
    cast(event_time as timestamp)      as event_time,
    cast(event_date as date)           as event_date,
    cast(ingestion_time as timestamp)  as ingestion_time,
    cast(arrival_time as timestamp)    as arrival_time,
    source                             as ingest_path,
    coalesce(is_late, false)           as is_late,
    p_it_kw, makeup_kg_h, blowdown_kg_h, blowdown_cmd_kg_h, conductivity_us_cm,
    t_db_c, t_wb_c, rh_pct, t_supply_c, supply_setpoint_c, supply_shortfall_c, thermal_feasible,
    q_cooling_kw, cop, cooling_power_kw,
    weather_source, weather_model,
    synthetic
from {{ source('lake_silver', 'telemetry') }}
