"""Triage run (D16, D36, D38, D55): ask Claude about issues, log every call and skip.

Per issue with pending values: find the trigger, read the context up to the gate run's
snapshot, build the request, run the skip checks, make at most one call, check the answer
and write the call, the proposals and the issue state in one transaction. Prints counts
only: never sensor ids, coordinates or request text.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from switchyard.ai import prompt
from switchyard.ai.adapter import Reply, ask, cost
from switchyard.ai.answer import Answer, parse_answer
from switchyard.ai.checks import IssueState, Usage, skip_reason, trigger_for
from switchyard.ai.config import TriageConfig, load_triage_config
from switchyard.ai.prompt import ExampleRow, IssueView, build_request, fingerprint
from switchyard.contracts import Contract, MetricSpec, load_contract
from switchyard.db import connect
from switchyard.gate import split
from switchyard.issues import pending_values
from switchyard.rules.engine import RuleSet, load_rules

log = logging.getLogger(__name__)

REASON_CHARS = 200
RULE_TYPES = ("tier1_config", "tier2_new_primitive")
ALIAS = re.compile(r"\b(?:[Ss]ensor\s+)?(S\d+)\b")


# --- pure helpers ---


def packet(
    bronze_id: int, batch_id: str, payload: Any, metric: str, contract: Contract
) -> dict[str, str | None]:
    """The other metrics' raw values from the same reading, through gate.split."""
    items = split([(bronze_id, batch_id, payload)], contract, Counter(), Counter())
    return {
        item.metric: None if item.raw is None else str(item.raw)
        for item in items
        if item.metric != metric
    }


def restore_aliases(text: str, aliases: dict[str, str]) -> str:
    """S1, S2, ... (whole words) back to "sensor <real id>". aliases: alias -> real id."""

    def swap(found: re.Match) -> str:
        real = aliases.get(found.group(1))
        return found.group(0) if real is None else f"sensor {real}"

    return ALIAS.sub(swap, text)


def proposal_rows(answer: Answer) -> list[dict]:
    """One ops.rule_proposals row per proposal. need_more_data is stored as NULL."""
    rows = []
    for position, proposal in enumerate(answer.proposals, start=1):
        kind = proposal.proposal_type
        rows.append(
            {
                "position": position,
                "verdict": proposal.verdict,
                "proposal_type": None if kind == "need_more_data" else kind,
                "proposal": proposal.model_dump(mode="json"),
            }
        )
    return rows


def status_after(status: str, rows: list[dict]) -> str:
    """waiting once a rule proposal is stored, else unchanged."""
    if any(row["proposal_type"] in RULE_TYPES for row in rows):
        return "waiting"
    return status


def issue_state(issue: dict) -> IssueState:
    last = issue["state_at_last_answer"] or {}
    return IssueState(
        status=issue["status"],
        pending_count=issue["pending_count"],
        pulls=int((issue["profile"] or {}).get("pulls", 0)),
        answered_rules_version=last.get("rules_version"),
        answered_count=last.get("pending_count"),
    )


def metric_spec(contract: Contract, metric: str) -> MetricSpec:
    for spec in contract.metrics.values():
        if spec.name == metric:
            return spec
    raise ValueError(f"metric {metric!r} is not in contract {contract.name!r}")


# --- SQL ---


LOCK = "SELECT pg_try_advisory_lock(hashtext('switchyard.triage'))"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('switchyard.triage'))"

REPEATABLE_READ = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"

LATEST_GATE_RUN = """
SELECT id, snapshot_bronze_id, rules_version FROM ops.gate_runs
WHERE status = 'succeeded'
ORDER BY id DESC
LIMIT 1
"""

CANDIDATES = """
SELECT id, source, metric, failed_rule, sensor_type, status, pending_count, profile,
       state_at_last_answer
FROM ops.issues
WHERE source = %s AND pending_count > 0
ORDER BY id
"""

ONE_ISSUE = """
SELECT id, source, metric, failed_rule, sensor_type, status, pending_count, profile,
       state_at_last_answer
FROM ops.issues
WHERE source = %s AND id = %s AND status <> 'resolved'
"""

PENDING = """
SELECT q.bronze_id, q.source, q.metric, q.sensor_id, q.reading_ts, q.raw_value,
       q.parsed_value, q.reason_codes, q.failed_rules, q.batch_id, b.payload
FROM silver.quarantine q
JOIN bronze.raw_records b ON b.id = q.bronze_id
WHERE q.source = %s AND q.metric = %s AND q.status = 'pending' AND q.bronze_id <= %s
ORDER BY q.bronze_id
"""

