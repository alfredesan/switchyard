"""Issues (D34, D36, D53): group pending quarantine values and profile each group.

One issue per source + metric + failed rule + sensor type. Every pending value belongs to
exactly one issue. The profile holds counts, the top raw values, exact min / median / max,
the share that would pass after a unit factor (judged by the gate's own evaluate), and the
gate run it was built from. Never sensor ids, coordinates, hashes or bronze ids.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from switchyard.contracts import Contract, load_contract
from switchyard.db import connect
from switchyard.gate import Item, evaluate, plans_for, to_number
from switchyard.ingest import lookup
from switchyard.rules.engine import RuleSet, load_rules

log = logging.getLogger(__name__)

UNKNOWN_TYPE = "unknown"
TOP_VALUES = 10
# Unit factors tried on the raw value before the gate judges it again (D53).
FACTORS = {
    "/10": Decimal("0.1"),
    "/100": Decimal("0.01"),
    "x10": Decimal(10),
    "x100": Decimal(100),
}
SHARE_PLACES = Decimal("0.0001")


# --- group and profile (pure, no database) ---


@dataclass(frozen=True)
class Stamp:
    """The gate run a profile was built from."""

    gate_run_id: int
    snapshot_bronze_id: int
    rules_version: int


@dataclass(frozen=True)
class Pending:
    """One pending quarantine value, with its reading's own sensor type."""

    source: str
    metric: str
    value_type: str
    sensor_id: str | None
    sensor_type: str
    reading_ts: datetime | None
    raw_value: str | None
    parsed_value: Decimal | None
    reason_codes: tuple[str, ...]
    failed_rules: tuple[str, ...]
    batch_id: str

    @property
    def failed_rule(self) -> str:
        """Failed rule names joined with '+'; with none, the reason codes (not_a_number)."""
        return "+".join(self.failed_rules or self.reason_codes)

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.source, self.metric, self.failed_rule, self.sensor_type)


def pending_values(rows: list[tuple], contract: Contract) -> list[Pending]:
    """Quarantine rows joined to their bronze payload -> Pending values."""
    value_types = {spec.name: name for name, spec in contract.metrics.items()}
    values: list[Pending] = []
    for (
        source,
        metric,
        sensor_id,
        reading_ts,
        raw_value,
        parsed_value,
        reason_codes,
        failed_rules,
        batch_id,
        payload,
    ) in rows:
        sensor_type = lookup(payload, contract.sensor.type)
        values.append(
            Pending(
                source=source,
                metric=metric,
                value_type=value_types[metric],
                sensor_id=sensor_id,
                sensor_type=UNKNOWN_TYPE if sensor_type is None else str(sensor_type),
                reading_ts=reading_ts,
                raw_value=raw_value,
                parsed_value=parsed_value,
                reason_codes=tuple(reason_codes or ()),
                failed_rules=tuple(failed_rules or ()),
                batch_id=batch_id,
            )
        )
    return values


def group(values: list[Pending]) -> dict[tuple, list[Pending]]:
    """Group key -> its values. Each value lands in exactly one group."""
    groups: dict[tuple, list[Pending]] = defaultdict(list)
    for value in values:
        groups[value.key].append(value)
    return dict(groups)


def _text(number: Decimal) -> str:
    """Exact decimal text, never scientific notation."""
    return format(number, "f")


def top_values(values: list[Pending]) -> list[dict]:
    """Up to 10 raw values, most frequent first, ties by raw value (null first)."""
    counts = Counter(value.raw_value for value in values)
    ordered = sorted(
        counts.items(), key=lambda kv: (-kv[1], kv[0] is not None, kv[0] or "")
    )
    return [{"raw_value": raw, "count": count} for raw, count in ordered[:TOP_VALUES]]


def spread(values: list[Pending]) -> dict[str, str | None]:
    """min / median / max of the non-null parsed values, as exact text."""
    numbers = sorted(
        (v.parsed_value for v in values if v.parsed_value is not None),
        key=lambda number: (number, _text(number)),
    )
    if not numbers:
        return {"min": None, "median": None, "max": None}
    middle = len(numbers) // 2
    if len(numbers) % 2:
        median = numbers[middle]
    else:
        median = (numbers[middle - 1] + numbers[middle]) / 2
    return {
        "min": _text(numbers[0]),
        "median": _text(median),
        "max": _text(numbers[-1]),
    }


