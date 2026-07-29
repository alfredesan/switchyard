-- 001_raw_landing.sql
-- Purpose: the "inbox" table. Every record pulled from OpenWeather, RSS feeds,
-- or the NL open-data API lands here first, completely unmodified. Nothing is
-- interpreted or judged yet — this is raw evidence, kept forever for replay
-- and debugging.

CREATE TABLE IF NOT EXISTS raw_landing (
    id              BIGSERIAL PRIMARY KEY,
    source          TEXT        NOT NULL,       -- 'openweather' | 'rss' | 'nl_open_data'
    source_ref      TEXT,                       -- source's own id/url/guid, if it has one
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload         JSONB       NOT NULL,        -- raw response, untouched
    ingestion_run_id TEXT,                       -- ties rows to a specific Airflow DAG run
    CONSTRAINT raw_landing_source_check
        CHECK (source IN ('openweather', 'rss', 'nl_open_data'))
);

CREATE INDEX IF NOT EXISTS idx_raw_landing_source ON raw_landing (source);
CREATE INDEX IF NOT EXISTS idx_raw_landing_fetched_at ON raw_landing (fetched_at);
