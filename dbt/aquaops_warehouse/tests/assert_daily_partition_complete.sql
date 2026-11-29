{{ config(severity='warn') }}
-- Partition completeness: interior days of each stream must have 24 hourly events (warn only).
with d as (
    select facility_id, cooling_mode, event_date, hours_observed,
           min(event_date) over (partition by facility_id, cooling_mode) as d0,
           max(event_date) over (partition by facility_id, cooling_mode) as d1
    from {{ ref('fct_facility_daily') }}
)
select * from d where event_date > d0 and event_date < d1 and hours_observed < 24
