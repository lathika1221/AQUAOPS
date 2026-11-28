{{ wh_config(dist='all', sort=['event_date']) }}
select
    {{ dbt.hash('d.facility_id') }}  as facility_key,
    d.site                            as location_key,
    d.cooling_mode                    as cooling_mode_key,
    d.*
from {{ ref('stg_facility_daily') }} d
