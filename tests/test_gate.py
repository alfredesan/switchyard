from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from switchyard.contracts import load_contract
from switchyard.gate import Item, evaluate, latest_per_key, split, to_number
from switchyard.rules.engine import RuleSet, steps_for

CONTRACT = load_contract("sensor_community_climate")
NULLS = set(CONTRACT.null_spellings)
TS = datetime(2026, 12, 3, 15, 10, tzinfo=UTC)


def range_rule(name, metric, severity="error", **params):
    return {
        "name": name,
        "type": "range",
        "source": "sensor_community",
        "metric": metric,
        "params": params,
        "severity": severity,
    }


RULES = RuleSet.model_validate(
    {
        "version": 1,
        "rules": [
            range_rule("t_plausible", "temperature_c", min=-40, max=60),
            range_rule("t_cold_warn", "temperature_c", severity="warn", min=-20),
            range_rule("p_plausible", "pressure_hpa", min=870, max=1085),
        ],
    }
)




def judge(raw, value_type="temperature", sensor_id="42", reading_ts=TS):
    spec = CONTRACT.metrics[value_type]
    item = Item(1, "b1", sensor_id, reading_ts, value_type, spec.name, raw)
    return evaluate(item, spec, steps_for(RULES, "sensor_community", spec.name), NULLS)


# Test fixture shaped like one Sensor.Community reading.
def reading(values, sensor_id=42, indoor=0, timestamp="2026-12-03 15:10:00"):
    return {
        "timestamp": timestamp,
        "sensor": {"id": sensor_id, "sensor_type": {"name": "BME280"}},
        "location": {"indoor": indoor},
        "sensordatavalues": [{"value_type": t, "value": v} for t, v in values],
    }


def test_clean_value_goes_to_silver():
    outcome = judge("4.20")
    assert outcome.route == "clean"
    assert outcome.value == Decimal("4.20")
    assert outcome.warnings == []


def test_error_check_quarantines_with_reasons():
    outcome = judge("-145.3")
    assert outcome.route == "quarantine"
    assert outcome.reason_codes == ["range"]
    assert outcome.failed_rules == ["t_plausible"]
    assert outcome.value == Decimal("-145.3")


def test_warn_check_lets_value_in_with_warning():
    outcome = judge("-25.0")
    assert (outcome.route, outcome.warnings) == ("clean", ["t_cold_warn"])





@pytest.mark.parametrize(
    "raw", ["Infinity", "-inf", "12 ", "1_0", "1e3", "abc", "4,2", True]
)
def test_cast_rejects_non_numbers(raw):
    outcome = judge(raw)
    assert (outcome.route, outcome.reason_codes) == ("quarantine", ["not_a_number"])


@pytest.mark.parametrize("raw", ["", "null", "None", "nan", "NaN", None])
def test_null_spellings_are_skipped(raw):
    assert judge(raw).route == "null"


def test_pressure_is_scaled_from_pa_before_rules():
    assert judge("101325.00", "pressure").value == Decimal("1013.25")
    stuck = judge("59700.00", "pressure")
    assert (stuck.route, stuck.value) == ("quarantine", Decimal(597))


def test_missing_key_part_quarantines():
    assert judge("4.20", sensor_id=None).reason_codes == ["missing_key"]
    assert judge("4.20", reading_ts=None).reason_codes == ["missing_key"]


def test_to_number_keeps_exact_decimals():
    assert to_number("-0.10") == Decimal("-0.10")
    assert to_number(".5") == Decimal("0.5")



def test_split_skips_indoor_and_ignored_types_and_flags_new_types():
    mixed = [("temperature", "4.2"), ("pressure_at_sealevel", "1"), ("rain", "3")]
    rows = [
        (1, "b1", reading(mixed)),
        (2, "b1", reading([("temperature", "5.0")], sensor_id=7, indoor=1)),
    ]
    stats, new_types = Counter(), Counter()
    items = split(rows, CONTRACT, stats, new_types)
    assert [(i.bronze_id, i.metric, i.sensor_id) for i in items] == [
        (1, "temperature_c", "42")
    ]
    assert stats["indoor_readings"] == 1
    assert new_types == Counter({"rain": 1})


def test_twins_latest_bronze_id_wins():
    rows = [
        (10, "b1", reading([("temperature", "4.2"), ("humidity", "80")])),
        (11, "b1", reading([("temperature", "4.4")])),
    ]
    stats = Counter()
    items = latest_per_key(split(rows, CONTRACT, stats, Counter()), stats)
    by_metric = {i.metric: (i.bronze_id, i.raw) for i in items}
    assert by_metric == {"temperature_c": (11, "4.4"), "humidity_pct": (10, "80")}
    assert stats["twins_dropped"] == 1
