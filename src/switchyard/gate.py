"""Silver gate (gate 1; D12, D31, D32, D33): judge every new bronze value and route it.

Per value: split -> contract -> text repairs -> cast -> rejects -> numeric repairs
-> checks -> route. Passing values are upserted into silver.clean_values. Failing
values go unchanged into silver.quarantine with their reasons. The bookmark is the
last succeeded run's snapshot_bronze_id, moved in the same transaction as the writes.
Only counts are logged, never coordinates or reading contents.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import psycopg

from switchyard.contracts import Contract, MetricSpec, load_contract
from switchyard.db import connect
from switchyard.ingest import lookup
from switchyard.rules.engine import RuleSet, Step, load_rules, steps_for

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
# The files that decide what silver holds (D49: code_version).
CODE_FILES = ("gate.py", "contracts.py", "rules/engine.py")

# Strict number text. Decimal() alone also accepts " 12", "1_0", "nan" and "Infinity".
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")



# --- split + contract (pure, no database) ---


@dataclass(frozen=True)
class Item:
    """One value of one bronze reading, after the contract step."""

    bronze_id: int
    batch_id: str
    sensor_id: str | None
    reading_ts: datetime | None
    value_type: str
    metric: str
    raw: Any


def parse_ts(text: Any, contract: Contract) -> datetime | None:
    """The contract's timestamp format, as UTC. None if missing or in another format."""
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.strptime(text, contract.records.timestamp.format)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)






def split(
    rows: list[tuple], contract: Contract, stats: Counter, new_types: Counter
) -> list[Item]:
    """Bronze rows -> one item per mapped value. Indoor readings and ignored types are skipped."""
    items: list[Item] = []
    indoor_value = str(contract.indoor_filter.exclude_value)
    for bronze_id, batch_id, payload in rows:
        if str(lookup(payload, contract.sensor.indoor)) == indoor_value:
            stats["indoor_readings"] += 1
            continue
        sensor_id = lookup(payload, contract.sensor.id)
        reading_ts = parse_ts(
            lookup(payload, contract.records.timestamp.field), contract
        )
        values = lookup(payload, contract.values.path)
        if not isinstance(values, list):
            stats["readings_without_values"] += 1
            continue
        for entry in values:
            value_type = str(lookup(entry, contract.values.name_field))
            spec = contract.metrics.get(value_type)
            if spec is None:
                if value_type not in contract.ignored_value_types:
                    new_types[value_type] += 1
                continue
            items.append(
                Item(
                    bronze_id=bronze_id,
                    batch_id=batch_id,
                    sensor_id=None if sensor_id is None else str(sensor_id),
                    reading_ts=reading_ts,
                    value_type=value_type,
                    metric=spec.name,
                    raw=lookup(entry, contract.values.value_field),
                )
            )
    return items


def rounded_coordinate(raw: Any, limit: int) -> Decimal | None:
    """A coordinate rounded to 2 decimals (about 1 km, D40), or None if unusable."""
    if raw is None:
        return None
    number = to_number(str(raw))
    if number is None or not -limit <= number <= limit:
        return None
    return number.quantize(Decimal("0.01"), ROUND_HALF_UP)


def sensor_rows(rows: list[tuple], contract: Contract) -> list[dict]:
    """One silver.sensors row per outdoor sensor. Type and place from its newest reading."""
    indoor_value = str(contract.indoor_filter.exclude_value)
    sensors: dict[str, dict] = {}
    newest: dict[str, tuple] = {}
    for bronze_id, _batch_id, payload in rows:
        if str(lookup(payload, contract.sensor.indoor)) == indoor_value:
            continue
        sensor_id = lookup(payload, contract.sensor.id)
        reading_ts = parse_ts(
            lookup(payload, contract.records.timestamp.field), contract
        )
        if sensor_id is None or reading_ts is None:
            continue
        sensor_id = str(sensor_id)
        row = sensors.get(sensor_id)
        if row is None:
            row = sensors[sensor_id] = {
                "source": contract.source,
                "sensor_id": sensor_id,
                "first_seen_at": reading_ts,
                "last_seen_at": reading_ts,
            }
        row["first_seen_at"] = min(row["first_seen_at"], reading_ts)
        row["last_seen_at"] = max(row["last_seen_at"], reading_ts)

        # newest reading wins; ties go to the highest bronze id
        rank = (reading_ts, bronze_id)
        if sensor_id in newest and newest[sensor_id] > rank:
            continue
        newest[sensor_id] = rank
        sensor_type = lookup(payload, contract.sensor.type)
        row["sensor_type"] = None if sensor_type is None else str(sensor_type)
        row["lat_rounded"] = rounded_coordinate(
            lookup(payload, contract.sensor.latitude), 90
        )
        row["lon_rounded"] = rounded_coordinate(
            lookup(payload, contract.sensor.longitude), 180
        )
    return list(sensors.values())





