import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from switchyard.ai.answer import NeedMoreData, Tier1, parse_answer
from switchyard.ai.checks import IssueState, Usage, skip_reason, trigger_for
from switchyard.ai.config import TriageConfig
from switchyard.ai.prompt import (
    ExampleRow,
    IssueView,
    allowed_types,
    build_request,
    fingerprint,
    pick_examples,
)
from switchyard.contracts import load_contract
from switchyard.rules.engine import RuleSet

CONTRACT = load_contract("sensor_community_climate")
HUMIDITY = CONTRACT.metrics["humidity"]
TS = datetime(2026, 12, 3, 15, 10, tzinfo=UTC)
CONFIG = TriageConfig.model_validate(
    {
        "model": "claude-haiku-5-5",
        "price_per_mtok": {"input": "0.10", "output": "0.50"},
        "max_output_tokens": 2000,
        "timeout_seconds": 60,
        "first_call": {"min_values": 5, "min_pulls": 2},
        "budget": {"calls_per_day": 50, "usd_per_day": "0.50"},
        "prompt": {
            "examples": 15,
            "clean_samples": 5,
            "value_chars": 50,
            "max_chars": 32000,
        },
    }
)
RULES = RuleSet.model_validate(
    {
        "version": 2,
        "rules": [
            {
                "name": "humidity_pct_physical",
                "type": "range",
                "source": "sensor_community",
                "metric": "humidity_pct",
                "params": {"min": 0, "max": 100},
                "severity": "error",
            }
        ],
    }
)


# --- answer (D15): anything invalid becomes NEED_MORE_DATA ---


def tier1(**changes):
    proposal = {
        "proposal_type": "tier1_config",
        "verdict": "REJECT_RULE",
        "rule": {"type": "reject_when", "params": {"equals": ["118.99"]}},
        "summary": "118.99 is the sensor's error code",
        "test_cases": [{"raw_value": "118.99", "expect": "rejected"}],
        "confidence": "high",
        "risks": "a real 118.99 would be lost, but humidity can't exceed 100",
    }
    return {**proposal, **changes}


def answer(*proposals):
    return {
        "problem_kind": "PLACEHOLDER",
        "explanation": "HTU21D sends 118.99 when it fails to read.",
        "proposals": list(proposals) or [tier1()],
    }


def test_valid_tier1_answer_is_kept():
    parsed, error = parse_answer(json.dumps(answer()))
    assert error is None
    assert isinstance(parsed.proposals[0], Tier1)


def test_tier2_and_need_more_data_are_valid():
    tier2 = {
        "proposal_type": "tier2_new_primitive",
        "verdict": "TRANSFORM_RULE",
        "function": "def fix(v): return v",
        "pytest": "def test_fix(): assert fix(1) == 1",
        "summary": "needs a new type",
        "confidence": "low",
        "risks": "untested",
    }
    missing = {"proposal_type": "need_more_data", "verdict": "NEED_MORE_DATA",
               "missing": "more pulls"}
    parsed, error = parse_answer(answer(tier2, missing))
    assert error is None
    assert len(parsed.proposals) == 2


@pytest.mark.parametrize(
    "raw",
    [
        "not json at all",
        answer(tier1(rule={"type": "drop_table", "params": {}})),
        answer(tier1(rule={"type": "reject_when", "params": {}})),
        answer(tier1(verdict="TRANSFORM_RULE")),
        answer(tier1(confidence=0.9)),
        answer(tier1(surprise="extra field")),
        answer(tier1(), tier1(), tier1(), tier1()),
        {**answer(), "problem_kind": "ALIENS"},
    ],
)
def test_invalid_answers_become_need_more_data(raw):
    parsed, error = parse_answer(raw if isinstance(raw, str) else json.dumps(raw))
    assert error is not None
    assert [type(p) for p in parsed.proposals] == [NeedMoreData]
    assert parsed.proposals[0].verdict == "NEED_MORE_DATA"


# --- prompt (D34, D36, D39) ---

PROFILE = {
    "count": 40,
    "top_values": [{"raw_value": "118.99", "count": 40}],
    "pass_share": {"/10": "1.0000"},
    "gate_run_id": 9,
    "snapshot_bronze_id": 9520,
    "rules_version": 2,
}
ISSUE = IssueView("sensor_community", "humidity_pct", "humidity_pct_physical",
                  "HTU21D", 40, PROFILE)


