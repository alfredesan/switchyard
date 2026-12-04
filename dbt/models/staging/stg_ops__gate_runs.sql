select
    id as gate_run_id,
    started_at,
    finished_at,
    status,
    snapshot_bronze_id,
    rules_version,
    code_version,
    values_checked,
    clean,
    warned,
    quarantined,
    replayed
from {{ source('ops', 'gate_runs') }}