def latest_per_key(items: list[Item], stats: Counter) -> list[Item]:
    """Latest wins (D30, D48): per silver key keep only the value from the highest bronze id."""
    latest: dict[tuple, Item] = {}
    keyless: list[Item] = []
    for item in items:
        if item.sensor_id is None or item.reading_ts is None:
            keyless.append(item)
            continue
        key = (item.sensor_id, item.reading_ts, item.metric)
        if key in latest:
            stats["twins_dropped"] += 1
            if latest[key].bronze_id > item.bronze_id:
                continue
        latest[key] = item
    return keyless + list(latest.values())


def replay_items(pending: list[tuple], contract: Contract) -> list[Item]:
    """Pending quarantine rows -> items to judge again, only for their own metric."""
    readings: dict[int, tuple] = {}
    wanted: set[tuple] = set()
    for bronze_id, metric, batch_id, payload in pending:
        readings[bronze_id] = (bronze_id, batch_id, payload)
        wanted.add((bronze_id, metric))
    # throwaway counters: indoor and new-type counts belong to new rows only
    items = split(list(readings.values()), contract, Counter(), Counter())
    return [item for item in items if (item.bronze_id, item.metric) in wanted]


# --- evaluate one value (pure, no database) ---


@dataclass
class Outcome:
    route: str  # clean | quarantine | rejected | null
    value: Decimal | None = None
    reason_codes: list[str] = field(default_factory=list)
    failed_rules: list[str] = field(default_factory=list)
    applied_rules: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def to_number(text: str) -> Decimal | None:
    """A Decimal, or None if the text is not a plain finite number."""
    if not NUMBER.fullmatch(text):
        return None
    return Decimal(text)



def evaluate(
    item: Item, spec: MetricSpec, steps: dict[str, list[Step]], null_spellings: set[str]
) -> Outcome:
    # contract: the key must be complete (D32, D45)
    if item.sensor_id is None or item.reading_ts is None:
        return Outcome("quarantine", reason_codes=["missing_key"])

    applied: list[str] = []

    # contract: null spellings mean "no value"
    text = None if item.raw is None else str(item.raw)
    if text in null_spellings:
        text = None

    # text repairs
    if text is not None:
        for step in steps["text_repair"]:
            repaired = step.func(text, step.params)
            if repaired != text:
                applied.append(step.name)
                text = repaired

    # cast, then the contract's unit scale (rules are written in silver units)
    value = None
    if text is not None:
        value = to_number(text)
        if value is None:
            return Outcome(
                "quarantine", reason_codes=["not_a_number"], applied_rules=applied
            )
        if spec.scale is not None:
            value = value * spec.scale






    # rejects: never repair garbage
    if value is not None:
        for step in steps["reject"]:
            if step.func(value, step.params):
                return Outcome(
                    "rejected",
                    value,
                    reason_codes=[step.type],
                    failed_rules=[step.name],
                    applied_rules=applied,
                )

    # numeric repairs
    for step in steps["numeric_repair"]:
        if value is None:
            break
        repaired = step.func(value, step.params)
        if repaired != value:
            applied.append(step.name)
            value = repaired

    # checks: error -> quarantine, warn -> silver with a warning
    codes: list[str] = []
    failed: list[str] = []
    warnings: list[str] = []
    for step in steps["check"]:
        if step.func(value, step.params):
            continue
        if step.severity == "error":
            codes.append(step.type)
            failed.append(step.name)
        else:
            warnings.append(step.name)

    if failed:
        return Outcome("quarantine", value, codes, failed, applied, warnings)
    if value is None:
        return Outcome("null", applied_rules=applied)
    return Outcome("clean", value, [], [], applied, warnings)




# --- the run (database) ---


LOCK = "SELECT pg_try_advisory_lock(hashtext('switchyard.gate'))"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('switchyard.gate'))"

START_RUN = """
INSERT INTO ops.gate_runs (rules_version, code_version)
VALUES (%s, %s)
RETURNING id
"""

BOOKMARK = """
SELECT snapshot_bronze_id FROM ops.gate_runs
WHERE status = 'succeeded'
ORDER BY id DESC
LIMIT 1
"""

SNAPSHOT = "SELECT coalesce(max(id), 0) FROM bronze.raw_records"