def rows(n=40):
    return [
        ExampleRow(1000 + i, str(70000 + i % 4), TS + timedelta(minutes=i), "118.99",
                   {"temperature_c": "5.1"})
        for i in range(n)
    ]


def build(issue=ISSUE, example_rows=None, clean=("55.2", "61.0")):
    return build_request(issue, HUMIDITY, RULES, example_rows or rows(), list(clean),
                         [], CONFIG)


def test_same_data_gives_the_same_fingerprint():
    first, _ = build()
    again, _ = build(example_rows=list(reversed(rows())))
    assert fingerprint(first) == fingerprint(again)


def test_gate_run_stamp_does_not_change_the_fingerprint():
    later = IssueView(**{**ISSUE.__dict__, "profile": {**PROFILE, "gate_run_id": 10}})
    assert fingerprint(build()[0]) == fingerprint(build(issue=later)[0])


def test_changed_data_changes_the_fingerprint():
    first = pick_examples(rows(), "humidity_pct", 15)[0]
    changed = [
        ExampleRow(r.bronze_id, r.sensor_id, r.reading_ts, "-6.00", r.packet)
        if r.bronze_id == first.bronze_id else r
        for r in rows()
    ]
    assert fingerprint(build()[0]) != fingerprint(build(example_rows=changed)[0])


def test_examples_are_a_fixed_shuffle_in_time_order():
    picked = pick_examples(rows(), "humidity_pct", 15)
    assert len(picked) == 15
    assert picked == pick_examples(list(reversed(rows())), "humidity_pct", 15)
    assert [r.reading_ts for r in picked] == sorted(r.reading_ts for r in picked)
    assert [r.bronze_id for r in picked] != [1000 + i for i in range(15)]


def test_request_holds_aliases_not_sensor_ids_or_the_stamp():
    request, names = build()
    content = request["messages"][0]["content"]
    assert set(names.values()) <= {"S1", "S2", "S3", "S4"}
    assert not any(real in content for real in names)
    assert "9520" not in content and "gate_run_id" not in content


def test_long_values_are_cut_and_size_is_capped():
    long_rows = [ExampleRow(1, "70000", TS, "x" * 80, {"temperature_c": "y" * 80})]
    content = build(example_rows=long_rows)[0]["messages"][0]["content"]
    assert "x" * 50 in content and "x" * 51 not in content
    assert "y" * 51 not in content
    small = CONFIG.model_copy(update={"prompt": CONFIG.prompt.model_copy(
        update={"max_chars": 1000})})
    with pytest.raises(ValueError, match="too large"):
        build_request(ISSUE, HUMIDITY, RULES, rows(), [], [], small)


def test_allowed_types_are_the_ones_a_verdict_can_use():
    assert [t["type"] for t in allowed_types()] == [
        "linear_transform", "placeholder_to_null", "range", "reject_when"]


# --- checks (D16) ---


def state(status="open", count=5, pulls=2, version=None, answered=None):
    return IssueState(status, count, pulls, version, answered)


def usage(open_proposals=0, seen=False, calls=0, usd="0"):
    return Usage(open_proposals, seen, calls, Decimal(usd))


def test_first_call_needs_five_values_over_two_pulls():
    assert trigger_for(state(), 2, CONFIG) == "auto"
    assert trigger_for(state(count=4), 2, CONFIG) is None
    assert trigger_for(state(pulls=1), 2, CONFIG) is None
    assert trigger_for(state(status="waiting"), 2, CONFIG) is None


def test_re_ask_only_after_a_rules_change():
    assert trigger_for(state(count=50, version=2, answered=5), 2, CONFIG) is None
    assert trigger_for(state(version=2, answered=5), 3, CONFIG) == "rules_change"


def test_skips_follow_d16_order():
    assert skip_reason(state(), 2, usage(open_proposals=1, seen=True), CONFIG) == (
        "proposal_open")
    dismissed = state(status="dismissed", version=2, answered=5)
    assert skip_reason(dismissed, 2, usage(seen=True), CONFIG) == "dismissed_unchanged"
    grown = state(status="dismissed", count=9, version=2, answered=5)
    assert skip_reason(grown, 2, usage(seen=True), CONFIG) == "same_fingerprint"
    assert skip_reason(state(), 2, usage(calls=50), CONFIG) == "budget"
    assert skip_reason(state(), 2, usage(usd="0.50"), CONFIG) == "budget"
    assert skip_reason(state(), 2, usage(calls=49, usd="0.49"), CONFIG) is None
