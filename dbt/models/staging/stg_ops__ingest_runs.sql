select
    id as ingest_run_id,
    batch_id,
    source,
    http_status,
    started_at,
    finished_at,
    readings_received,
    inserted,
    changed,
    status
from {{ source('ops', 'ingest_runs') }}
