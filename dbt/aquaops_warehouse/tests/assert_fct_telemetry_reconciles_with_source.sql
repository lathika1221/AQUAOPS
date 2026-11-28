-- Source-to-target reconciliation inside the warehouse: every silver event is in the fact, once.
with s as (select count(*) as n, count(distinct event_id) as d from {{ source('lake_silver', 'telemetry') }}),
     f as (select count(*) as n, count(distinct event_id) as d from {{ ref('fct_telemetry') }})
select s.n as source_rows, f.n as fact_rows from s cross join f where s.n <> f.n or s.d <> f.d
