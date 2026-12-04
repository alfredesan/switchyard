"""Review tests (D17, D35, D58). Pure: no database. Proposal rows are small fixtures."""

from pathlib import Path

import pytest

from switchyard.gate import proposal_ids
from switchyard.review import (
    blocked_reason,
    issue_after_dismiss,
    rule_yaml,
    trial_line,
)
from switchyard.rules.engine import REGISTRY, Rule, RuleSet, load_rules

RULES_FILE = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RULES = load_rules(RULES_FILE)

# The rule the trial stores in trial_results.rule (Rule.model_dump(mode="json")):
# Decimals are text, and params Claude left empty are None.
TESTED = {
    "name": "humidity_pct_reject_when_p2",
    "type": "reject_when",
    "source": "sensor_community",
    "metric": "humidity_pct",
    "params": {"below": None, "above": None, "equals": ["118.99", "-6.00"]},
    "severity": "error",
    "proposal_id": 2,
}

RESULTS = {
    "rule": TESTED,
    "counts": {"fixed": 56, "issue_values": 56, "other_fixed": 5, "unchanged": 9},
    "tests": {"run": 3, "failed": []},
    "passed": True,
}


def row(**changes):
    """A proposal row as review.py reads it; by default one that may be accepted."""
    base = {
        "proposal_type": "tier1_config",
        "status": "proposed",
        "trial_results": RESULTS,
        "trial_rules_version": RULES.version,
    }
    return {**base, **changes}


# --- blocked_reason: when Accept is off (D17) ---


def test_a_fresh_passed_tier1_trial_can_be_accepted():
    assert blocked_reason(row(), RULES) is None


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"proposal_type": None}, "need more data"),
        ({"proposal_type": "tier2_new_primitive"}, "tier 2"),
        ({"status": "trial_failed"}, "trial failed"),
        ({"status": "approved"}, "status is approved"),
        ({"status": "deployed"}, "status is deployed"),
        ({"trial_results": None, "trial_rules_version": None}, "stale"),
        ({"trial_rules_version": RULES.version - 1}, "stale"),
        ({"trial_results": {**RESULTS, "passed": False}}, "trial failed"),
    ],
)
def test_accept_is_blocked(changes, words):
    assert words in blocked_reason(row(**changes), RULES)


def test_tier2_wins_over_a_failed_status():
    # The first blocker is named: tier 2 code is never accepted, whatever its status.
    tier2_failed = row(proposal_type="tier2_new_primitive", status="trial_failed")
    found = blocked_reason(tier2_failed, RULES)
    assert found.startswith("tier 2")


# --- rule_yaml: what you accept is what was tested (D57) ---


def test_yaml_pastes_into_rules_file_and_loads_as_the_tested_rule(tmp_path):
    # Whatever version rules.yaml is at today, accepting means "paste, then bump by 1".
    now, after = RULES.version, RULES.version + 1
    # An id no real rules.yaml uses, so the paste never repeats a merged rule's name.
    tested_rule = {**TESTED, "name": "humidity_pct_reject_when_p999", "proposal_id": 999}
    text = rule_yaml(tested_rule, f"v{after}: proposal 999 (issue 2)")
    current = RULES_FILE.read_text(encoding="utf-8")
    pasted = current.replace(f"version: {now}", f"version: {after}")
    path = tmp_path / "rules.yaml"
    path.write_text(pasted + text, encoding="utf-8")

    ruleset = load_rules(path)

    assert ruleset.version == after
    pasted_rule, tested = ruleset.rules[-1], Rule.model_validate(tested_rule)
    # Same scope, severity, name and id ...
    skip = {"params"}
    assert pasted_rule.model_dump(exclude=skip) == tested.model_dump(exclude=skip)
    # ... and the same params once the engine reads them (None = left out).
    check = REGISTRY[tested.type].params.model_validate
    assert check(pasted_rule.params) == check(tested.params)


def test_yaml_matches_the_hand_written_style():
    text = rule_yaml(TESTED, "note")
    assert "    params: {equals: ['118.99', '-6.00']}\n" in text
    assert "null" not in text  # empty params are left out
    assert text.startswith("  # note\n  - name: humidity_pct_reject_when_p2\n")


def test_trial_line_reads_like_make_trial():
    assert trial_line(RESULTS) == (
        "fixed 56 / 56, clean changed 0, other fixed 5, tests 3/3 passed"
    )
    assert trial_line(None) == "not tried"


# --- issue_after_dismiss (D58) ---


@pytest.mark.parametrize(
    ("status", "open_left", "after"),
    [
        ("waiting", 0, "dismissed"),
        ("open", 0, "dismissed"),
        ("waiting", 1, "waiting"),
        ("resolved", 0, "resolved"),
        ("dismissed", 0, "dismissed"),
    ],
)
def test_issue_after_dismiss(status, open_left, after):
    assert issue_after_dismiss(status, open_left) == after


# --- gate: which proposals the running rules carry (D35) ---


def test_proposal_ids_come_from_the_running_rules():
    hand_written = [rule for rule in RULES.rules if rule.proposal_id is None]
    assert proposal_ids(RuleSet(version=9, rules=hand_written)) == []
    learned = [*hand_written, Rule.model_validate({**TESTED, "proposal_id": 7})]
    assert proposal_ids(RuleSet(version=9, rules=learned)) == [7]
