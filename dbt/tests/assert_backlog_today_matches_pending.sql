with today as (
    select coalesce(
        (
            select backlog_at_day_end
            from {{ ref('data_health_daily') }}
            where day = (now() at time zone 'UTC')::date
        ),
        0
    ) as backlog_today
),

pending as (
    select count(*) as pending_now
    from {{ ref('stg_silver__quarantine') }}
    where status = 'pending'
)

select
    today.backlog_today,
    pending.pending_now
from today
cross join pending
where today.backlog_today <> pending.pending_now
