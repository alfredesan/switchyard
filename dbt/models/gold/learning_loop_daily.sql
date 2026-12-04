with bounds as (
    select least(
        (select min(created_at) from {{ ref('stg_ops__ai_calls') }}),
        (select min(created_at) from {{ ref('stg_ops__issues') }}),
        (select min(first_seen_at) from {{ ref('stg_silver__quarantine') }})
    ) as first_ts
),

days as (
    select d::date as day
    from bounds
    cross join generate_series(
        (bounds.first_ts at time zone 'UTC')::date::timestamp,
        (now() at time zone 'UTC')::date::timestamp,
        interval '1 day'
    ) as d
),

learned_rules as (
    select coalesce(array_agg(distinct tested_rule_name), '{}'::text[]) as rule_names
    from {{ ref('stg_ops__rule_proposals') }}
    where deployed_rules_version is not null
        and tested_rule_name is not null
),

handled_clean as (
    select
        (c.validated_at at time zone 'UTC')::date as day,
        count(*) as handled
    from {{ ref('stg_silver__clean_values') }} as c
    cross join learned_rules
    where c.applied_rules && learned_rules.rule_names
    group by 1
),

handled_rejected as (
    select
        (q.left_pending_at at time zone 'UTC')::date as day,
        count(*) as handled
    from {{ ref('stg_silver__quarantine') }} as q
    cross join learned_rules
    where q.status = 'rejected'
        and q.failed_rules && learned_rules.rule_names
    group by 1
),

ai as (
    select
        (created_at at time zone 'UTC')::date as day,
        count(*) filter (where is_call) as ai_calls,
        count(*) filter (where outcome = 'answered') as ai_answered,
        count(*) filter (where outcome = 'invalid_answer') as ai_invalid_answers,
        count(*) filter (where outcome = 'api_error') as ai_api_errors,
        count(*) filter (where not is_call) as ai_calls_avoided,
        count(*) filter (where skip_reason = 'proposal_open') as avoided_proposal_open,
        count(*) filter (where skip_reason = 'dismissed_unchanged') as avoided_dismissed_unchanged,
        count(*) filter (where skip_reason = 'same_fingerprint') as avoided_same_fingerprint,
        count(*) filter (where skip_reason = 'budget') as avoided_budget,
        sum(cost_usd) as ai_cost_usd,
        sum(input_tokens) as ai_input_tokens,
        sum(output_tokens) as ai_output_tokens
    from {{ ref('stg_ops__ai_calls') }}
    group by 1
),

failing as (
    select
        (first_seen_at at time zone 'UTC')::date as day,
        count(*) as new_failing_values
    from {{ ref('stg_silver__quarantine') }}
    group by 1
),

proposals as (
    select
        (created_at at time zone 'UTC')::date as day,
        count(*) filter (where verdict <> 'NEED_MORE_DATA') as rule_proposals,
        count(*) filter (where verdict = 'NEED_MORE_DATA') as need_more_data_answers
    from {{ ref('stg_ops__rule_proposals') }}
    group by 1
),

trials as (
    select
        (trial_ran_at at time zone 'UTC')::date as day,
        count(*) as trials,
        count(*) filter (where trial_passed) as trials_passed
    from {{ ref('stg_ops__rule_proposals') }}
    where trial_ran_at is not null
    group by 1
),

decisions as (
    select
        (decided_at at time zone 'UTC')::date as day,
        count(*) filter (where action = 'accept') as accepts,
        count(*) filter (where action = 'dismiss') as dismisses
    from {{ ref('stg_ops__decision_log') }}
    group by 1
),

deployments as (
    select
        (p.deployed_at at time zone 'UTC')::date as day,
        count(*) as rules_deployed,
        round(
            (percentile_cont(0.5) within group (
                order by extract(epoch from p.deployed_at - i.created_at) / 3600
            ))::numeric,
            2
        ) as median_hours_issue_to_deploy
    from {{ ref('stg_ops__rule_proposals') }} as p
    inner join {{ ref('stg_ops__issues') }} as i
        on i.issue_id = p.issue_id
    where p.deployed_at is not null
    group by 1
),

joined as (
    select
        days.day,
        coalesce(handled_clean.handled, 0) + coalesce(handled_rejected.handled, 0)
            as values_handled_by_learned_rules,
        coalesce(ai.ai_calls, 0) as ai_calls,
        coalesce(ai.ai_answered, 0) as ai_answered,
        coalesce(ai.ai_invalid_answers, 0) as ai_invalid_answers,
        coalesce(ai.ai_api_errors, 0) as ai_api_errors,
        coalesce(ai.ai_calls_avoided, 0) as ai_calls_avoided,
        coalesce(ai.avoided_proposal_open, 0) as avoided_proposal_open,
        coalesce(ai.avoided_dismissed_unchanged, 0) as avoided_dismissed_unchanged,
        coalesce(ai.avoided_same_fingerprint, 0) as avoided_same_fingerprint,
        coalesce(ai.avoided_budget, 0) as avoided_budget,
        coalesce(ai.ai_cost_usd, 0) as ai_cost_usd,
        coalesce(ai.ai_input_tokens, 0) as ai_input_tokens,
        coalesce(ai.ai_output_tokens, 0) as ai_output_tokens,
        coalesce(failing.new_failing_values, 0) as new_failing_values,
        coalesce(proposals.rule_proposals, 0) as rule_proposals,
        coalesce(proposals.need_more_data_answers, 0) as need_more_data_answers,
        coalesce(trials.trials, 0) as trials,
        coalesce(trials.trials_passed, 0) as trials_passed,
        coalesce(decisions.accepts, 0) as accepts,
        coalesce(decisions.dismisses, 0) as dismisses,
        coalesce(deployments.rules_deployed, 0) as rules_deployed,
        deployments.median_hours_issue_to_deploy
    from days
    left join handled_clean on handled_clean.day = days.day
    left join handled_rejected on handled_rejected.day = days.day
    left join ai on ai.day = days.day
    left join failing on failing.day = days.day
    left join proposals on proposals.day = days.day
    left join trials on trials.day = days.day
    left join decisions on decisions.day = days.day
    left join deployments on deployments.day = days.day
)

select
    day,
    values_handled_by_learned_rules,
    ai_calls,
    ai_answered,
    ai_invalid_answers,
    ai_api_errors,
    ai_calls_avoided,
    avoided_proposal_open,
    avoided_dismissed_unchanged,
    avoided_same_fingerprint,
    avoided_budget,
    ai_cost_usd,
    ai_input_tokens,
    ai_output_tokens,
    new_failing_values,
    round(1000.0 * ai_calls / nullif(new_failing_values, 0), 2) as ai_calls_per_1000_failing_values,
    rule_proposals,
    need_more_data_answers,
    trials,
    trials_passed,
    round(trials_passed::numeric / nullif(trials, 0), 3) as trial_pass_rate,
    accepts,
    dismisses,
    round(accepts::numeric / nullif(accepts + dismisses, 0), 3) as acceptance_rate,
    rules_deployed,
    median_hours_issue_to_deploy
from joined
order by day
