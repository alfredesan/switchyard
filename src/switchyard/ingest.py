"""Load one landing file into bronze.raw_records and log it in ops.ingest_runs (D28, D29).

Input is a saved landing file plus its contract: retries read the file, never the API.
Exact copies are dropped by the unique (source, record_hash) key. One transaction per pull.
Only counts are logged, never coordinates or reading contents.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from switchyard.contracts import Contract, load_contract
from switchyard.db import connect
from switchyard.extractors.sensor_community import (
    PullError,
    landing_root,
    pull,
    read_landing,
)
from switchyard.hashing import record_hash

log = logging.getLogger(__name__)

KEY_SEPARATOR = "|"

INSERT_BRONZE = """
WITH new_rows AS (
    INSERT INTO bronze.raw_records
        (source, batch_id, source_file, source_record_id, business_key, record_hash, payload)
    SELECT %(source)s, %(batch_id)s, %(source_file)s,
           r.source_record_id, r.business_key, r.record_hash, r.payload::jsonb
    FROM unnest(%(record_ids)s::text[], %(keys)s::text[], %(hashes)s::text[], %(payloads)s::text[])
         AS r(source_record_id, business_key, record_hash, payload)
    ON CONFLICT (source, record_hash) DO NOTHING
    RETURNING business_key
)
SELECT count(*) AS inserted,
       count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM bronze.raw_records AS old
           WHERE old.source = %(source)s AND old.business_key = n.business_key
       )) AS changed
FROM new_rows AS n
"""

UPSERT_RUN = """
INSERT INTO ops.ingest_runs
    (batch_id, source, url, http_status, finished_at, readings_received,
     inserted, changed, status, error, landing_file, step_timings)
VALUES
    (%(batch_id)s, %(source)s, %(url)s, %(http_status)s, clock_timestamp(), %(received)s,
     %(inserted)s, %(changed)s, %(status)s, %(error)s, %(landing_file)s, %(timings)s)
ON CONFLICT (batch_id) DO UPDATE SET
    http_status       = COALESCE(EXCLUDED.http_status, ops.ingest_runs.http_status),
    finished_at       = EXCLUDED.finished_at,
    readings_received = EXCLUDED.readings_received,
    inserted          = COALESCE(ops.ingest_runs.inserted, 0) + COALESCE(EXCLUDED.inserted, 0),
    changed           = COALESCE(ops.ingest_runs.changed, 0) + COALESCE(EXCLUDED.changed, 0),
    status            = EXCLUDED.status,
    error             = EXCLUDED.error,
    landing_file      = EXCLUDED.landing_file,
    step_timings      = COALESCE(ops.ingest_runs.step_timings, '{}'::jsonb) || EXCLUDED.step_timings
"""



@dataclass(frozen=True)
class IngestResult:
    batch_id: str
    status: str
    received: int
    inserted: int
    changed: int


def _ms_since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def lookup(record: dict[str, Any], path: str) -> Any:
    """Follow a dotted path such as sensor.id. None if any step is missing."""
    node: Any = record
    for key in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def batch_id_from_path(path: Path) -> str:
    """<timestamp>_<batch_id>.json -> <batch_id> (D28)."""
    _stamp, sep, batch_id = path.stem.partition("_")
    if not sep or not batch_id:
        raise ValueError(f"not a landing file name: {path.name}")
    return batch_id


def relative_to_landing(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(landing_root().resolve()))
    except ValueError:
        return str(path)



"""one bronze row per reading"""
def bronze_rows(readings: list[dict[str, Any]], contract: Contract) -> dict[str, list]:
    """Four parallel lists, one entry per reading, ready for unnest."""
    rows: dict[str, list] = {"record_ids": [], "keys": [], "hashes": [], "payloads": []}
    incomplete = 0
    for reading in readings:
        record_id = lookup(reading, contract.records.source_record_id)
        parts = [lookup(reading, path) for path in contract.records.business_key]
        if any(part is None for part in parts):
            incomplete += 1
        rows["record_ids"].append(None if record_id is None else str(record_id))
        rows["keys"].append(
            KEY_SEPARATOR.join("" if part is None else str(part) for part in parts)
        )
        rows["hashes"].append(
            record_hash(
                reading, contract.hash_exclude_fields, contract.sort_lists_before_hash
            )
        )
        rows["payloads"].append(
            json.dumps(reading, ensure_ascii=False, allow_nan=False)
        )
    if incomplete:
        log.warning("%d readings have a missing business key part", incomplete)
    return rows



"""the ingest itself"""

def _log_run(
    conn: psycopg.Connection,
    run: dict[str, Any],
    timings: dict[str, float],
    status: str,
    received: int | None,
    inserted: int | None = None,
    changed: int | None = None,
    error: str | None = None,
) -> None:
    """Upsert this pull's ops.ingest_runs row. A retry updates the same batch_id row."""
    values = {
        **run,
        "timings": Jsonb(timings),
        "status": status,
        "received": received,
        "inserted": inserted,
        "changed": changed,
        "error": error,
    }
    conn.execute(UPSERT_RUN, values)


