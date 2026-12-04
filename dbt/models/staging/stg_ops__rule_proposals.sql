select
    id as proposal_id,
    issue_id,
    ai_call_id,
    position,
    verdict,
    proposal_type,
    status,
    (trial_results ->> 'passed') = 'true' as trial_passed,
    trial_results -> 'rule' ->> 'name' as tested_rule_name,
    trial_rules_version,
    trial_ran_at,
    deployed_rules_version,
    created_at,
    updated_at,
    case
        when deployed_rules_version is not null then updated_at
    end as deployed_at
from {{ source('ops', 'rule_proposals') }}