NEW_ROWS = """
SELECT id, batch_id, payload FROM bronze.raw_records
WHERE source = %s AND id > %s AND id <= %s
ORDER BY id
"""

PENDING = """
SELECT q.bronze_id, q.metric, b.batch_id, b.payload
FROM silver.quarantine q
JOIN bronze.raw_records b ON b.id = q.bronze_id
WHERE q.source = %s AND q.status = 'pending' AND q.last_rules_version <> %s
ORDER BY q.bronze_id, q.metric
"""

# Replay: a value that now passes is marked replayed; its old reasons stay as history.
REPLAY_PASSED = """
UPDATE silver.quarantine SET
    status             = 'replayed',
    last_rules_version = %(rules_version)s,
    last_evaluated_at  = now()
WHERE bronze_id = %(bronze_id)s AND metric = %(metric)s
"""

# Replay: a value that still fails gets its new reasons. last_seen_at stays: not seen again.
REPLAY_FAILED = """
UPDATE silver.quarantine SET
    parsed_value       = %(parsed_value)s,
    reason_codes       = %(reason_codes)s::text[],
    failed_rules       = %(failed_rules)s::text[],
    last_rules_version = %(rules_version)s,
    last_evaluated_at  = now(),
    status             = %(status)s
WHERE bronze_id = %(bronze_id)s AND metric = %(metric)s
"""

EMPTY_SILVER = "TRUNCATE silver.clean_values, silver.quarantine, silver.sensors"

# Deploy (D35, D58): an approved proposal whose rule is in the rules this run uses.
# Only `approved` moves, so a rule merged without Accept in the review app stays visible.
MARK_DEPLOYED = """
UPDATE ops.rule_proposals SET
    status                 = 'deployed',
    deployed_rules_version = %(rules_version)s,
    updated_at             = now()
WHERE id = ANY(%(ids)s) AND status = 'approved'
"""


UPSERT_SENSORS = """
INSERT INTO silver.sensors
    (source, sensor_id, sensor_type, lat_rounded, lon_rounded,
     first_seen_at, last_seen_at)
VALUES
    (%(source)s, %(sensor_id)s, %(sensor_type)s, %(lat_rounded)s, %(lon_rounded)s,
     %(first_seen_at)s, %(last_seen_at)s)
ON CONFLICT (source, sensor_id) DO UPDATE SET
    sensor_type   = CASE WHEN EXCLUDED.last_seen_at >= silver.sensors.last_seen_at
                         THEN EXCLUDED.sensor_type ELSE silver.sensors.sensor_type END,
    lat_rounded   = CASE WHEN EXCLUDED.last_seen_at >= silver.sensors.last_seen_at
                         THEN EXCLUDED.lat_rounded ELSE silver.sensors.lat_rounded END,
    lon_rounded   = CASE WHEN EXCLUDED.last_seen_at >= silver.sensors.last_seen_at
                         THEN EXCLUDED.lon_rounded ELSE silver.sensors.lon_rounded END,
    first_seen_at = LEAST(silver.sensors.first_seen_at, EXCLUDED.first_seen_at),
    last_seen_at  = GREATEST(silver.sensors.last_seen_at, EXCLUDED.last_seen_at)
"""

UPSERT_CLEAN = """
INSERT INTO silver.clean_values
    (source, sensor_id, reading_ts, metric, value, bronze_id,
     rules_version, applied_rules, warnings)
VALUES
    (%(source)s, %(sensor_id)s, %(reading_ts)s, %(metric)s, %(value)s, %(bronze_id)s,
     %(rules_version)s, %(applied_rules)s::text[], %(warnings)s::text[])
ON CONFLICT (source, sensor_id, reading_ts, metric) DO UPDATE SET
    value         = EXCLUDED.value,
    bronze_id     = EXCLUDED.bronze_id,
    rules_version = EXCLUDED.rules_version,
    applied_rules = EXCLUDED.applied_rules,
    warnings      = EXCLUDED.warnings,
    validated_at  = now()
WHERE silver.clean_values.bronze_id <= EXCLUDED.bronze_id
"""

UPSERT_QUARANTINE = """
INSERT INTO silver.quarantine
    (bronze_id, metric, source, sensor_id, reading_ts, raw_value, parsed_value,
     reason_codes, failed_rules, rules_version, last_rules_version, batch_id, status)
VALUES
    (%(bronze_id)s, %(metric)s, %(source)s, %(sensor_id)s, %(reading_ts)s, %(raw_value)s,
     %(parsed_value)s, %(reason_codes)s::text[], %(failed_rules)s::text[],
     %(rules_version)s, %(rules_version)s, %(batch_id)s, %(status)s)
ON CONFLICT (bronze_id, metric) DO UPDATE SET
    parsed_value       = EXCLUDED.parsed_value,
    reason_codes       = EXCLUDED.reason_codes,
    failed_rules       = EXCLUDED.failed_rules,
    last_rules_version = EXCLUDED.last_rules_version,
    last_evaluated_at  = now(),
    last_seen_at       = now(),
    status             = EXCLUDED.status
"""



