{{ wh_config(dist='all') }}
with modes as (
    select 'chiller_tower' as cooling_mode, 'Chiller with cooling tower (evaporative heat rejection)' as description,
           true as evaporative_heat_rejection
    union all
    select 'warm_water', 'Warm-water direct-to-chip with dry cooler and evaporative trim', true
)
select
    m.cooling_mode            as cooling_mode_key,
    m.cooling_mode,
    m.description,
    m.evaporative_heat_rejection,
    min(c.supply_setpoint_c)  as supply_setpoint_c,
    max(c.control_mode)       as control_mode           -- always advisory_only
from modes m
left join {{ ref('stg_cooling_systems') }} c on c.cooling_mode = m.cooling_mode
group by 1, 2, 3, 4
