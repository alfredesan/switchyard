CREATE TABLE ops.gate_runs (
    id                  bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at          timestamptz NOT NULL DEFAULT now(),
    finished_at         timestamptz,
    status              text        NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'failed')),
    snapshot_bronze_id  bigint,
    rules_version       integer     NOT NULL,
    code_version        text        NOT NULL,
    values_checked      integer     NOT NULL DEFAULT 0,
    clean               integer     NOT NULL DEFAULT 0,
    warned              integer     NOT NULL DEFAULT 0,
    quarantined         integer     NOT NULL DEFAULT 0,
    replayed            integer     NOT NULL DEFAULT 0
);

CREATE INDEX ix_gate_runs_succeeded
    ON ops.gate_runs (id DESC)
    WHERE status = 'succeeded';

COMMENT ON TABLE ops.gate_runs IS
    'One row per silver gate run. The bookmark is snapshot_bronze_id of the latest succeeded run.';
