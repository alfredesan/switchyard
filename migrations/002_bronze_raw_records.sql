CREATE TABLE bronze.raw_records (
    id                bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source            text        NOT NULL,
    batch_id          text        NOT NULL,
    source_file       text        NOT NULL,
    ingested_at       timestamptz NOT NULL DEFAULT now(),
    source_record_id  text,
    business_key      text        NOT NULL,
    record_hash       char(64)    NOT NULL,
    payload           jsonb       NOT NULL,
    CONSTRAINT uq_raw_records_source_hash UNIQUE (source, record_hash)
);

CREATE INDEX ix_raw_records_business_key
    ON bronze.raw_records (source, business_key, id);

COMMENT ON TABLE bronze.raw_records IS
    'One row per reading, as delivered. Insert only. Unique on (source, record_hash).';
