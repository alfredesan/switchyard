select
    day,
    values_checked,
    values_clean,
    values_warned,
    values_quarantined
from {{ ref('data_health_daily') }}
where values_clean + values_warned + values_quarantined > values_checked
