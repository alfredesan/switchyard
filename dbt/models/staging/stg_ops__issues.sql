select
    id as issue_id,
    source,
    metric,
    failed_rule,
    sensor_type,
    status,
    pending_count,
    first_seen_at,
    last_seen_at,
    last_answered_at,
    created_at,
    updated_at
from {{ source('ops', 'issues') }}
