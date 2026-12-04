select
    id as decision_id,
    decided_at,
    actor,
    action,
    issue_id,
    proposal_id,
    rules_version,
    reason
from {{ source('ops', 'decision_log') }}
