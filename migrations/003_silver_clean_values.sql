CREATE TABLE silver.clean_values (
    source         text        NOT NULL,
    sensor_id      text        NOT NULL,
    reading_ts     timestamptz NOT NULL,
    metric         text        NOT NULL,
    value          numeric     NOT NULL,
    bronze_id      bigint      NOT NULL REFERENCES bronze.raw_records (id),
    rules_version  integer     NOT NULL,
    applied_rules  text[]      NOT NULL DEFAULT '{}',
    warnings       text[]      NOT NULL DEFAULT '{}',
    validated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, sensor_id, reading_ts, metric)
);

COMMENT ON TABLE silver.clean_values IS
    'One row per validated value. Upsert on the key. Rebuildable from bronze + rules.yaml.';