def pass_shares(
    values: list[Pending], contract: Contract, ruleset: RuleSet
) -> dict[str, str | None]:
    """Per factor: the share of numeric raw values the gate would route clean."""
    numeric: list[tuple[Pending, Decimal]] = []
    for value in values:
        number = None if value.raw_value is None else to_number(value.raw_value)
        if number is not None:
            numeric.append((value, number))
    if not numeric:
        return {name: None for name in FACTORS}

    plans = plans_for(contract, ruleset)
    null_spellings = set(contract.null_spellings)
    shares: dict[str, str | None] = {}
    for name, factor in FACTORS.items():
        passed = 0
        for value, number in numeric:
            item = Item(
                bronze_id=0,
                batch_id=value.batch_id,
                sensor_id=value.sensor_id,
                reading_ts=value.reading_ts,
                value_type=value.value_type,
                metric=value.metric,
                raw=_text(number * factor),
            )
            spec = contract.metrics[value.value_type]
            outcome = evaluate(item, spec, plans[value.metric], null_spellings)
            if outcome.route == "clean":
                passed += 1
        share = (Decimal(passed) / len(numeric)).quantize(SHARE_PLACES, ROUND_HALF_UP)
        shares[name] = _text(share)
    return shares


def seen(values: list[Pending]) -> tuple[datetime | None, datetime | None]:
    """Earliest and latest reading time."""
    times = [v.reading_ts for v in values if v.reading_ts is not None]
    if not times:
        return None, None
    return min(times), max(times)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).isoformat()


def profile(
    values: list[Pending], contract: Contract, ruleset: RuleSet, stamp: Stamp
) -> dict[str, Any]:
    """The profile of one group. Counts only: no sensor ids, coordinates or bronze ids."""
    first, last = seen(values)
    return {
        "count": len(values),
        "sensors": len({v.sensor_id for v in values if v.sensor_id is not None}),
        "pulls": len({v.batch_id for v in values}),
        "top_values": top_values(values),
        **spread(values),
        "pass_share": pass_shares(values, contract, ruleset),
        "first_seen": _iso(first),
        "last_seen": _iso(last),
        "gate_run_id": stamp.gate_run_id,
        "snapshot_bronze_id": stamp.snapshot_bronze_id,
        "rules_version": stamp.rules_version,
    }


@dataclass
class Plan:
    """What to write: new issues, changed issues, issues to resolve, and the counts."""

    inserts: list[dict] = field(default_factory=list)
    updates: list[dict] = field(default_factory=list)
    resolves: list[int] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)


def plan_writes(current: dict[tuple, dict], existing: dict[tuple, dict]) -> Plan:
    """current: group key -> new row. existing: group key -> stored issue row.

    A new group opens. A resolved group with pending values reopens. Other statuses stay.
    A row is only written when pending_count, profile or status changes.
    """
    plan = Plan()
    for key, row in current.items():
        old = existing.get(key)
        if old is None:
            plan.inserts.append({**row, "status": "open"})
            plan.counts["created"] += 1
            continue
        status = "open" if old["status"] == "resolved" else old["status"]
        if (
            status == old["status"]
            and row["pending_count"] == old["pending_count"]
            and row["profile"] == old["profile"]
        ):
            plan.counts["unchanged"] += 1
            continue
        plan.updates.append({**row, "id": old["id"], "status": status})
        plan.counts["reopened" if status != old["status"] else "updated"] += 1
    for key, old in existing.items():
        if key in current:
            continue
        if old["pending_count"] > 0 or old["status"] != "resolved":
            plan.resolves.append(old["id"])
            plan.counts["resolved"] += 1
    return plan


# --- the run (database) ---


LOCK = "SELECT pg_try_advisory_lock(hashtext('switchyard.issues'))"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('switchyard.issues'))"

REPEATABLE_READ = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"

LATEST_GATE_RUN = """
SELECT id, snapshot_bronze_id, rules_version FROM ops.gate_runs
WHERE status = 'succeeded'
ORDER BY id DESC
LIMIT 1
"""

PENDING = """
SELECT q.source, q.metric, q.sensor_id, q.reading_ts, q.raw_value, q.parsed_value,
       q.reason_codes, q.failed_rules, q.batch_id, b.payload
FROM silver.quarantine q
JOIN bronze.raw_records b ON b.id = q.bronze_id
WHERE q.source = %s AND q.status = 'pending'
ORDER BY q.bronze_id, q.metric
"""

ISSUES = """
SELECT id, source, metric, failed_rule, sensor_type, status, pending_count, profile
FROM ops.issues
WHERE source = %s
"""

INSERT_ISSUE = """
INSERT INTO ops.issues
    (source, metric, failed_rule, sensor_type, status, pending_count, profile,
     first_seen_at, last_seen_at)
VALUES
    (%(source)s, %(metric)s, %(failed_rule)s, %(sensor_type)s, %(status)s,
     %(pending_count)s, %(profile)s, %(first_seen_at)s, %(last_seen_at)s)
RETURNING id
"""

# state_at_last_answer and last_answered_at belong to the AI loop (SY-08b): never set here.
UPDATE_ISSUE = """
UPDATE ops.issues SET
    status        = %(status)s,
    pending_count = %(pending_count)s,
    profile       = %(profile)s,
    first_seen_at = %(first_seen_at)s,
    last_seen_at  = %(last_seen_at)s,
    updated_at    = now()
WHERE id = %(id)s
"""

