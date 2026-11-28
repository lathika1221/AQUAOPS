-- Incident with its human actions summarised (time to first acknowledgement, number of actions).
with actions as (
    select
        incident_id,
        min(case when action = 'acknowledge' then acted_at end) as first_ack_at,
        count(*)                                                  as action_count
    from {{ ref('stg_incident_actions') }}
    group by incident_id
)
select
    i.*,
    a.first_ack_at,
    coalesce(a.action_count, 0)                                   as action_count,
    case when a.first_ack_at is not null
         then {{ dbt.datediff('i.first_observed', 'a.first_ack_at', 'minute') }} / 60.0 end as hours_to_first_ack
from {{ ref('stg_incidents') }} i
left join actions a on a.incident_id = i.incident_id