# silver.sensors stores a missing type as NULL; issues call it 'unknown' (D53).
CLEAN_VALUES = """
SELECT c.value
FROM silver.clean_values c
JOIN silver.sensors s ON s.source = c.source AND s.sensor_id = c.sensor_id
WHERE c.source = %s AND c.metric = %s AND coalesce(s.sensor_type, 'unknown') = %s
  AND c.bronze_id <= %s
ORDER BY c.bronze_id DESC, c.sensor_id
LIMIT %s
"""

DISMISSED = """
SELECT p.verdict, p.proposal -> 'rule' AS rule,
       (SELECT d.reason FROM ops.decision_log d
        WHERE d.proposal_id = p.id
        ORDER BY d.decided_at DESC, d.id DESC
        LIMIT 1) AS reason
FROM ops.rule_proposals p
WHERE p.issue_id = %s AND p.status = 'dismissed'
ORDER BY p.created_at, p.id
"""

OPEN_PROPOSALS = """
SELECT count(*) FROM ops.rule_proposals
WHERE issue_id = %s AND status IN ('proposed', 'approved') AND proposal_type IS NOT NULL
"""

FINGERPRINT_ANSWERED = """
SELECT EXISTS (
    SELECT 1 FROM ops.ai_calls WHERE fingerprint = %s AND outcome = 'answered'
)
"""

TODAY = """
SELECT count(*), coalesce(sum(cost_usd), 0) FROM ops.ai_calls
WHERE outcome IN ('answered', 'invalid_answer', 'api_error')
  AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
"""

INSERT_CALL = """
INSERT INTO ops.ai_calls
    (issue_id, trigger, outcome, skip_reason, fingerprint, model, prompt_version,
     rules_version, request, response, input_tokens, output_tokens, cost_usd,
     latency_ms, error)
VALUES
    (%(issue_id)s, %(trigger)s, %(outcome)s, %(skip_reason)s, %(fingerprint)s,
     %(model)s, %(prompt_version)s, %(rules_version)s, %(request)s, %(response)s,
     %(input_tokens)s, %(output_tokens)s, %(cost_usd)s, %(latency_ms)s, %(error)s)
RETURNING id
"""

INSERT_PROPOSAL = """
INSERT INTO ops.rule_proposals
    (issue_id, ai_call_id, position, verdict, proposal_type, proposal, status)
VALUES
    (%(issue_id)s, %(ai_call_id)s, %(position)s, %(verdict)s, %(proposal_type)s,
     %(proposal)s, 'proposed')
"""

ANSWERED = """
UPDATE ops.issues SET
    last_answered_at     = now(),
    state_at_last_answer = %(state)s,
    status               = %(status)s,
    updated_at           = now()
WHERE id = %(id)s
"""

LOG_DECISION = """
INSERT INTO ops.decision_log (actor, action, issue_id, rules_version)
VALUES (%s, 'ask_claude', %s, %s)
"""


# --- the run (database) ---


@dataclass(frozen=True)
class Stamp:
    gate_run_id: int
    snapshot_bronze_id: int
    rules_version: int


@dataclass(frozen=True)
class Line:
    issue_id: int
    trigger: str
    outcome: str  # answered, invalid_answer, api_error, a skip reason, or a dry-run note
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = None
    verdicts: tuple[str, ...] = ()


def _context(
    conn: psycopg.Connection,
    issue: dict,
    contract: Contract,
    stamp: Stamp,
    config: TriageConfig,
) -> tuple[list[ExampleRow], list[str], list[dict]]:
    """The issue's pending values with packets, clean values and dismissed proposals."""
    key = (issue["source"], issue["metric"], issue["failed_rule"], issue["sensor_type"])
    raw = conn.execute(
        PENDING, (issue["source"], issue["metric"], stamp.snapshot_bronze_id)
    ).fetchall()
    rows: list[ExampleRow] = []
    values = pending_values([found[1:] for found in raw], contract)
    for found, value in zip(raw, values, strict=True):
        if value.key != key:
            continue
        bronze_id, payload = found[0], found[-1]
        rows.append(
            ExampleRow(
                bronze_id=bronze_id,
                sensor_id=value.sensor_id,
                reading_ts=value.reading_ts,
                raw_value=value.raw_value,
                packet=packet(bronze_id, value.batch_id, payload, value.metric, contract),
            )
        )
    clean = [
        format(value, "f")
        for (value,) in conn.execute(
            CLEAN_VALUES,
            (
                issue["source"],
                issue["metric"],
                issue["sensor_type"],
                stamp.snapshot_bronze_id,
                config.prompt.clean_samples,
            ),
        )
    ]
    dismissed = [
        {
            "verdict": verdict,
            "rule": rule,
            "reason": None if reason is None else reason[:REASON_CHARS],
        }
        for verdict, rule, reason in conn.execute(DISMISSED, (issue["id"],))
    ]
    return rows, clean, dismissed