# The last profile and seen times stay.
RESOLVE_ISSUE = """
UPDATE ops.issues SET
    pending_count = 0,
    status        = 'resolved',
    updated_at    = now()
WHERE id = %s
"""


@dataclass(frozen=True)
class IssueLine:
    id: int
    metric: str
    failed_rule: str
    sensor_type: str
    status: str
    count: int
    pulls: int
    sensors: int


@dataclass(frozen=True)
class IssuesResult:
    stamp: Stamp
    values_read: int
    counts: Counter
    lines: list[IssueLine]


def _params(row: dict) -> dict:
    return {**row, "profile": Jsonb(row["profile"])}


def _run(
    conn: psycopg.Connection, contract: Contract, ruleset: RuleSet
) -> IssuesResult:
    # one transaction: the stamp and the quarantine rows come from the same moment
    with conn.transaction():
        conn.execute(REPEATABLE_READ)
        found = conn.execute(LATEST_GATE_RUN).fetchone()
        if found is None:
            raise RuntimeError("no succeeded gate run yet: run the gate first")
        stamp = Stamp(*found)
        if stamp.rules_version != ruleset.version:
            log.warning(
                "rules.yaml is v%s but the latest gate run used v%s; "
                "pass shares use v%s",
                ruleset.version,
                stamp.rules_version,
                ruleset.version,
            )
        rows = conn.execute(PENDING, (contract.source,)).fetchall()
        values = pending_values(rows, contract)

        current: dict[tuple, dict] = {}
        for key, members in group(values).items():
            source, metric, failed_rule, sensor_type = key
            first, last = seen(members)
            current[key] = {
                "source": source,
                "metric": metric,
                "failed_rule": failed_rule,
                "sensor_type": sensor_type,
                "pending_count": len(members),
                "profile": profile(members, contract, ruleset, stamp),
                "first_seen_at": first,
                "last_seen_at": last,
            }

        existing: dict[tuple, dict] = {}
        with conn.cursor(row_factory=dict_row) as cur:
            for row in cur.execute(ISSUES, (contract.source,)):
                key = (row["source"], row["metric"], row["failed_rule"], row["sensor_type"])
                existing[key] = row

        plan = plan_writes(current, existing)
        ids = {key: row["id"] for key, row in existing.items()}
        statuses = {key: row["status"] for key, row in existing.items()}
        with conn.cursor() as cur:
            for row in plan.inserts:
                cur.execute(INSERT_ISSUE, _params(row))
                key = (row["source"], row["metric"], row["failed_rule"], row["sensor_type"])
                ids[key] = cur.fetchone()[0]
                statuses[key] = row["status"]
            for row in plan.updates:
                cur.execute(UPDATE_ISSUE, _params(row))
                key = (row["source"], row["metric"], row["failed_rule"], row["sensor_type"])
                statuses[key] = row["status"]
            for issue_id in plan.resolves:
                cur.execute(RESOLVE_ISSUE, (issue_id,))

    lines = [
        IssueLine(
            id=ids[key],
            metric=row["metric"],
            failed_rule=row["failed_rule"],
            sensor_type=row["sensor_type"],
            status=statuses[key],
            count=row["pending_count"],
            pulls=row["profile"]["pulls"],
            sensors=row["profile"]["sensors"],
        )
        for key, row in current.items()
    ]
    lines.sort(key=lambda line: (-line.count, line.id))
    return IssuesResult(stamp, len(values), plan.counts, lines)


def run_issues(
    conn: psycopg.Connection, contract: Contract, ruleset: RuleSet
) -> IssuesResult:
    """One issues run at a time, through a session-level advisory lock."""
    if not conn.execute(LOCK).fetchone()[0]:
        raise RuntimeError("another issues run is active")
    try:
        return _run(conn, contract, ruleset)
    finally:
        conn.execute(UNLOCK)


# --- the command ---


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    contract = load_contract("sensor_community_climate")
    ruleset = load_rules()
    with connect() as conn:
        result = run_issues(conn, contract, ruleset)
    stamp = result.stamp
    print(
        f"gate run: {stamp.gate_run_id}  "
        f"(snapshot bronze id {stamp.snapshot_bronze_id}, rules v{stamp.rules_version})"
    )
    print(f"pending values read: {result.values_read}")
    print(
        "issues:   "
        + ", ".join(
            f"{name} {result.counts[name]}"
            for name in ("created", "updated", "reopened", "resolved", "unchanged")
        )
    )
    for line in result.lines:
        print(
            f"#{line.id:<5} {line.metric:<14} {line.failed_rule:<32} "
            f"{line.sensor_type:<10} {line.status:<9} "
            f"count {line.count}  pulls {line.pulls}  sensors {line.sensors}"
        )


if __name__ == "__main__":
    main()
