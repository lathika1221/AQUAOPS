select site, display_name, latitude, longitude, local_tz, climate, weather_source, weather_model
from {{ source('lake_silver', 'ops_locations') }}
where not _deleted