def _usage(conn: psycopg.Connection, issue_id: int, fp: str) -> Usage:
    open_proposals = conn.execute(OPEN_PROPOSALS, (issue_id,)).fetchone()[0]
    answered = conn.execute(FINGERPRINT_ANSWERED, (fp,)).fetchone()[0]
    calls, usd = conn.execute(TODAY).fetchone()
    return Usage(open_proposals, answered, calls, Decimal(usd))


def _write(
    conn: psycopg.Connection,
    call: dict,
    issue: dict,
    rows: list[dict],
    state: dict | None,
    manual: bool,
) -> None:
    """The call, its proposals, the issue state and a manual ask, in one transaction."""
    with conn.transaction():
        call_id = conn.execute(INSERT_CALL, call).fetchone()[0]
        for row in rows:
            conn.execute(
                INSERT_PROPOSAL,
                {
                    **row,
                    "proposal": Jsonb(row["proposal"]),
                    "issue_id": issue["id"],
                    "ai_call_id": call_id,
                },
            )
        if state is not None:
            conn.execute(
                ANSWERED,
                {
                    "id": issue["id"],
                    "state": Jsonb(state),
                    "status": status_after(issue["status"], rows),
                },
            )
        if manual:
            actor = os.environ.get("USER") or "engineer"
            conn.execute(LOG_DECISION, (actor, issue["id"], call["rules_version"]))


def _one(
    conn: psycopg.Connection,
    issue: dict,
    trigger: str,
    contract: Contract,
    ruleset: RuleSet,
    config: TriageConfig,
    stamp: Stamp,
    dry_run: bool,
) -> Line:
    state = issue_state(issue)
    with conn.transaction():
        conn.execute(REPEATABLE_READ)
        rows, clean, dismissed = _context(conn, issue, contract, stamp, config)
        view = IssueView(
            source=issue["source"],
            metric=issue["metric"],
            failed_rule=issue["failed_rule"],
            sensor_type=issue["sensor_type"],
            pending_count=issue["pending_count"],
            profile=issue["profile"] or {},
        )
        spec = metric_spec(contract, issue["metric"])
        request, names = build_request(
            view, spec, ruleset, rows, clean, dismissed, config
        )
        fp = fingerprint(request)
        usage = _usage(conn, issue["id"], fp)

    reason = skip_reason(state, ruleset.version, usage, config)
    if dry_run:
        size = len(request["messages"][0]["content"])
        print(
            f"#{issue['id']:<5} {trigger:<12} {reason or 'would call':<20} "
            f"chars {size}  fp {fp[:16]}"
        )
        return Line(issue["id"], trigger, reason or "would call")

    aliases = {alias: real for real, alias in names.items()}
    call = {
        "issue_id": issue["id"],
        "trigger": trigger,
        "outcome": "skipped",
        "skip_reason": reason,
        "fingerprint": fp,
        "model": config.model,
        "prompt_version": prompt.PROMPT_VERSION,
        "rules_version": ruleset.version,
        "request": Jsonb(request),
        "response": None,
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
        "latency_ms": None,
        "error": None,
    }
    manual = trigger == "manual"
    if reason is not None:
        _write(conn, call, issue, [], None, manual)
        return Line(issue["id"], trigger, reason)

    reply: Reply = ask(request, config)
    answer: Answer | None = None
    if reply.error is not None:
        outcome, error = "api_error", reply.error
    else:
        answer, error = parse_answer(reply.text or "")
        outcome = "answered" if error is None else "invalid_answer"

    spent = None
    if reply.input_tokens is not None and reply.output_tokens is not None:
        spent = cost(reply.input_tokens, reply.output_tokens, config)
    call.update(
        outcome=outcome,
        model=reply.model,
        response=Jsonb(
            {
                "text": reply.text,
                "answer": None if answer is None else answer.model_dump(mode="json"),
                "aliases": aliases,
            }
        ),
        input_tokens=reply.input_tokens,
        output_tokens=reply.output_tokens,
        cost_usd=spent,
        latency_ms=reply.latency_ms,
        error=error,
    )
    rows = [] if answer is None else proposal_rows(answer)
    answered_state = None
    if answer is not None:
        answered_state = {
            "pending_count": state.pending_count,
            "pulls": state.pulls,
            "rules_version": ruleset.version,
            "fingerprint": fp,
        }
    _write(conn, call, issue, rows, answered_state, manual)
    return Line(
        issue["id"],
        trigger,
        outcome,
        reply.input_tokens,
        reply.output_tokens,
        spent,
        tuple(row["verdict"] for row in rows),
    )


