-- 003_rejected.sql
-- Purpose: the "discard pile," but nothing is ever silently thrown away.
-- If an agent decides a record is malformed, untrustworthy, or out of scope,
-- it lands here with the reason attached, so you can audit judgment calls
-- later without re-running the pipeline.

CREATE TABLE IF NOT EXISTS rejected (
    id              BIGSERIAL PRIMARY KEY,
    raw_landing_id  BIGINT      NOT NULL REFERENCES raw_landing(id),
    decision_id     BIGINT,                      -- FK to decision_ledger, added after that table exists
    source          TEXT        NOT NULL,
    reason          TEXT        NOT NULL,         -- short machine/human-readable rejection reason
    rejected_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_rejected_source ON rejected (source);
