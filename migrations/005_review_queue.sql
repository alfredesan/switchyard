-- 005_review_queue.sql
-- Purpose: when an agent isn't confident enough to promote or reject on its
-- own (decision_ledger.decision = 'review'), the record waits here for the
-- Architect to look at it through the CLI review tool (D5). This is the
-- human-in-the-loop safety valve.

CREATE TABLE IF NOT EXISTS review_queue (
    id              BIGSERIAL PRIMARY KEY,
    raw_landing_id  BIGINT      NOT NULL REFERENCES raw_landing(id),
    decision_id     BIGINT      NOT NULL REFERENCES decision_ledger(id),
    status          TEXT        NOT NULL DEFAULT 'pending', -- 'pending' | 'approved' | 'denied'
    reviewed_by     TEXT,                        -- who resolved it (the Architect, for now)
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT review_queue_status_check
        CHECK (status IN ('pending', 'approved', 'denied'))
);

CREATE INDEX IF NOT EXISTS idx_review_queue_status ON review_queue (status);
