{{ config(materialized='incremental', unique_key='event_id', incremental_strategy='delete+insert',
          on_schema_change='append_new_columns') }}
{{ wh_config(dist='facility_key', sort=['event_time']) }}
-- Incremental: re-reads the last late_arrival_lookback_days of event dates so late events and
-- late-arriving scores replace their earlier version (delete+insert on event_id).
select
    {{ dbt.hash('t.facility_id') }}  as facility_key,
    t.site                            as location_key,
    t.cooling_mode                    as cooling_mode_key,
    cast(extract(year from t.event_time) * 1000000 + extract(month from t.event_time) * 10000
         + extract(day from t.event_time) * 100 + extract(hour from t.event_time) as bigint) as time_key,
    t.event_id,
    t.event_time,
    t.event_date,
    t.dataset_variant,
    t.ingest_path,
    t.is_late,
    t.p_it_kw, t.makeup_kg_h, t.blowdown_kg_h, t.blowdown_cmd_kg_h, t.conductivity_us_cm,
    t.t_db_c, t.t_wb_c, t.rh_pct, t.t_supply_c, t.supply_shortfall_c, t.thermal_feasible,
    t.cooling_power_kw,
    t.makeup_kg_h - t.blowdown_kg_h   as consumption_kg_h_est,
    t.e_hat_kg_h                      as modelled_evaporation_kg_h,
    t.synthetic
from {{ ref('int_telemetry_scored') }} t
{% if is_incremental() %}
where t.event_date >= (select {{ dbt.dateadd('day', -var('late_arrival_lookback_days'), 'max(event_date)') }} from {{ this }})
{% endif %}
