"""Review (D17, D35, D58): the one review function behind the Streamlit page and the terminal.

An engineer looks at issues and their proposals, then does one of three things:

    accept    a tested tier-1 rule -> proposal approved, YAML printed for rules.yaml
    dismiss   a proposal, with a reason -> proposal dismissed (issue too, if none is left)
    ask       Claude about an issue now -> one manual triage call (D55)

Every accept and dismiss is a row in ops.decision_log (append-only). This module never
writes rules.yaml and never touches silver: the real approval is the pull request
merge, and the gate marks the proposal deployed when it runs the new rules (D35).

    trial says "passed" + fresh  ->  accept  ->  YAML  ->  PR  ->  merge
                                                                    |
    gate run: rules.yaml contains proposal_id  ->  approved -> deployed
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from typing import Any

import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from switchyard.ai.config import load_triage_config
from switchyard.contracts import load_contract
from switchyard.db import connect
from switchyard.rules.engine import RuleSet, load_rules
from switchyard.triage import run_triage
from switchyard.trial import is_stale

# A rule proposal that still needs a human: the same set triage.py counts as "open".
OPEN = ("proposed", "approved")
# What can still be dismissed. deployed, dismissed and superseded are final.
DISMISSABLE = ("proposed", "trial_failed", "approved")


# =====================================================================================
# 1. Rules for the buttons (pure)
# =====================================================================================


def blocked_reason(row: dict[str, Any], ruleset: RuleSet) -> str | None:
    """Why Accept is disabled for this proposal, or None when it may be accepted (D17).

    Checked in this order, so the message names the first real blocker:
    no rule at all -> code only -> wrong status -> trial missing, stale or failed.
    The page greys the button out with this text; accept() checks it again in the
    database transaction, so a stale browser tab can't sneak past it.
    """
    if row["proposal_type"] is None:
        return "need more data: there is no rule to accept"
    if row["proposal_type"] != "tier1_config":
        return "tier 2: new code is shown for reading, never accepted here"
    if row["status"] == "trial_failed":
        return "trial failed"
    if row["status"] != "proposed":
        return f"status is {row['status']}"
    if row["trial_results"] is None or is_stale(row["trial_rules_version"], ruleset):
        return f"trial is stale: run make trial (rules are v{ruleset.version})"
    if not row["trial_results"].get("passed"):
        return "trial failed"  # belt and braces: status and results should agree
    return None


def rule_yaml(rule: dict[str, Any], note: str) -> str:
    """The tested rule as a rules.yaml entry, indented to paste under `rules:`.

    `rule` is trial_results.rule: exactly what the trial ran, so what you accept is
    what was tested (D57). Empty params (None) are left out: every rule type treats
    a missing param and None the same way. Params use flow style, like the
    hand-written rules in rules.yaml. Numbers stay quoted text ('118.99'), so the
    YAML never turns them into floats.
    """
    params = {key: value for key, value in rule["params"].items() if value is not None}
    flow = yaml.safe_dump(params, default_flow_style=True, width=1000).strip()
    lines = [
        f"  # {note}",
        f"  - name: {rule['name']}",
        f"    type: {rule['type']}",
        f"    source: {rule['source']}",
        f"    metric: {rule['metric']}",
        f"    params: {flow}",
        f"    severity: {rule['severity']}",
        f"    proposal_id: {rule['proposal_id']}",
    ]
    return "\n".join(lines) + "\n"


def trial_line(results: dict[str, Any] | None) -> str:
    """One readable line from trial_results, the same words `make trial` prints."""
    if not results:
        return "not tried"
    counts = results["counts"]
    tests = results["tests"]
    passed = tests["run"] - len(tests["failed"])
    return (
        f"fixed {counts.get('fixed', 0)} / {counts.get('issue_values', 0)}, "
        f"clean changed {counts.get('clean_changed', 0)}, "
        f"other fixed {counts.get('other_fixed', 0)}, "
        f"tests {passed}/{tests['run']} passed"
    )


def issue_after_dismiss(status: str, open_left: int) -> str:
    """The issue's status after one of its proposals is dismissed (D58).

    No open rule proposal left -> the engineer has said no to everything that could
    still be approved, so the issue is dismissed. Triage then skips it until its data
    or the rules change (dismissed_unchanged, D16). A resolved issue stays resolved:
    it has no pending values, so there is nothing left to decide.
    """
    if open_left == 0 and status in ("open", "waiting"):
        return "dismissed"
    return status


# =====================================================================================
# 2. Reads (database)
# =====================================================================================

ISSUES = """
SELECT i.id, i.status, i.pending_count, i.metric, i.failed_rule, i.sensor_type,
       i.first_seen_at, i.last_seen_at, i.last_answered_at,
       count(p.id) FILTER (WHERE p.proposal_type IS NOT NULL) AS rule_proposals,
       count(p.id) FILTER (WHERE p.status IN ('proposed', 'approved')
                             AND p.proposal_type IS NOT NULL) AS open_proposals
