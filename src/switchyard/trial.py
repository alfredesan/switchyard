"""Trial (D35, D57): prove a draft rule on history before anyone can approve it.

The gate's own pure functions judge all in-scope bronze twice, in memory: with the
current rules, and with the current rules plus the draft. Each value's old and new
result are compared: fixed, unchanged, or a clean value changed (must be 0). The
proposal's test cases run too. Silver is never touched; only the proposal row changes.

    bronze (up to the last gate snapshot)
      -> split -> latest_per_key          same steps as the gate
      -> evaluate with current rules       = OLD result per value
      -> evaluate with rules + draft       = NEW result per value
      -> compare + test cases              = trial_results, status
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from switchyard.contracts import Contract, load_contract
from switchyard.db import connect

# Reuse the gate's own pieces: the trial can never judge a value differently from the
# real gate, because it is the same code. BOOKMARK = last succeeded run's snapshot id.
from switchyard.gate import (
    BOOKMARK,
    Item,
    Outcome,
    code_version,
    evaluate,
    latest_per_key,
    plans_for,
    split,
    to_number,
)
from switchyard.ingest import lookup

# Same fallback spelling as issues.py, so "which values belong to the issue" matches D53.
from switchyard.issues import UNKNOWN_TYPE
from switchyard.rules.engine import Rule, RuleSet, load_rules

# Test cases are bare raw values. The gate checks the key first (sensor + time), so a
# case without one would always land in quarantine as missing_key. These fill the key.
# They only exist in memory; nothing with this key is ever written.
CASE_SENSOR = "test_case"
CASE_TS = datetime(2000, 1, 1, tzinfo=UTC)

# One value = one (bronze_id, metric): the same key silver.quarantine uses.
Key = tuple[int, str]


@dataclass(frozen=True)
class Target:
    """One tier-1 proposal to try, with the issue it answers.

    The issue fields (metric, failed rule, sensor type) are the issue's group label
    (D53). They decide which values count as "the issue's" for fixed X / Y.
    """

    proposal_id: int
    proposal: dict[str, Any]  # the stored Tier1 answer: rule, test_cases, ...
    source: str
    metric: str
    failed_rule: str
    sensor_type: str


# =====================================================================================
# 1. The draft rule (pure)
# =====================================================================================


def draft_rule(target: Target) -> Rule:
    """What Python adds to a tier-1 draft (D54): scope, severity error, a name, the id.

    Claude only chose a rule type and its params. Building a Rule runs the engine's
    checks again (known type, valid params, allowed severity): a second checkpoint
    after answer.py. This exact rule is stored with the trial, so what gets accepted
    in the review app is what was tested.
    """
    rule = target.proposal["rule"]
    return Rule(
        name=f"{target.metric}_{rule['type']}_p{target.proposal_id}",
        type=rule["type"],
        source=target.source,
        metric=target.metric,
        params=rule.get("params", {}),
        severity="error",  # cut 4: error rules only
        proposal_id=target.proposal_id,  # replay marks it deployed later (D35)
    )


def with_draft(ruleset: RuleSet, rule: Rule) -> RuleSet:
    """Current rules plus the draft at the end. Stages still decide the run order.

    A copy in memory: rules.yaml is never touched. Inside a stage, file order wins,
    so the existing rules run before the draft.
    """
    return RuleSet(version=ruleset.version, rules=[*ruleset.rules, rule])


def is_stale(trial_rules_version: int | None, ruleset: RuleSet) -> bool:
    """Never tried, or tried under another rules version (D57).

    `!=` covers both cases: None (never tried) is never equal to a version number.
    New bronze alone doesn't make a trial stale; data arrives every few minutes.
    """
    return trial_rules_version != ruleset.version


# =====================================================================================
# 2. Judge and compare (pure)
# =====================================================================================


def judge(
    items: list[Item], contract: Contract, ruleset: RuleSet
) -> dict[Key, Outcome]:
    """The gate's own evaluate for every item, keyed by (bronze_id, metric).

    Like the gate's routing loop with the writes taken out. Called twice, once per
    rule set, so we get two result sheets with the same row labels to lay side by side.
    """
    plans = plans_for(contract, ruleset)  # rule steps per metric, grouped by stage
    null_spellings = set(contract.null_spellings)
    outcomes: dict[Key, Outcome] = {}
    for item in items:
        spec = contract.metrics[item.value_type]
        key = (item.bronze_id, item.metric)
        outcomes[key] = evaluate(item, spec, plans[item.metric], null_spellings)
    return outcomes


def sensor_types(rows: list[tuple], contract: Contract) -> dict[int, str]:
    """Sensor type per bronze id, read the way issues.py reads it.

    An Item doesn't carry the sensor type, but an issue is defined by it. Same
    contract path and same "unknown" fallback as issues.py, or Y would be wrong.
    """
    found: dict[int, str] = {}
    for bronze_id, _batch_id, payload in rows:
        kind = lookup(payload, contract.sensor.type)
        found[bronze_id] = UNKNOWN_TYPE if kind is None else str(kind)
    return found


def in_issue(
    item: Item, before: Outcome, types: dict[int, str], target: Target
) -> bool:
    """Was this value one of the issue's: quarantined for the same rule, same type?

    Rebuilds the issue's label exactly like D53: failed rules joined with "+", or the
    reason code (not_a_number, missing_key) when no rule name is set.
    """
    failed_rule = "+".join(before.failed_rules or before.reason_codes)
    return (
        before.route == "quarantine"
        and failed_rule == target.failed_rule
        and types.get(item.bronze_id, UNKNOWN_TYPE) == target.sensor_type
    )


def compare(
    items: list[Item],
    old: dict[Key, Outcome],
    new: dict[Key, Outcome],
    types: dict[int, str],
    target: Target,
) -> Counter:
    """Old vs new per value: fixed, unchanged, or clean changed (must be 0).

    Before                    After                       Box
    clean / null              other route or number       clean_changed (fails)
    clean / null              same                        unchanged
    quarantine, the issue's   not quarantine              fixed + fixed_to_<route>
    quarantine, other issue   not quarantine              other_fixed (reported)
    anything else                                         unchanged
    """
    counts: Counter = Counter()
    for item in items:
        key = (item.bronze_id, item.metric)
        before, after = old[key], new[key]
        mine = in_issue(item, before, types, target)
        counts["values"] += 1
        counts["issue_values"] += mine  # True counts as 1: this is Y
        if before.route in ("clean", "null"):
            # Decimals compare as numbers: 55.0 == 55.00, so format can't fake a change
            changed = (after.route, after.value) != (before.route, before.value)
            counts["clean_changed" if changed else "unchanged"] += 1
        elif before.route == "quarantine" and after.route != "quarantine":
            counts["fixed" if mine else "other_fixed"] += 1
            if mine:
                counts[f"fixed_to_{after.route}"] += 1  # rejected / clean / null
        else:
            # already rejected, or still in quarantine
            counts["unchanged"] += 1
    return counts


def run_cases(
    cases: list[dict], metric: str, contract: Contract, ruleset: RuleSet
) -> list[dict]:
    """The proposal's test cases through the gate with the draft in. Returns failures.

    Each case is Claude's promise: "this raw value ends up rejected / clean / ...".
    The raw value goes in raw, so the contract's scale applies as for real data: a
    pressure case written in hPa instead of Pa fails, which is the point.
    """
    # The contract is keyed by the source's value type (humidity), not the metric
    # name (humidity_pct), so look the value type up from the metric.
    value_type = next(t for t, s in contract.metrics.items() if s.name == metric)
    spec = contract.metrics[value_type]
    steps = plans_for(contract, ruleset)[metric]
    null_spellings = set(contract.null_spellings)
    failures: list[dict] = []
    for case in cases:
        item = Item(
            0, CASE_SENSOR, CASE_SENSOR, CASE_TS, value_type, metric, case["raw_value"]
        )
        outcome = evaluate(item, spec, steps, null_spellings)
        ok = outcome.route == case["expect"]
        # For a clean value Claude may also promise the silver number: check it too.
        if ok and case["expect"] == "clean" and case.get("value") is not None:
            wanted = to_number(case["value"])
            ok = wanted is not None and wanted == outcome.value
        if not ok:
            # Keep what really happened, so the reviewer sees why, not just "failed".
            got = None if outcome.value is None else str(outcome.value)
            failures.append({**case, "got": outcome.route, "got_value": got})
    return failures


def trial(
    target: Target,
    items: list[Item],
    old: dict[Key, Outcome],
    types: dict[int, str],
    contract: Contract,
    ruleset: RuleSet,
) -> tuple[str, dict]:
    """One proposal's trial. Returns the new status and the results to store.

    `old` is computed once per run and shared by every proposal; only the NEW side
    is judged per proposal, and only for the draft's own metric.
    """
    rule = draft_rule(target)
    draft = with_draft(ruleset, rule)
    # Whole metric, every sensor type (D57): a merged rule runs on all of them.
    scoped = [item for item in items if item.metric == target.metric]
    counts = compare(scoped, old, judge(scoped, contract, draft), types, target)
    cases = target.proposal["test_cases"]
    failures = run_cases(cases, target.metric, contract, draft)
    # D35 + D57: no clean value moved, every promise kept, and it fixes something.
    passed = counts["clean_changed"] == 0 and counts["fixed"] > 0 and not failures
    results = {
        "rule": rule.model_dump(mode="json"),
        "counts": dict(sorted(counts.items())),
        "tests": {"run": len(cases), "failed": failures},
        "passed": passed,
    }
    return ("proposed" if passed else "trial_failed"), results


# =====================================================================================
# 3. The run (database)
# =====================================================================================

# One trial run at a time, like the gate, issues and triage runs.
LOCK = "SELECT pg_try_advisory_lock(hashtext('switchyard.trial'))"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('switchyard.trial'))"

# Only tier-1 rules can be tried: tier 2 is code (never run), NEED_MORE_DATA has no
# rule. A trial_failed proposal is a candidate again once its trial is stale.
TARGETS = """
SELECT p.id, p.proposal, p.trial_rules_version,
       i.source, i.metric, i.failed_rule, i.sensor_type
