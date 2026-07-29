-- 002_curated.sql
-- Purpose: the "accepted" table. Records that an agent decided are clean,
-- trustworthy, and worth keeping long-term end up here, in a normalized
-- shape rather than raw JSON. Every row traces back to the raw_landing row
-- and decision_ledger entry that produced it.

CREATE TABLE IF NOT EXISTS curated (
    id              BIGSERIAL PRIMARY KEY,
    raw_landing_id  BIGINT      NOT NULL REFERENCES raw_landing(id),
    decision_id     BIGINT,                      -- FK to decision_ledger, added after that table exists
    source          TEXT        NOT NULL,
    record_type     TEXT        NOT NULL,        -- e.g. 'weather_reading', 'news_item', 'dataset_row'
    data            JSONB       NOT NULL,         -- normalized/cleaned representation
    promoted_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_curated_source ON curated (source);
CREATE INDEX IF NOT EXISTS idx_curated_record_type ON curated (record_type);
