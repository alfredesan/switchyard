CREATE TABLE silver.quarantine (
    bronze_id           bigint      NOT NULL REFERENCES bronze.raw_records (id),
    metric              text        NOT NULL,
    gate                text        NOT NULL DEFAULT 'silver',
    source              text        NOT NULL,
    sensor_id           text,
    reading_ts          timestamptz,
    raw_value           text,
    parsed_value        numeric,
    reason_codes        text[]      NOT NULL,
    failed_rules        text[]      NOT NULL DEFAULT '{}',
    rules_version       integer     NOT NULL,
    last_rules_version  integer     NOT NULL,
    last_evaluated_at   timestamptz NOT NULL DEFAULT now(),
    batch_id            text        NOT NULL,
    status              text        NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'rejected', 'replayed', 'superseded')),
    first_seen_at       timestamptz NOT NULL DEFAULT now(),
    last_seen_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (bronze_id, metric)
);

CREATE INDEX ix_quarantine_pending
    ON silver.quarantine (source, metric, last_rules_version)
    WHERE status = 'pending';

COMMENT ON TABLE silver.quarantine IS
    'Failed values, unchanged, with reasons. Replayed when the rules version changes.';
