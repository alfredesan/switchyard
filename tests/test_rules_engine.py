from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from switchyard.rules.engine import (
    REGISTRY,
    RuleSet,
    check_range,
    load_rules,
    rule_type,
    steps_for,
)


def ruleset(*rules, version=1):
    return RuleSet.model_validate({"version": version, "rules": list(rules)})


def range_rule(name="t_range", severity="error", **params):
    return {
        "name": name,
        "type": "range",
        "source": "sensor_community",
        "metric": "temperature_c",
        "params": params or {"min": -40, "max": 60},
        "severity": severity,
    }


def test_range_is_registered_as_a_check():
    assert REGISTRY["range"].stage == "check"


def test_registering_a_type_twice_fails():
    with pytest.raises(ValueError):
        rule_type("range", stage="check", params=BaseModel)(lambda value, params: True)


def test_repo_rules_file_is_valid():
    rules = load_rules()
    assert rules.version >= 1
    assert all(rule.type in REGISTRY for rule in rules.rules)


def test_unknown_type_fails():
    with pytest.raises(ValidationError, match="unknown rule type"):
        ruleset({**range_rule(), "type": "guess"})


def test_bad_params_fail():
    with pytest.raises(ValidationError):
        ruleset(range_rule(min=10, max=0))
    with pytest.raises(ValidationError):
        ruleset({**range_rule(), "params": {"low": 1}})


def test_duplicate_names_fail():
    with pytest.raises(ValidationError, match="used twice"):
        ruleset(range_rule(), range_rule())


def test_range_bounds_are_inclusive_and_null_passes():
    params = REGISTRY["range"].params.model_validate({"min": -40, "max": 60})
    assert check_range(Decimal(-40), params)
    assert check_range(Decimal(60), params)
    assert not check_range(Decimal("60.01"), params)
    assert not check_range(Decimal("-145.3"), params)
    assert check_range(None, params)


def test_steps_for_filters_by_source_and_metric():
    rules = ruleset(range_rule(), {**range_rule("h_range"), "metric": "humidity_pct"})
    steps = steps_for(rules, "sensor_community", "temperature_c")
    assert [step.name for step in steps["check"]] == ["t_range"]
    assert steps_for(rules, "other_source", "temperature_c")["check"] == []
