select action_id, incident_id, action, actor, actor_type, cast(acted_at as timestamp) as acted_at
from {{ source('lake_silver', 'ops_incident_actions') }}
where not _deleted
