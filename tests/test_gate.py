from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from switchyard.contracts import load_contract
from switchyard.gate import (
    Item,
    evaluate,
    latest_per_key,
    replay_items,
    route_replay,
    sensor_rows,
    split,
    to_number,
)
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
def reading(
    values,
    sensor_id=42,
    indoor=0,
    timestamp="2026-12-03 15:10:00",
    sensor_type="BME280",
    latitude=None,
    longitude=None,
):
    location = {"indoor": indoor}
    if latitude is not None:
        location["latitude"] = latitude
    if longitude is not None:
        location["longitude"] = longitude
    return {
        "timestamp": timestamp,
        "sensor": {"id": sensor_id, "sensor_type": {"name": sensor_type}},
        "location": location,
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


def make_rule(name, rule_type, metric, **params):
    return {
        "name": name,
        "type": rule_type,
        "source": "sensor_community",
        "metric": metric,
        "params": params,
        "severity": "error",
    }


def judge_with(rules, raw, value_type):
    ruleset = RuleSet.model_validate({"version": 1, "rules": rules})
    spec = CONTRACT.metrics[value_type]
    item = Item(1, "b1", "42", TS, value_type, spec.name, raw)
    steps = steps_for(ruleset, "sensor_community", spec.name)
    return evaluate(item, spec, steps, NULLS)


def test_reject_when_routes_to_rejected():
    rules = [make_rule("t_frozen", "reject_when", "temperature_c", below=-100)]
    outcome = judge_with(rules, "-145.3", "temperature")
    assert outcome.route == "rejected"
    assert outcome.reason_codes == ["reject_when"]
    assert outcome.failed_rules == ["t_frozen"]


def test_rejects_run_before_repairs():
    rules = [
        make_rule("t_shift", "linear_transform", "temperature_c", add=150),
        make_rule("t_frozen", "reject_when", "temperature_c", below=-100),
        make_rule("t_plausible", "range", "temperature_c", min=-40, max=60),
    ]
    outcome = judge_with(rules, "-145.3", "temperature")
    assert (outcome.route, outcome.failed_rules) == ("rejected", ["t_frozen"])
    assert outcome.applied_rules == []


def test_placeholder_becomes_null_and_not_null_quarantines_it():
    placeholder = make_rule(
        "h_placeholder", "placeholder_to_null", "humidity_pct", values=[118.99]
    )
    outcome = judge_with([placeholder], "118.99", "humidity")
    assert (outcome.route, outcome.applied_rules) == ("null", ["h_placeholder"])

    required = make_rule("h_required", "not_null", "humidity_pct")
    outcome = judge_with([placeholder, required], "118.99", "humidity")
    assert outcome.route == "quarantine"
    assert outcome.reason_codes == ["not_null"]
    assert outcome.failed_rules == ["h_required"]
    assert outcome.value is None


def test_pressure_unit_mix_up_is_fixed_inside_the_band_only():
    rules = [
        make_rule(
            "p_hpa_sent_as_pa",
            "linear_transform",
            "pressure_hpa",
            multiply=100,
            when_below=100,
            round_to=2,
        ),
        make_rule("p_plausible", "range", "pressure_hpa", min=870, max=1085),
    ]
    mixed_up = judge_with(rules, "1037.32995605469", "pressure")
    assert mixed_up.route == "clean"
    assert mixed_up.value == Decimal("1037.33")
    assert mixed_up.applied_rules == ["p_hpa_sent_as_pa"]

    normal = judge_with(rules, "101325", "pressure")
    assert (normal.route, normal.value) == ("clean", Decimal("1013.25"))
    assert normal.applied_rules == []


def test_value_too_large_to_round_is_left_for_the_checks():
    rules = [
        make_rule("t_round", "linear_transform", "temperature_c", round_to=2),
        make_rule("t_plausible", "range", "temperature_c", min=-40, max=60),
    ]
    outcome = judge_with(rules, "1" * 40, "temperature")
    assert (outcome.route, outcome.reason_codes) == ("quarantine", ["range"])
    assert outcome.applied_rules == []


@pytest.mark.parametrize("raw", ["", "NaN", None])
def test_null_spelling_with_not_null_quarantines(raw):
    rules = [make_rule("t_required", "not_null", "temperature_c")]
    outcome = judge_with(rules, raw, "temperature")
    assert (outcome.route, outcome.reason_codes) == ("quarantine", ["not_null"])


def test_sensor_rows_skip_indoor_missing_id_and_bad_timestamp():
    rows = [
        (1, "b1", reading([], sensor_id=7, indoor=1)),
        (2, "b1", reading([], sensor_id=None)),
        (3, "b1", reading([], sensor_id=8, timestamp="03-12-2026 15:10")),
        (4, "b1", reading([], sensor_id=42)),
    ]
    assert [row["sensor_id"] for row in sensor_rows(rows, CONTRACT)] == ["42"]


def test_sensor_rows_round_coordinates_to_two_decimals():
    rows = [(1, "b1", reading([], latitude="52.08456", longitude="-4.125"))]
    (row,) = sensor_rows(rows, CONTRACT)
    assert row["lat_rounded"] == Decimal("52.08")
    assert row["lon_rounded"] == Decimal("-4.13")
    assert row["source"] == "sensor_community"


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [("90.5", "180.01"), ("abc", "NaN"), ("", None), (True, "1e3")],
)
def test_sensor_rows_unusable_coordinates_become_null(latitude, longitude):
    rows = [(1, "b1", reading([], latitude=latitude, longitude=longitude))]
    (row,) = sensor_rows(rows, CONTRACT)
    assert (row["lat_rounded"], row["lon_rounded"]) == (None, None)


