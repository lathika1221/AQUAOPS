{{ wh_config(dist='all') }}
select
    site                as location_key,
    site,
    display_name,
    latitude,
    longitude,
    local_tz,
    climate,
    weather_source,
    weather_model,
    false               as synthetic_location     -- real city; only the facilities are simulated
from {{ ref('stg_locations') }}
