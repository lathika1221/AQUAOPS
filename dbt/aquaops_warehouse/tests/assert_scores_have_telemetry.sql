select a.event_id from {{ ref('fct_anomalies') }} a
left join {{ ref('fct_telemetry') }} t on t.event_id = a.event_id
where t.event_id is null
