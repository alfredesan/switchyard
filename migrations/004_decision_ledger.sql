-- 004_decision_ledger.sql
-- Purpose: this is the heart of Switchyard's "show your work" design. Every
-- time an agent makes a judgment call (promote to curated, send to rejected,
-- flag for human review), it writes one row here first, describing the input
-- it saw, the decision it made, how confident it was, why, and what it cost.
-- This table is what makes the pipeline auditable and debuggable instead of
-- a black box.

CREATE TABLE IF NOT EXISTS decision_ledger (
    id              BIGSERIAL PRIMARY KEY,
    agent           TEXT        NOT NULL,        -- which agent/component made the call
    input_summary   TEXT        NOT NULL,        -- short human-readable summary of what was judged
    decision        TEXT        NOT NULL,        -- 'promote' | 'reject' | 'review'
    confidence      NUMERIC(4,3) NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    reasoning       TEXT        NOT NULL,        -- the agent's own explanation for the call
    model           TEXT        NOT NULL,        -- e.g. 'gpt-4o-mini'
    tokens_used     INTEGER     NOT NULL DEFAULT 0,
    cost_usd        NUMERIC(10,6) NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT decision_ledger_decision_check
        CHECK (decision IN ('promote', 'reject', 'review'))
);

CREATE INDEX IF NOT EXISTS idx_decision_ledger_agent ON decision_ledger (agent);
CREATE INDEX IF NOT EXISTS idx_decision_ledger_decision ON decision_ledger (decision);
CREATE INDEX IF NOT EXISTS idx_decision_ledger_created_at ON decision_ledger (created_at);

-- Now that decision_ledger exists, wire up the forward references left
-- pending in 002 and 003. Guarded so re-running this file is harmless.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'curated_decision_id_fkey'
    ) THEN
        ALTER TABLE curated
            ADD CONSTRAINT curated_decision_id_fkey
            FOREIGN KEY (decision_id) REFERENCES decision_ledger(id);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'rejected_decision_id_fkey'
    ) THEN
        ALTER TABLE rejected
            ADD CONSTRAINT rejected_decision_id_fkey
            FOREIGN KEY (decision_id) REFERENCES decision_ledger(id);
    END IF;
END $$;
