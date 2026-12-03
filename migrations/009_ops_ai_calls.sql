CREATE TABLE ops.ai_calls (
    id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    issue_id        bigint      NOT NULL REFERENCES ops.issues (id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    trigger         text        NOT NULL
        CHECK (trigger IN ('auto', 'manual', 'rules_change')),
    outcome         text        NOT NULL
        CHECK (outcome IN ('answered', 'invalid_answer', 'api_error', 'skipped')),
    skip_reason     text
        CHECK (skip_reason IN ('proposal_open', 'dismissed_unchanged', 'same_fingerprint', 'budget')),
    fingerprint     char(64),
    model           text,
    prompt_version  text,
    rules_version   integer,
    request         jsonb,
    response        jsonb,
    input_tokens    integer,
    output_tokens   integer,
    cost_usd        numeric,
    latency_ms      integer,
    error           text,
    CONSTRAINT ck_ai_calls_skip_reason
        CHECK ((outcome = 'skipped') = (skip_reason IS NOT NULL))
);

CREATE INDEX ix_ai_calls_fingerprint
    ON ops.ai_calls (fingerprint);

CREATE INDEX ix_ai_calls_created_at
    ON ops.ai_calls (created_at);

COMMENT ON TABLE ops.ai_calls IS
    'Every Claude call and every logged skip, per issue. skip_reason is set if and only if outcome = skipped.';