FINISH_RUN = """
UPDATE ops.gate_runs SET
    status             = %(status)s,
    finished_at        = clock_timestamp(),
    snapshot_bronze_id = %(snapshot)s,
    values_checked     = %(checked)s,
    clean              = %(clean)s,
    warned             = %(warned)s,
    quarantined        = %(quarantined)s,
    replayed           = %(replayed)s
WHERE id = %(run_id)s
"""


@dataclass(frozen=True)
class GateResult:
    run_id: int
    bookmark: int
    snapshot: int
    rows: int
    counts: Counter
    new_types: Counter




def code_version() -> str:
    """Short SHA-256 of the files that decide silver: silver = f(bronze, rules, code)."""
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update((PACKAGE_DIR / name).read_bytes())
    return digest.hexdigest()[:12]


def _finish(
    conn: psycopg.Connection,
    run_id: int,
    status: str,
    snapshot: int | None,
    counts: Counter,
) -> None:
    conn.execute(
        FINISH_RUN,
        {
            "run_id": run_id,
            "status": status,
            "snapshot": snapshot,
            "checked": counts["values_checked"],
            "clean": counts["clean"],
            "warned": counts["warned"],
            "quarantined": counts["quarantined"] + counts["rejected"],
            "replayed": counts["replay_checked"],
        },
    )




def _clean_row(item: Item, outcome: Outcome, contract: Contract, version: int) -> dict:
    return {
        "source": contract.source,
        "sensor_id": item.sensor_id,
        "reading_ts": item.reading_ts,
        "metric": item.metric,
        "value": outcome.value,
        "bronze_id": item.bronze_id,
        "rules_version": version,
        "applied_rules": outcome.applied_rules,
        "warnings": outcome.warnings,
    }


def _quarantine_row(
    item: Item, outcome: Outcome, contract: Contract, version: int
) -> dict:
    return {
        "bronze_id": item.bronze_id,
        "metric": item.metric,
        "source": contract.source,
        "sensor_id": item.sensor_id,
        "reading_ts": item.reading_ts,
        "raw_value": None if item.raw is None else str(item.raw),
        "parsed_value": outcome.value,
        "reason_codes": outcome.reason_codes,
        "failed_rules": outcome.failed_rules,
        "rules_version": version,
        "batch_id": item.batch_id,
        "status": "rejected" if outcome.route == "rejected" else "pending",
    }



def plans_for(contract: Contract, ruleset: RuleSet) -> dict[str, dict]:
    """The rule steps per metric for this source."""
    return {
        spec.name: steps_for(ruleset, contract.source, spec.name)
        for spec in contract.metrics.values()
    }


def proposal_ids(ruleset: RuleSet) -> list[int]:
    """The proposal ids carried by the running rules: Python adds them on Accept (D54)."""
    ids = (rule.proposal_id for rule in ruleset.rules)
    return sorted(found for found in ids if found is not None)


def route_replay(
    items: list[Item], contract: Contract, ruleset: RuleSet, counts: Counter
) -> tuple[list[dict], list[dict], list[dict]]:
    """Judge pending values again. Returns silver rows, passed rows, failed rows."""
    plans = plans_for(contract, ruleset)
    null_spellings = set(contract.null_spellings)
    version = ruleset.version
    clean_rows: list[dict] = []
    passed_rows: list[dict] = []
    failed_rows: list[dict] = []
    for item in items:
        spec = contract.metrics[item.value_type]
        outcome = evaluate(item, spec, plans[item.metric], null_spellings)
        counts["replay_checked"] += 1
        if outcome.route in ("clean", "null"):
            counts["replay_passed"] += 1
            key = {"bronze_id": item.bronze_id, "metric": item.metric}
            passed_rows.append({**key, "rules_version": version})
            if outcome.route == "clean":
                clean_rows.append(_clean_row(item, outcome, contract, version))
        else:
            rejected = outcome.route == "rejected"
            counts["replay_rejected" if rejected else "replay_still_pending"] += 1
            failed_rows.append(_quarantine_row(item, outcome, contract, version))
    return clean_rows, passed_rows, failed_rows




