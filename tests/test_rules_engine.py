from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from switchyard.rules.engine import (
    REGISTRY,
    RuleSet,
    check_not_null,
    check_range,
    linear_transform,
    load_rules,
    placeholder_to_null,
    reject_when,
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


def rule(rule_type_name, severity="error", **params):
    return {
        "name": f"t_{rule_type_name}",
        "type": rule_type_name,
        "source": "sensor_community",
        "metric": "temperature_c",
        "params": params,
        "severity": severity,
    }


def params_for(name, **params):
    return REGISTRY[name].params.model_validate(params)


@pytest.mark.parametrize(
    ("name", "stage"),
    [
        ("reject_when", "reject"),
        ("placeholder_to_null", "numeric_repair"),
        ("linear_transform", "numeric_repair"),
        ("not_null", "check"),
    ],
)
def test_new_types_are_registered_error_only(name, stage):
    assert REGISTRY[name].stage == stage
    assert REGISTRY[name].severities == ("error",)


def test_range_allows_error_and_warn():
    assert REGISTRY["range"].severities == ("error", "warn")


def test_registering_with_unknown_or_no_severities_fails():
    with pytest.raises(ValueError):
        rule_type("t_bad_sev", stage="check", params=BaseModel, severities=("info",))
    with pytest.raises(ValueError):
        rule_type("t_no_sev", stage="check", params=BaseModel, severities=())


def test_severity_guard():
    with pytest.raises(ValidationError, match="allows severity"):
        ruleset(rule("not_null", severity="warn"))
    with pytest.raises(ValidationError, match="allows severity"):
        ruleset(rule("reject_when", severity="warn", below=-100))
    assert ruleset(range_rule(severity="warn", min=-20)).rules[0].severity == "warn"


def test_reject_when_bounds_are_strict():
    params = params_for("reject_when", below=-100, above=100)
    assert reject_when(Decimal("-100.01"), params)
    assert reject_when(Decimal("100.01"), params)
    assert not reject_when(Decimal(-100), params)
    assert not reject_when(Decimal(100), params)


def test_reject_when_equals_matches_numerically():
    params = params_for("reject_when", equals=["118.99"])
    assert reject_when(Decimal("118.990"), params)
    assert not reject_when(Decimal("118.98"), params)


@pytest.mark.parametrize(
    "params", [{}, {"below": 10, "above": 0}, {"equals": []}, {"other": 1}]
)
def test_reject_when_bad_params_fail(params):
    with pytest.raises(ValidationError):
        ruleset(rule("reject_when", **params))


def test_placeholder_to_null():
    params = params_for("placeholder_to_null", values=["118.99"])
    assert placeholder_to_null(Decimal("118.990"), params) is None
    assert placeholder_to_null(Decimal("80.5"), params) == Decimal("80.5")
    with pytest.raises(ValidationError):
        ruleset(rule("placeholder_to_null", values=[]))


def test_linear_transform_fixes_values_inside_the_band_only():
    params = params_for("linear_transform", multiply=100, when_below=100, round_to=2)
    fixed = linear_transform(Decimal("10.3732995605469"), params)
    assert fixed == Decimal("1037.33")
    assert str(fixed) == "1037.33"
    assert linear_transform(Decimal("1013.25"), params) == Decimal("1013.25")


def test_linear_transform_add_only_and_band_bounds_are_strict():
    params = params_for("linear_transform", add="-273.15", when_above=200)
    assert linear_transform(Decimal("283.15"), params) == Decimal("10.00")
    assert linear_transform(Decimal(200), params) == Decimal(200)


def test_linear_transform_rounds_half_away_from_zero():
    params = params_for("linear_transform", round_to=2)
    assert linear_transform(Decimal("-2.345"), params) == Decimal("-2.35")
    assert linear_transform(Decimal("2.345"), params) == Decimal("2.35")


def test_linear_transform_leaves_a_value_too_large_to_round():
    params = params_for("linear_transform", multiply=100, round_to=2)
    huge = Decimal("1" * 40)
    assert linear_transform(huge, params) == huge


@pytest.mark.parametrize(
    "params",
    [
        {"multiply": 0},
        {},
        {"multiply": 1, "add": 0},
        {"multiply": 100, "when_above": 100, "when_below": 100},
        {"multiply": 100, "when_above": 200, "when_below": 100},
        {"round_to": 11},
    ],
)
def test_linear_transform_bad_params_fail(params):
    with pytest.raises(ValidationError):
        ruleset(rule("linear_transform", **params))


def test_not_null():
    params = params_for("not_null")
    assert not check_not_null(None, params)
    assert check_not_null(Decimal(0), params)
    with pytest.raises(ValidationError):
        ruleset(rule("not_null", strict=True))
