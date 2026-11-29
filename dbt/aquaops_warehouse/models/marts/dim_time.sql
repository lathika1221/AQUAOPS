{{ wh_config(dist='all', sort=['hour_start_utc']) }}
-- Hourly calendar (UTC). Built from a digit spine so it runs on Redshift, where generate_series
-- cannot feed a table.
with d as (
    select 0 as n union all select 1 union all select 2 union all select 3 union all select 4
    union all select 5 union all select 6 union all select 7 union all select 8 union all select 9
),
spine as (
    select a.n + 10 * b.n + 100 * c.n + 1000 * e.n + 10000 * f.n as h
    from d a cross join d b cross join d c cross join d e cross join d f
),
hours as (
    select {{ dbt.dateadd('hour', 'h', "cast('" ~ var('dim_time_start') ~ "' as timestamp)") }} as hour_start_utc
    from spine
    where h < {{ var('dim_time_hours') }}
)
select
    cast(extract(year from hour_start_utc) * 1000000 + extract(month from hour_start_utc) * 10000
         + extract(day from hour_start_utc) * 100 + extract(hour from hour_start_utc) as bigint) as time_key,
    hour_start_utc,
    cast(hour_start_utc as date)                    as date_utc,
    cast(extract(year from hour_start_utc) as int)  as year,
    cast(extract(month from hour_start_utc) as int) as month,
    cast(extract(day from hour_start_utc) as int)   as day_of_month,
    cast(extract(hour from hour_start_utc) as int)  as hour_of_day_utc,
    cast(extract(dow from hour_start_utc) as int)   as day_of_week,      -- 0 = Sunday
    extract(dow from hour_start_utc) in (0, 6)      as is_weekend,
    case when extract(month from hour_start_utc) in (12, 1, 2) then 'DJF'
         when extract(month from hour_start_utc) in (3, 4, 5) then 'MAM'
         when extract(month from hour_start_utc) in (6, 7, 8) then 'JJA'
         else 'SON' end                             as meteorological_season
from hours
