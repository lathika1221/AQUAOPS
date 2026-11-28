select facility_id, cooling_mode, supply_setpoint_c, detector_version, control_mode, config_version
from {{ source('lake_silver', 'ops_cooling_systems') }}
where not _deleted
