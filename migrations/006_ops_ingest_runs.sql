CREATE TABLE ops.ingest_runs (
    id                 bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id           text        NOT NULL,
    source             text        NOT NULL,
    url                text        NOT NULL,
    http_status        integer,
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    readings_received  integer,
    inserted           integer,
    changed            integer,
    status             text        NOT NULL
        CHECK (status IN ('succeeded', 'failed')),
    error              text,
    landing_file       text,
    step_timings       jsonb,
    CONSTRAINT uq_ingest_runs_batch_id UNIQUE (batch_id)
);

COMMENT ON TABLE ops.ingest_runs IS
    'One row per pull (gate 0): URL, HTTP status, readings received, inserted, changed, step timings.';
