#!/usr/bin/env python3
"""
Switchyard migration runner.

What it does:
    1. Connects to the Postgres DB using env vars (loaded from .env if present).
    2. Ensures a `schema_migrations` bookkeeping table exists.
    3. Looks at migrations/*.sql, sorted by filename (hence the 001_, 002_
       numeric prefixes — that's what "in order" means here, not the date).
    4. Skips any file whose name is already recorded in schema_migrations.
    5. Applies the rest, in order, each inside its own transaction.

Why it's safe to run twice:
    Every file's filename is recorded in schema_migrations the moment it
    successfully applies. On a second run, the runner sees the filename
    already there and skips it — so re-running never re-executes a
    migration. This is the same pattern tools like Flyway/Alembic use,
    just written by hand so nothing is hidden from you.
"""

import os
import sys
import pathlib
import psycopg2

MIGRATIONS_DIR = pathlib.Path(__file__).parent.parent / "migrations"


def load_dotenv(path=".env"):
    """Minimal .env loader — no external dependency needed for this."""
    env_path = pathlib.Path(path)
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def get_connection():
    load_dotenv()
    return psycopg2.connect(
        host=os.environ.get("SWITCHYARD_DB_HOST", "localhost"),
        port=os.environ.get("SWITCHYARD_DB_PORT", "5432"),
        dbname=os.environ.get("SWITCHYARD_DB_NAME", "switchyard_dev"),
        user=os.environ.get("SWITCHYARD_DB_USER", "switchyard"),
        password=os.environ.get("SWITCHYARD_DB_PASSWORD", ""),
    )


def ensure_migrations_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename    TEXT PRIMARY KEY,
                applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
    conn.commit()


def already_applied(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM schema_migrations;")
        return {row[0] for row in cur.fetchall()}


def apply_migration(conn, filepath: pathlib.Path):
    sql = filepath.read_text()
    with conn.cursor() as cur:
        cur.execute(sql)
        cur.execute(
            "INSERT INTO schema_migrations (filename) VALUES (%s);",
            (filepath.name,),
        )
    conn.commit()


def main():
    conn = get_connection()
    try:
        ensure_migrations_table(conn)
        applied = already_applied(conn)

        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        if not files:
            print(f"No migration files found in {MIGRATIONS_DIR}")
            return

        ran = 0
        for f in files:
            if f.name in applied:
                print(f"SKIP  {f.name} (already applied)")
                continue
            print(f"APPLY {f.name} ...", end=" ")
            try:
                apply_migration(conn, f)
                print("OK")
                ran += 1
            except Exception as e:
                conn.rollback()
                print("FAILED")
                print(f"  -> {e}", file=sys.stderr)
                sys.exit(1)

        print(f"\nDone. {ran} migration(s) applied, {len(files) - ran} already up to date.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
