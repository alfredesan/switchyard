select
    source,
    sensor_id,
    reading_ts,
    metric,
    value,
    bronze_id,
    rules_version,
    applied_rules,
    warnings,
    validated_at
from {{ source('silver', 'clean_values') }}
