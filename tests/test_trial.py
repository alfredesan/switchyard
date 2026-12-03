"""Trial tests (D35, D57). Pure: no database. Bronze rows are small test fixtures."""

from collections import Counter

from switchyard.contracts import load_contract
from switchyard.gate import latest_per_key, split
from switchyard.rules.engine import RuleSet
from switchyard.trial import (
    Target,
    draft_rule,
    is_stale,
    judge,
    run_cases,
    sensor_types,
    trial,
)

CONTRACT = load_contract("sensor_community_climate")

# The two range rules the trials below lean on (same bounds as rules.yaml).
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
            },
            {
                "name": "pressure_hpa_plausible",
                "type": "range",
                "source": "sensor_community",
                "metric": "pressure_hpa",
                "params": {"min": 870, "max": 1085},
                "severity": "error",
            },
        ],
    }
)


# --- helpers ---


# Test fixture shaped like one bronze row: (id, batch_id, payload).
def reading(bronze_id, value_type, value, sensor_type="DHT22", minute=0):
    payload = {
        "timestamp": f"2026-12-03 15:{minute:02d}:00",
        "sensor": {"id": 1000 + bronze_id, "sensor_type": {"name": sensor_type}},
        "location": {"indoor": 0},
        "sensordatavalues": [{"value_type": value_type, "value": value}],
    }
    return (bronze_id, "b1", payload)


def target(
    rule,
    cases,
    metric="humidity_pct",
    sensor_type="DHT22",
    failed="humidity_pct_physical",
):
    """Proposal 5 for the issue (metric, failed rule, sensor type)."""
    proposal = {"rule": rule, "test_cases": cases}
    return Target(5, proposal, "sensor_community", metric, failed, sensor_type)


def try_it(rows, tgt):
    """The same steps _run takes, without the database."""
    items = latest_per_key(split(rows, CONTRACT, Counter(), Counter()), Counter())
    old = judge(items, CONTRACT, RULES)
    return trial(tgt, items, old, sensor_types(rows, CONTRACT), CONTRACT, RULES)


REJECT_11899 = {"type": "reject_when", "params": {"equals": ["118.99"]}}
CASE_REJECTED = {"raw_value": "118.99", "expect": "rejected"}
CASE_CLEAN = {"raw_value": "55.2", "expect": "clean", "value": "55.2"}


# --- the draft rule ---


def test_draft_rule_gets_scope_severity_name_and_id():
    rule = draft_rule(target(REJECT_11899, [CASE_REJECTED]))
    assert rule.name == "humidity_pct_reject_when_p5"
    assert (rule.source, rule.metric) == ("sensor_community", "humidity_pct")
    assert (rule.severity, rule.proposal_id) == ("error", 5)


def test_stale_when_never_tried_or_rules_version_changed():
    assert is_stale(None, RULES)
    assert is_stale(1, RULES)
    assert not is_stale(2, RULES)


# --- passing trials ---


def test_reject_fixes_the_issue_and_leaves_clean_values_alone():
    rows = [
        reading(1, "humidity", "118.99"),
        reading(2, "humidity", "118.99"),
        reading(3, "humidity", "55.2"),
        reading(4, "temperature", "4.1"),  # another metric: out of scope
    ]
    status, results = try_it(rows, target(REJECT_11899, [CASE_REJECTED, CASE_CLEAN]))
    counts = results["counts"]
    assert status == "proposed"
    assert results["passed"] is True
    assert counts["fixed"] == counts["issue_values"] == counts["fixed_to_rejected"] == 2
    assert counts["values"] == 3  # humidity only: the draft's metric
    assert counts.get("clean_changed", 0) == 0
    assert results["tests"] == {"run": 2, "failed": []}


def test_band_transform_fixes_without_touching_clean_values():
    rows = [reading(1, "humidity", "550"), reading(2, "humidity", "55.2")]
    band = {
        "type": "linear_transform",
        "params": {"multiply": "0.1", "when_above": "100"},
    }
    case = {"raw_value": "550", "expect": "clean", "value": "55.0"}
    status, results = try_it(rows, target(band, [case]))
    assert results["counts"]["fixed_to_clean"] == 1
    assert results["counts"].get("clean_changed", 0) == 0
    assert status == "proposed"


def test_values_of_another_sensor_type_count_as_other_fixed():
    rows = [
        reading(1, "humidity", "118.99"),
        reading(2, "humidity", "118.99", "BME280"),
    ]
    status, results = try_it(rows, target(REJECT_11899, [CASE_REJECTED]))
    assert results["counts"]["fixed"] == 1
    assert results["counts"]["other_fixed"] == 1
    assert status == "proposed"


def test_pressure_rule_in_silver_units_matches_raw_pa():
    rows = [
        reading(1, "pressure", "75238.66", "BME280"),
        reading(2, "pressure", "101325", "BME280"),
    ]
    # The stored answer holds a JSON number, as Claude sent it for the real issue 3.
    rule = {"type": "reject_when", "params": {"equals": [752.3866]}}
    case = {"raw_value": "75238.66", "expect": "rejected"}
    tgt = target(rule, [case], "pressure_hpa", "BME280", "pressure_hpa_plausible")
    status, results = try_it(rows, tgt)
    assert results["counts"]["fixed"] == 1
    assert results["counts"]["unchanged"] == 1
    assert status == "proposed"


# --- failing trials ---


def test_transform_that_moves_a_clean_value_fails_the_trial():
    rows = [reading(1, "humidity", "550"), reading(2, "humidity", "55.2")]
    divide = {"type": "linear_transform", "params": {"multiply": "0.1"}}
    case = {"raw_value": "550", "expect": "clean", "value": "55"}
    status, results = try_it(rows, target(divide, [case]))
    assert results["counts"]["fixed"] == 1
    assert results["counts"]["clean_changed"] == 1  # 55.2 became 5.52
    assert status == "trial_failed"


def test_failing_test_case_fails_the_trial_and_is_recorded():
    rows = [reading(1, "humidity", "118.99")]
    wrong = {"raw_value": "118.99", "expect": "quarantine"}
    status, results = try_it(rows, target(REJECT_11899, [wrong]))
    assert status == "trial_failed"
    expected = {**wrong, "got": "rejected", "got_value": "118.99"}
    assert results["tests"]["failed"] == [expected]


def test_fixing_nothing_fails_the_trial():
    rows = [reading(1, "humidity", "118.99")]
    other = {"type": "reject_when", "params": {"equals": ["-6.00"]}}
    case = {"raw_value": "-6.00", "expect": "rejected"}
    status, results = try_it(rows, target(other, [case]))
    assert results["counts"].get("fixed", 0) == 0
    assert status == "trial_failed"


def test_case_written_in_silver_units_fails_for_pressure():
    rule = draft_rule(target(REJECT_11899, []))  # any draft; the case is what's tested
    draft = RuleSet(version=2, rules=[*RULES.rules, rule])
    case = {"raw_value": "752.3866", "expect": "rejected"}  # hPa, but raw is Pa
    failures = run_cases([case], "pressure_hpa", CONTRACT, draft)
    assert failures[0]["got"] == "quarantine"