FROM ops.issues i
LEFT JOIN ops.rule_proposals p ON p.issue_id = i.id
WHERE i.source = %(source)s AND (%(all)s OR i.status IN ('open', 'waiting'))
GROUP BY i.id
ORDER BY i.pending_count DESC, i.id
"""

ISSUE = """
SELECT id, source, status, pending_count, metric, failed_rule, sensor_type, profile
FROM ops.issues WHERE id = %s
"""

PROPOSALS = """
SELECT p.id, p.issue_id, p.position, p.verdict, p.proposal_type, p.status,
       p.proposal, p.trial_results, p.trial_rules_version, p.trial_ran_at,
       p.deployed_rules_version, p.created_at
FROM ops.rule_proposals p
WHERE p.issue_id = %s
ORDER BY p.id
"""


def list_issues(
    conn: psycopg.Connection, source: str, everything: bool = False
) -> list[dict]:
    """The issues list (D17): open and waiting by default, most pending values first."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(ISSUES, {"source": source, "all": everything}).fetchall()


def issue_detail(
    conn: psycopg.Connection, issue_id: int, ruleset: RuleSet
) -> tuple[dict, list[dict]]:
    """One issue and its proposals, each with `blocked` (why Accept is off, or None)."""
    with conn.cursor(row_factory=dict_row) as cur:
        issue = cur.execute(ISSUE, (issue_id,)).fetchone()
        if issue is None:
            raise LookupError(f"issue {issue_id} not found")
        proposals = cur.execute(PROPOSALS, (issue_id,)).fetchall()
    for row in proposals:
        row["blocked"] = blocked_reason(row, ruleset)
        row["trial"] = trial_line(row["trial_results"])
    return issue, proposals


# =====================================================================================
# 3. Actions (database): each one is a single transaction
# =====================================================================================

# FOR UPDATE locks the proposal row until the transaction ends, so two clicks (two
# tabs, or the page and the terminal) can't both accept or dismiss the same proposal.
LOCK_PROPOSAL = """
SELECT p.id, p.issue_id, p.proposal_type, p.status, p.trial_results,
       p.trial_rules_version, i.status AS issue_status
FROM ops.rule_proposals p
JOIN ops.issues i ON i.id = p.issue_id
WHERE p.id = %s
FOR UPDATE OF p, i
"""

SET_STATUS = """
UPDATE ops.rule_proposals SET status = %s, updated_at = now() WHERE id = %s
"""

OPEN_LEFT = """
SELECT count(*) FROM ops.rule_proposals
WHERE issue_id = %s AND status IN ('proposed', 'approved') AND proposal_type IS NOT NULL
"""

SET_ISSUE = """
UPDATE ops.issues SET status = %s, updated_at = now() WHERE id = %s
"""

LOG = """
INSERT INTO ops.decision_log
    (actor, action, issue_id, proposal_id, rules_version, reason, details)
VALUES (%(actor)s, %(action)s, %(issue_id)s, %(proposal_id)s, %(rules_version)s,
        %(reason)s, %(details)s)
"""


@dataclass(frozen=True)
class Accepted:
    proposal_id: int
    issue_id: int
    yaml: str
    next_version: int


def actor() -> str:
    """Who decided: the shell user, like triage.py's manual ask."""
    return os.environ.get("USER") or "engineer"


def _locked(conn: psycopg.Connection, proposal_id: int) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(LOCK_PROPOSAL, (proposal_id,)).fetchone()
    if row is None:
        raise LookupError(f"proposal {proposal_id} not found")
    return row


def accept(
    conn: psycopg.Connection, proposal_id: int, ruleset: RuleSet, who: str
) -> Accepted:
    """Approve a tested rule and hand back its YAML. Never writes rules.yaml (D17).

    The issue stays `waiting`: nothing is fixed until the PR is merged and the gate
    runs the new rules. Raises ValueError with the blocker's text when Accept is off.
    """
    with conn.transaction():
        row = _locked(conn, proposal_id)
        blocked = blocked_reason(row, ruleset)
        if blocked:
            raise ValueError(f"proposal {proposal_id} can't be accepted: {blocked}")
        results = row["trial_results"]
        note = (
            f"v{ruleset.version + 1}: proposal {proposal_id} (issue {row['issue_id']}),"
            f" trial {trial_line(results)}"
        )
        text = rule_yaml(results["rule"], note)
        conn.execute(SET_STATUS, ("approved", proposal_id))
        conn.execute(
            LOG,
            {
                "actor": who,
                "action": "accept",
                "issue_id": row["issue_id"],
                "proposal_id": proposal_id,
                "rules_version": ruleset.version,
                "reason": None,
                "details": Jsonb({"rule": results["rule"], "yaml": text}),
            },
        )
    return Accepted(proposal_id, row["issue_id"], text, ruleset.version + 1)


