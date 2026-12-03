CREATE TABLE ops.issues (
    id                     bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source                 text        NOT NULL,
    metric                 text        NOT NULL,
    failed_rule            text        NOT NULL,
    sensor_type            text        NOT NULL,
    status                 text        NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'waiting', 'dismissed', 'resolved')),
    pending_count          integer     NOT NULL DEFAULT 0,
    profile                jsonb,
    first_seen_at          timestamptz,
    last_seen_at           timestamptz,
    state_at_last_answer   jsonb,
    last_answered_at       timestamptz,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_issues_group UNIQUE (source, metric, failed_rule, sensor_type)
);

COMMENT ON TABLE ops.issues IS
    'Pending quarantine values grouped by source + metric + failed rule + sensor type. New pending values reopen a resolved issue.';