def test_sensor_rows_seen_times_and_newest_reading_wins():
    def at(time, sensor_type, latitude):
        ts = f"2026-12-03 {time}:00"
        return reading([], timestamp=ts, sensor_type=sensor_type, latitude=latitude)

    rows = [
        (5, "b2", at("15:14", "DHT22", "52.11")),
        (3, "b1", at("15:10", "BME280", "52.00")),
        (4, "b1", at("15:14", "SHT31", "52.22")),
    ]
    (row,) = sensor_rows(rows, CONTRACT)
    assert row["first_seen_at"] == datetime(2026, 12, 3, 15, 10, tzinfo=UTC)
    assert row["last_seen_at"] == datetime(2026, 12, 3, 15, 14, tzinfo=UTC)
    # same newest time from bronze 4 and 5: the highest bronze id wins
    assert (row["sensor_type"], row["lat_rounded"]) == ("DHT22", Decimal("52.11"))





# --- replay (SY-10) ---


def test_replay_items_takes_only_the_pending_metric():
    payload = reading([("temperature", "-145.3"), ("humidity", "80")])
    items = replay_items([(7, "temperature_c", "b1", payload)], CONTRACT)
    assert [(i.bronze_id, i.metric, i.raw) for i in items] == [
        (7, "temperature_c", "-145.3")
    ]


def test_route_replay_passes_rejects_and_keeps_pending():
    v2 = RuleSet.model_validate(
        {
            "version": 2,
            "rules": [
                make_rule("t_frozen", "reject_when", "temperature_c", below=-100),
                make_rule("t_plausible", "range", "temperature_c", min=-40, max=60),
                make_rule("h_physical", "range", "humidity_pct", min=0, max=100),
            ],
        }
    )
    pending = [
        (1, "temperature_c", "b1", reading([("temperature", "-145.3")])),
        (2, "humidity_pct", "b1", reading([("humidity", "118.99")])),
        # quarantined earlier by a stricter rule; passes under v2
        (3, "temperature_c", "b1", reading([("temperature", "4.2")])),
    ]
    counts = Counter()
    items = replay_items(pending, CONTRACT)
    clean, passed, failed = route_replay(items, CONTRACT, v2, counts)
    assert [row["bronze_id"] for row in clean] == [3]
    assert passed == [{"bronze_id": 3, "metric": "temperature_c", "rules_version": 2}]
    assert [(r["bronze_id"], r["status"], r["rules_version"]) for r in failed] == [
        (1, "rejected", 2),
        (2, "pending", 2),
    ]
    assert failed[0]["reason_codes"] == ["reject_when"]
    assert counts["replay_checked"] == 3
    assert counts["replay_passed"] == 1
    assert counts["replay_rejected"] == counts["replay_still_pending"] == 1