def dismiss(
    conn: psycopg.Connection, proposal_id: int, reason: str, ruleset: RuleSet, who: str
) -> str:
    """Dismiss one rule proposal with a reason. Returns the issue's new status.

    The reason goes into the decision log and, through triage.py's DISMISSED query,
    into the next question to Claude, so it doesn't propose the same thing again.
    """
    reason = reason.strip()
    if not reason:
        raise ValueError("a reason is required to dismiss")
    with conn.transaction():
        row = _locked(conn, proposal_id)
        if row["proposal_type"] is None:
            raise ValueError("need more data has no rule to dismiss: ask Claude instead")
        if row["status"] not in DISMISSABLE:
            raise ValueError(f"proposal {proposal_id} is {row['status']}, not open")
        conn.execute(SET_STATUS, ("dismissed", proposal_id))
        open_left = conn.execute(OPEN_LEFT, (row["issue_id"],)).fetchone()[0]
        status = issue_after_dismiss(row["issue_status"], open_left)
        if status != row["issue_status"]:
            conn.execute(SET_ISSUE, (status, row["issue_id"]))
        conn.execute(
            LOG,
            {
                "actor": who,
                "action": "dismiss",
                "issue_id": row["issue_id"],
                "proposal_id": proposal_id,
                "rules_version": ruleset.version,
                "reason": reason,
                "details": Jsonb({"was": row["status"], "issue_now": status}),
            },
        )
    return status


def ask_claude(conn: psycopg.Connection, issue_id: int, ruleset: RuleSet) -> list:
    """One manual triage call for this issue (D16, D55). triage.py logs the ask itself.

    All of triage's skip checks still apply: a waiting issue is skipped as
    proposal_open, a dismissed one with unchanged data as dismissed_unchanged.
    """
    contract = load_contract("sensor_community_climate")
    return run_triage(conn, contract, ruleset, load_triage_config(), issue_id)


# =====================================================================================
# 4. The command (the same functions, from the terminal)
# =====================================================================================


def _print_list(rows: list[dict]) -> None:
    if not rows:
        print("no issues to review")
    for row in rows:
        print(
            f"issue {row['id']:<4} {row['status']:<9} pending {row['pending_count']:<6}"
            f" {row['metric']:<13} {row['failed_rule']:<30} {row['sensor_type']:<10}"
            f" proposals {row['open_proposals']} open / {row['rule_proposals']}"
        )


def _print_issue(issue: dict, proposals: list[dict]) -> None:
    print(
        f"issue {issue['id']}: {issue['metric']} / {issue['failed_rule']} /"
        f" {issue['sensor_type']}, {issue['status']}, pending {issue['pending_count']}"
    )
    for row in proposals:
        kind = row["proposal_type"] or "need_more_data"
        accept_text = "can accept" if row["blocked"] is None else f"no: {row['blocked']}"
        print(
            f"  #{row['id']:<4} {row['verdict']:<16} {kind:<19} {row['status']:<12}"
            f" {row['trial']}  | accept: {accept_text}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m switchyard.review")
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="open and waiting issues")
    listing.add_argument("--all", action="store_true", help="every status")
    sub.add_parser("show", help="one issue and its proposals").add_argument(
        "issue", type=int
    )
    sub.add_parser("accept", help="approve a tested rule").add_argument(
        "proposal", type=int
    )
    dismissing = sub.add_parser("dismiss", help="dismiss a proposal")
    dismissing.add_argument("proposal", type=int)
    dismissing.add_argument("--reason", required=True)
    sub.add_parser("ask", help="ask Claude about an issue now").add_argument(
        "issue", type=int
    )
    args = parser.parse_args()

    ruleset = load_rules()
    source = load_contract("sensor_community_climate").source
    try:
        with connect() as conn:
            if args.action == "list":
                _print_list(list_issues(conn, source, args.all))
            elif args.action == "show":
                _print_issue(*issue_detail(conn, args.issue, ruleset))
            elif args.action == "accept":
                done = accept(conn, args.proposal, ruleset, actor())
                print(f"proposal {done.proposal_id} approved (issue {done.issue_id}).")
                print(f"Add this under `rules:` and set `version: {done.next_version}`:")
                print()
                print(done.yaml, end="")
            elif args.action == "dismiss":
                status = dismiss(conn, args.proposal, args.reason, ruleset, actor())
                print(f"proposal {args.proposal} dismissed; issue is now {status}")
            else:
                for line in ask_claude(conn, args.issue, ruleset):
                    print(f"issue {line.issue_id}: {line.trigger} -> {line.outcome}")
    except (LookupError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
