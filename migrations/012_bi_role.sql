-- Read-only reporting role for Power BI (D24, D40). Gold only: no grants on bronze, silver or ops.
-- The password is set outside migrations with `make bi-password`.
-- ALTER DEFAULT PRIVILEGES only covers tables later created by the user that runs
-- this migration, so dbt must connect as that same user for new gold tables to be readable.

DO $$ BEGIN CREATE ROLE switchyard_bi LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO switchyard_bi', current_database());
END $$;

GRANT USAGE ON SCHEMA gold TO switchyard_bi;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO switchyard_bi;
ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO switchyard_bi;
