select
    id as ai_call_id,
    issue_id,
    created_at,
    trigger,
    outcome,
    skip_reason,
    model,
    prompt_version,
    rules_version,
    input_tokens,
    output_tokens,
    cost_usd,
    latency_ms,
    outcome <> 'skipped' as is_call
from {{ source('ops', 'ai_calls') }}
