select
    bronze_id,
    metric,
    source,
    sensor_id,
    reading_ts,
    raw_value,
    parsed_value,
    reason_codes,
    failed_rules,
    rules_version,
    last_rules_version,
    last_evaluated_at,
    status,
    first_seen_at,
    last_seen_at,
    case
        when status in ('replayed', 'rejected', 'superseded') then last_evaluated_at
    end as left_pending_at
from {{ source('silver', 'quarantine') }}