FROM ops.rule_proposals p
JOIN ops.issues i ON i.id = p.issue_id
WHERE i.source = %s
  AND p.proposal_type = 'tier1_config'
  AND p.status IN ('proposed', 'trial_failed')
ORDER BY p.id
"""

# History up to the gate's snapshot: the same bronze the current silver was built from.
BRONZE = """
SELECT id, batch_id, payload FROM bronze.raw_records
WHERE source = %s AND id <= %s
ORDER BY id
"""

SAVE = """
UPDATE ops.rule_proposals SET
    status              = %(status)s,
    trial_results       = %(results)s,
    trial_rules_version = %(rules_version)s,
    trial_ran_at        = now(),
    updated_at          = now()
WHERE id = %(id)s
"""


@dataclass(frozen=True)
class Line:
    """One printed result line per proposal."""

    proposal_id: int
    status: str
    counts: dict
    tests_run: int
    tests_failed: int


def _targets(
    conn: psycopg.Connection, contract: Contract, ruleset: RuleSet, only: int | None
) -> list[Target]:
    """Proposals to try: the one asked for (--proposal), or all never tried or stale."""
    targets: list[Target] = []
    for row in conn.execute(TARGETS, (contract.source,)).fetchall():
        proposal_id, proposal, tried_version, *issue = row
        if only is not None:
            wanted = proposal_id == only
        else:
            wanted = is_stale(tried_version, ruleset)
        if wanted:
            targets.append(Target(proposal_id, proposal, *issue))
    return targets


def _run(
    conn: psycopg.Connection, contract: Contract, ruleset: RuleSet, only: int | None
) -> tuple[int, list[Line]]:
    # 1. The snapshot: without a succeeded gate run there is no history to try.
    found = conn.execute(BOOKMARK).fetchone()
    if not found:
        raise RuntimeError("no succeeded gate run yet: run the gate first")
    snapshot = found[0]

    # 2. What to try. Nothing to do -> don't read bronze at all.
    targets = _targets(conn, contract, ruleset, only)
    if not targets:
        return snapshot, []

    # 3. History, split exactly like the gate. Throwaway counters: the gate run
    #    already counted indoor readings, new types and twins.
    rows = conn.execute(BRONZE, (contract.source, snapshot)).fetchall()
    items = latest_per_key(split(rows, contract, Counter(), Counter()), Counter())
    types = sensor_types(rows, contract)
    old = judge(items, contract, ruleset)  # OLD side, once for all proposals

    # 4. One trial per proposal, in memory.
    saves: list[dict] = []
    lines: list[Line] = []
    for target in targets:
        status, results = trial(target, items, old, types, contract, ruleset)
        # Evidence of what was tried: which bronze, which code.
        results.update(snapshot_bronze_id=snapshot, code_version=code_version())
        saves.append(
            {
                "id": target.proposal_id,
                "status": status,
                "results": Jsonb(results),
                "rules_version": ruleset.version,
            }
        )
        tests = results["tests"]
        lines.append(
            Line(
                target.proposal_id,
                status,
                results["counts"],
                tests["run"],
                len(tests["failed"]),
            )
        )

    # 5. All results in one transaction: every proposal is updated, or none.
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(SAVE, saves)
    return snapshot, lines


def run_trial(
    conn: psycopg.Connection,
    contract: Contract,
    ruleset: RuleSet,
    only: int | None = None,
) -> tuple[int, list[Line]]:
    """One trial run at a time. Returns the bronze snapshot and one line per proposal."""
    if not conn.execute(LOCK).fetchone()[0]:
        raise RuntimeError("another trial run is active")
    try:
        return _run(conn, contract, ruleset, only)
    finally:
        conn.execute(UNLOCK)  # always released, even after an error


# =====================================================================================
# 4. The command
# =====================================================================================


def main() -> None:
    parser = argparse.ArgumentParser(description="Try draft rules on history (D35).")
    parser.add_argument(
        "--proposal", type=int, help="try this proposal now, even if its trial is fresh"
    )
    args = parser.parse_args()
    contract = load_contract("sensor_community_climate")
    ruleset = load_rules()
    with connect() as conn:
        snapshot, lines = run_trial(conn, contract, ruleset, args.proposal)
    print(f"trial:    rules v{ruleset.version}, bronze up to id {snapshot}")
    if not lines:
        print("nothing to try")
    for line in lines:
        counts = line.counts
        passed = line.tests_run - line.tests_failed
        # The Checkpoint C line: "fixed X / Y, clean changed 0, tests passed"
        print(
            f"#{line.proposal_id:<4} {line.status:<13} "
            f"fixed {counts.get('fixed', 0)} / {counts.get('issue_values', 0)}, "
            f"clean changed {counts.get('clean_changed', 0)}, "
            f"other fixed {counts.get('other_fixed', 0)}, "
            f"tests {passed}/{line.tests_run} passed"
        )


if __name__ == "__main__":
    main()
