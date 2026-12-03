CREATE TABLE silver.sensors (
    source         text        NOT NULL,
    sensor_id      text        NOT NULL,
    sensor_type    text,
    lat_rounded    numeric(5,2),
    lon_rounded    numeric(5,2),
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, sensor_id)
);

COMMENT ON TABLE silver.sensors IS
    'Sensor reference. Coordinates rounded to 2 decimals (about 1 km). Raw coordinates stay in bronze only.';