def _route_all(
    items: list[Item], contract: Contract, ruleset: RuleSet, counts: Counter
) -> tuple[list[dict], list[dict]]:
    """Evaluate every item. Returns the parameter rows for the two upserts."""
    plans = plans_for(contract, ruleset)
    null_spellings = set(contract.null_spellings)
    clean_rows: list[dict] = []
    quarantine_rows: list[dict] = []
    for item in items:
        spec = contract.metrics[item.value_type]
        outcome = evaluate(item, spec, plans[item.metric], null_spellings)
        counts["values_checked"] += 1
        if outcome.route == "null":
            counts["nulls_skipped"] += 1
        elif outcome.route == "clean":
            counts["warned" if outcome.warnings else "clean"] += 1
            clean_rows.append(_clean_row(item, outcome, contract, ruleset.version))
        else:
            counts["rejected" if outcome.route == "rejected" else "quarantined"] += 1
            counts.update(f"reason:{code}" for code in outcome.reason_codes)
            row = _quarantine_row(item, outcome, contract, ruleset.version)
            quarantine_rows.append(row)
    return clean_rows, quarantine_rows





def _run(
    conn: psycopg.Connection, contract: Contract, ruleset: RuleSet, rebuild: bool
) -> GateResult:
    with conn.transaction():
        started = conn.execute(START_RUN, (ruleset.version, code_version()))
        run_id = started.fetchone()[0]
    try:
        found = conn.execute(BOOKMARK).fetchone()
        bookmark = found[0] if found and not rebuild else 0
        snapshot = conn.execute(SNAPSHOT).fetchone()[0]
        rows = conn.execute(NEW_ROWS, (contract.source, bookmark, snapshot)).fetchall()
        # replay first (D37): pending values last judged by another rules version
        pending = []
        if not rebuild:
            pending = conn.execute(PENDING, (contract.source, ruleset.version)).fetchall()

        counts: Counter = Counter()
        new_types: Counter = Counter()
        replay = replay_items(pending, contract)
        replay_clean, passed, failed = route_replay(replay, contract, ruleset, counts)
        sensors = sensor_rows(rows, contract)
        counts["sensors_seen"] = len(sensors)
        items = latest_per_key(split(rows, contract, counts, new_types), counts)
        clean_rows, quarantine_rows = _route_all(items, contract, ruleset, counts)


        writes = [
            (UPSERT_SENSORS, sensors),
            (UPSERT_CLEAN, replay_clean + clean_rows),
            (UPSERT_QUARANTINE, quarantine_rows),
            (REPLAY_PASSED, passed),
            (REPLAY_FAILED, failed),
        ]
        with conn.transaction():
            with conn.cursor() as cur:
                if rebuild:
                    cur.execute(EMPTY_SILVER)
                for sql, params in writes:
                    if params:
                        cur.executemany(sql, params)
                # Same transaction as the replay: a rule is deployed exactly when the
                # waiting values have been judged by it.
                ids = proposal_ids(ruleset)
                if ids:
                    marks = {"rules_version": ruleset.version, "ids": ids}
                    cur.execute(MARK_DEPLOYED, marks)
                    counts["deployed"] = cur.rowcount
            _finish(conn, run_id, "succeeded", snapshot, counts)
    except Exception:
        with conn.transaction():
            _finish(conn, run_id, "failed", None, Counter())
        raise

    if new_types:
        log.warning("new value types from the source (alert): %s", dict(new_types))
    return GateResult(run_id, bookmark, snapshot, len(rows), counts, new_types)


def run_gate(
    conn: psycopg.Connection,
    contract: Contract,
    ruleset: RuleSet,
    rebuild: bool = False,
) -> GateResult:
    """One run at a time (D31). rebuild=True empties silver and judges all of bronze (D37)."""
    if not conn.execute(LOCK).fetchone()[0]:
        raise RuntimeError("another gate run is active")
    try:
        return _run(conn, contract, ruleset, rebuild)
    finally:
        conn.execute(UNLOCK)




# --- the command ---


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the silver gate once.")
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="empty silver and judge all of bronze again (D37)",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    contract = load_contract("sensor_community_climate")
    ruleset = load_rules()
    with connect() as conn:
        result = run_gate(conn, contract, ruleset, rebuild=args.rebuild)
    mode = "rebuild" if args.rebuild else "normal"
    print(
        f"run_id:   {result.run_id}  "
        f"(rules v{ruleset.version}, code {code_version()}, {mode})"
    )
    print(
        f"bronze:   id {result.bookmark} -> {result.snapshot}, {result.rows} rows read"
    )
    for name, count in sorted(result.counts.items()):
        print(f"{name + ':':24}{count}")





if __name__ == "__main__":
    main()
