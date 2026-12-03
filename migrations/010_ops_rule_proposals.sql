CREATE TABLE ops.rule_proposals (
    id                      bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    issue_id                bigint      NOT NULL REFERENCES ops.issues (id),
    ai_call_id              bigint      NOT NULL REFERENCES ops.ai_calls (id),
    position                smallint    NOT NULL
        CHECK (position BETWEEN 1 AND 3),
    verdict                 text        NOT NULL
        CHECK (verdict IN ('TRANSFORM_RULE', 'THRESHOLD_ADJUST', 'REJECT_RULE', 'NEED_MORE_DATA')),
    proposal_type           text
        CHECK (proposal_type IN ('tier1_config', 'tier2_new_primitive')),
    proposal                jsonb       NOT NULL,
    rule_yaml               text,
    status                  text        NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed', 'trial_failed', 'approved', 'dismissed', 'deployed', 'superseded')),
    trial_results           jsonb,
    trial_rules_version     integer,
    trial_ran_at            timestamptz,
    deployed_rules_version  integer,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_rule_proposals_call_position UNIQUE (ai_call_id, position),
    CONSTRAINT ck_rule_proposals_type CHECK (verdict = 'NEED_MORE_DATA' OR proposal_type IS NOT NULL)
);

CREATE INDEX ix_rule_proposals_issue_status
    ON ops.rule_proposals (issue_id, status);

COMMENT ON TABLE ops.rule_proposals IS
    'Up to 3 proposals per AI answer, with trial results. Deployed when replay runs a rules version containing the proposal.';
