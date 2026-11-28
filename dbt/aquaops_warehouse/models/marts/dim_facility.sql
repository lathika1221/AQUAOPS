{{ wh_config(dist='all') }}
select
    {{ dbt.hash('f.facility_id') }}   as facility_key,
    f.facility_id,
    f.site                            as location_key,
    f.dataset_variant,
    f.display_name,
    f.it_design_kw,
    f.synthetic
from {{ ref('stg_facilities') }} f
