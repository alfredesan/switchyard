CREATE TABLE ops.decision_log (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decided_at     timestamptz NOT NULL DEFAULT now(),
    actor          text        NOT NULL,
    action         text        NOT NULL,
    issue_id       bigint      REFERENCES ops.issues (id),
    proposal_id    bigint      REFERENCES ops.rule_proposals (id),
    rules_version  integer,
    reason         text,
    details        jsonb
);

CREATE FUNCTION ops.decision_log_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ops.decision_log is append-only';
END;
$$;

CREATE TRIGGER trg_decision_log_no_update_delete
    BEFORE UPDATE OR DELETE ON ops.decision_log
    FOR EACH ROW EXECUTE FUNCTION ops.decision_log_append_only();

CREATE TRIGGER trg_decision_log_no_truncate
    BEFORE TRUNCATE ON ops.decision_log
    FOR EACH STATEMENT EXECUTE FUNCTION ops.decision_log_append_only();

COMMENT ON TABLE ops.decision_log IS
    'Every human decision. Append-only: UPDATE, DELETE and TRUNCATE are blocked by trigger.';
