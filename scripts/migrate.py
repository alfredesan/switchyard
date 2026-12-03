"""Apply migrations/*.sql to the Switchyard database in filename order.

Each file runs in its own transaction and is recorded in ops.schema_migrations
with its sha256. Applied files are skipped. If an applied file has changed,
the run stops before applying anything.
"""

import hashlib
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
ENV_VARS = {
    "host": "SWITCHYARD_DB_HOST",
    "port": "SWITCHYARD_DB_PORT",
    "dbname": "SWITCHYARD_DB_NAME",
    "user": "SWITCHYARD_DB_USER",
    "password": "SWITCHYARD_DB_PASSWORD",
}

CREATE_LEDGER = """
CREATE SCHEMA IF NOT EXISTS ops;
CREATE TABLE IF NOT EXISTS ops.schema_migrations (
    filename   text        PRIMARY KEY,
    sha256     char(64)    NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
"""


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def conn_params() -> dict[str, str]:
    missing = [name for name in ENV_VARS.values() if not os.environ.get(name)]
    if missing:
        fail("missing environment variables: " + ", ".join(missing))
    return {key: os.environ[name] for key, name in ENV_VARS.items()}


def main() -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"), key=lambda p: p.name)
    contents = {f.name: f.read_bytes() for f in files}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}

    # autocommit=True so each conn.transaction() below is a real transaction, not a savepoint.
    with psycopg.connect(**conn_params(), connect_timeout=10, autocommit=True) as conn:
        with conn.transaction():
            conn.execute(CREATE_LEDGER)
        applied = dict(
            conn.execute(
                "SELECT filename, sha256 FROM ops.schema_migrations"
            ).fetchall()
        )

        for name, recorded in sorted(applied.items()):
            if name in hashes and hashes[name] != recorded:
                fail(
                    f"{name} changed after it was applied "
                    f"(recorded sha256 {recorded}, file sha256 {hashes[name]}). "
                    "Applied migrations are never edited: revert the file and add a new migration."
                )

        applied_count = 0
        skipped_count = 0
        for name, data in contents.items():
            if name in applied:
                print(f"SKIP    {name}")
                skipped_count += 1
                continue
            try:
                with conn.transaction():
                    conn.execute(data.decode("utf-8"))
                    conn.execute(
                        "INSERT INTO ops.schema_migrations (filename, sha256) VALUES (%s, %s)",
                        (name, hashes[name]),
                    )
            except psycopg.Error as exc:
                fail(f"{name} failed and was rolled back: {exc}")
            print(f"APPLIED {name}")
            applied_count += 1

    print(
        f"Done: {applied_count} applied, {skipped_count} skipped, {len(contents)} total."
    )


if __name__ == "__main__":
    main()
