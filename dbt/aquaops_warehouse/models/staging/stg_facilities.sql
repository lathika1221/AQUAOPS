select facility_id, site, dataset_variant, display_name, it_design_kw, synthetic
from {{ source('lake_silver', 'ops_facilities') }}
where not _deleted