def _run(
    conn: psycopg.Connection,
    contract: Contract,
    ruleset: RuleSet,
    config: TriageConfig,
    issue_id: int | None,
    dry_run: bool,
) -> list[Line]:
    found = conn.execute(LATEST_GATE_RUN).fetchone()
    if found is None:
        raise RuntimeError("no succeeded gate run yet: run the gate first")
    stamp = Stamp(*found)
    if stamp.rules_version != ruleset.version:
        log.warning(
            "rules.yaml is v%s but the latest gate run used v%s",
            ruleset.version,
            stamp.rules_version,
        )

    with conn.cursor(row_factory=dict_row) as cur:
        if issue_id is None:
            issues = cur.execute(CANDIDATES, (contract.source,)).fetchall()
        else:
            issues = cur.execute(ONE_ISSUE, (contract.source, issue_id)).fetchall()
            if not issues:
                raise RuntimeError(f"issue {issue_id} not found, or resolved")

    lines: list[Line] = []
    for issue in issues:
        if issue_id is not None:
            trigger = "manual"
        else:
            trigger = trigger_for(issue_state(issue), ruleset.version, config)
        if trigger is None:
            continue
        try:
            line = _one(conn, issue, trigger, contract, ruleset, config, stamp, dry_run)
        except ValueError as error:
            if not str(error).startswith("request too large"):
                raise
            print(f"#{issue['id']:<5} {trigger:<12} too_large: {error}")
            line = Line(issue["id"], trigger, "too_large")
        lines.append(line)
    return lines


def run_triage(
    conn: psycopg.Connection,
    contract: Contract,
    ruleset: RuleSet,
    config: TriageConfig,
    issue_id: int | None = None,
    dry_run: bool = False,
) -> list[Line]:
    """One triage run at a time, through a session-level advisory lock."""
    if not conn.execute(LOCK).fetchone()[0]:
        raise RuntimeError("another triage run is active")
    try:
        return _run(conn, contract, ruleset, config, issue_id, dry_run)
    finally:
        conn.execute(UNLOCK)


# --- the command ---


def _print(lines: list[Line]) -> None:
    for line in lines:
        tokens = (
            "-"
            if line.input_tokens is None
            else f"{line.input_tokens}/{line.output_tokens}"
        )
        spent = "-" if line.cost_usd is None else f"${line.cost_usd:.6f}"
        verdicts = ",".join(line.verdicts) or "-"
        print(
            f"#{line.issue_id:<5} {line.trigger:<12} {line.outcome:<20} "
            f"tokens {tokens:<12} cost {spent:<11} {verdicts}"
        )
    outcomes = Counter(line.outcome for line in lines)
    total = sum((line.cost_usd or Decimal(0) for line in lines), Decimal(0))
    summary = ", ".join(f"{name} {count}" for name, count in sorted(outcomes.items()))
    print(f"issues: {len(lines)}  ({summary or 'nothing to do'})  cost ${total:.6f}")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(prog="python -m switchyard.triage")
    parser.add_argument("--dry-run", action="store_true", help="no API call, no writes")
    parser.add_argument("--issue", type=int, help="ask about this issue (manual)")
    args = parser.parse_args()

    contract = load_contract("sensor_community_climate")
    ruleset = load_rules()
    config = load_triage_config()
    try:
        with connect() as conn:
            lines = run_triage(conn, contract, ruleset, config, args.issue, args.dry_run)
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    if not args.dry_run:
        _print(lines)
    else:
        print(f"issues: {len(lines)} (dry run: no calls, no writes)")


if __name__ == "__main__":
    main()