def log_failed_pull(conn: psycopg.Connection, contract: Contract, exc: PullError) -> None:
    """Log a pull that never reached a landing file as a failed ops.ingest_runs row."""
    run = {
        "batch_id": exc.batch_id,
        "source": contract.source,
        "url": exc.url,
        "http_status": exc.http_status,
        "landing_file": None,
    }
    first_line = (str(exc).splitlines() or [""])[0]
    error = f"PullError: {first_line[:300]}"
    with conn.transaction():
        _log_run(conn, run, {}, "failed", None, error=error)
    log.warning("%s: pull failed, logged as failed", exc.batch_id)


def ingest(
    conn: psycopg.Connection,
    contract: Contract,
    landing_path: Path,
    *,
    http_status: int | None = None,
    pull_timings: dict[str, float] | None = None,
) -> IngestResult:
    landing_path = Path(landing_path)
    batch_id = batch_id_from_path(landing_path)
    source_file = relative_to_landing(landing_path)
    timings = dict(pull_timings or {})
    run = {
        "batch_id": batch_id,
        "source": contract.source,
        "url": contract.request_url(),
        "http_status": http_status,
        "landing_file": source_file,
    }

    received = None
    try:
        step = time.perf_counter()
        readings = read_landing(landing_path)
        timings["read_ms"] = _ms_since(step)
        received = len(readings)

        # Gate 0: an empty pull is a failed pull.
        if not readings:
            with conn.transaction():
                error = "pull returned 0 readings"
                _log_run(conn, run, timings, "failed", 0, error=error)
            log.warning("%s: 0 readings, marked failed", batch_id)
            return IngestResult(batch_id, "failed", 0, 0, 0)

        step = time.perf_counter()
        rows = bronze_rows(readings, contract)
        timings["hash_ms"] = _ms_since(step)

        with conn.transaction():
            step = time.perf_counter()
            inserted, changed = conn.execute(
                INSERT_BRONZE,
                {
                    **rows,
                    "source": contract.source,
                    "batch_id": batch_id,
                    "source_file": source_file,
                },
            ).fetchone()
            timings["insert_ms"] = _ms_since(step)
            _log_run(conn, run, timings, "succeeded", received, inserted, changed)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        with conn.transaction():
            _log_run(conn, run, timings, "failed", received, error=error)
        raise

    log.info(
        "%s: %d received, %d inserted, %d changed",
        batch_id,
        received,
        inserted,
        changed,
    )
    return IngestResult(batch_id, "succeeded", received, inserted, changed)



"""the command"""

def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    contract = load_contract("sensor_community_climate")
    with connect() as conn:
        if len(sys.argv) > 1:
            result = ingest(conn, contract, Path(sys.argv[1]))
        else:
            try:
                pulled = pull(contract)
            except PullError as exc:
                log_failed_pull(conn, contract, exc)
                raise
            result = ingest(
                conn,
                contract,
                pulled.landing_path,
                http_status=pulled.http_status,
                pull_timings=pulled.timings,
            )
    print(f"batch_id: {result.batch_id}")
    print(f"status:   {result.status}")
    print(f"received: {result.received}")
    print(f"inserted: {result.inserted}")
    print(f"changed:  {result.changed}")


if __name__ == "__main__":
    main()
