with bounds as (
    select least(
        (select min(started_at) from {{ ref('stg_ops__ingest_runs') }}),
        (select min(started_at) from {{ ref('stg_ops__gate_runs') }}),
        (select min(first_seen_at) from {{ ref('stg_silver__quarantine') }})
    ) as first_ts
),

days as (
    select
        d::date as day,
        (d + interval '1 day') at time zone 'UTC' as next_day_start
    from bounds
    cross join generate_series(
        (bounds.first_ts at time zone 'UTC')::date::timestamp,
        (now() at time zone 'UTC')::date::timestamp,
        interval '1 day'
    ) as d
),

pulls as (
    select
        (started_at at time zone 'UTC')::date as day,
        count(*) as pulls,
        count(*) filter (where status = 'failed') as pulls_failed,
        sum(readings_received) as readings_received,
        sum(inserted) as readings_inserted
    from {{ ref('stg_ops__ingest_runs') }}
    group by 1
),

gates as (
    select
        (started_at at time zone 'UTC')::date as day,
        count(*) as gate_runs,
        sum(values_checked) as values_checked,
        sum(clean) as values_clean,
        sum(warned) as values_warned,
        sum(quarantined) as values_quarantined,
        sum(replayed) as values_replayed,
        max(rules_version) as rules_version
    from {{ ref('stg_ops__gate_runs') }}
    where status = 'succeeded'
    group by 1
),

new_quarantine as (
    select
        (first_seen_at at time zone 'UTC')::date as day,
        count(*) as new_quarantined
    from {{ ref('stg_silver__quarantine') }}
    group by 1
),

backlog as (
    select
        days.day,
        count(q.bronze_id) as backlog_at_day_end
    from days
    left join {{ ref('stg_silver__quarantine') }} as q
        on q.first_seen_at < days.next_day_start
        and (q.left_pending_at is null or q.left_pending_at >= days.next_day_start)
    group by days.day
),

deployments as (
    select
        (deployed_at at time zone 'UTC')::date as day,
        count(*) as rules_deployed
    from {{ ref('stg_ops__rule_proposals') }}
    where deployed_at is not null
    group by 1
)

select
    days.day,
    coalesce(pulls.pulls, 0) as pulls,
    coalesce(pulls.pulls_failed, 0) as pulls_failed,
    coalesce(pulls.readings_received, 0) as readings_received,
    coalesce(pulls.readings_inserted, 0) as readings_inserted,
    coalesce(gates.gate_runs, 0) as gate_runs,
    coalesce(gates.values_checked, 0) as values_checked,
    coalesce(gates.values_clean, 0) as values_clean,
    coalesce(gates.values_warned, 0) as values_warned,
    coalesce(gates.values_quarantined, 0) as values_quarantined,
    coalesce(gates.values_replayed, 0) as values_replayed,
    coalesce(new_quarantine.new_quarantined, 0) as new_quarantined,
    backlog.backlog_at_day_end,
    coalesce(deployments.rules_deployed, 0) as rules_deployed,
    gates.rules_version
from days
left join pulls on pulls.day = days.day
left join gates on gates.day = days.day
left join new_quarantine on new_quarantine.day = days.day
left join backlog on backlog.day = days.day
left join deployments on deployments.day = days.day
order by days.day
