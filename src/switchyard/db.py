"""Connection to the Switchyard database from the SWITCHYARD_DB_* environment variables."""

from __future__ import annotations

import os

import psycopg

ENV_VARS = {
    "host": "SWITCHYARD_DB_HOST",
    "port": "SWITCHYARD_DB_PORT",
    "dbname": "SWITCHYARD_DB_NAME",
    "user": "SWITCHYARD_DB_USER",
    "password": "SWITCHYARD_DB_PASSWORD",
}


def connect() -> psycopg.Connection:
    """autocommit=True, so each conn.transaction() block is one real transaction."""
    missing = [name for name in ENV_VARS.values() if not os.environ.get(name)]
    if missing:
        raise RuntimeError("missing environment variables: " + ", ".join(missing))
    params = {key: os.environ[name] for key, name in ENV_VARS.items()}
    return psycopg.connect(**params, connect_timeout=10, autocommit=True)
