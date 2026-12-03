import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from switchyard.contracts import load_contract
from switchyard.issues import (
    Stamp,
    group,
    pending_values,
    plan_writes,
    profile,
    spread,
    top_values,
)
from switchyard.rules.engine import RuleSet

CONTRACT = load_contract("sensor_community_climate")
TS = datetime(2026, 12, 3, 15, 10, tzinfo=UTC)
STAMP = Stamp(gate_run_id=7, snapshot_bronze_id=1234, rules_version=2)
SENSOR_ID = "987654"


def range_rule(name, metric, **params):
    return {
        "name": name,
        "type": "range",
        "source": "sensor_community",
        "metric": metric,
        "params": params,
        "severity": "error",
    }


RULES = RuleSet.model_validate(
    {
        "version": 2,
        "rules": [
            range_rule("temperature_c_plausible", "temperature_c", min=-40, max=60),
            range_rule("humidity_pct_physical", "humidity_pct", min=0, max=100),
            range_rule("pressure_hpa_plausible", "pressure_hpa", min=870, max=1085),
        ],
    }
)


def payload(sensor_type="BME280"):
    sensor = {"id": int(SENSOR_ID)}
    if sensor_type is not None:
        sensor["sensor_type"] = {"name": sensor_type}
    return {"timestamp": "2026-12-03 15:10:00", "sensor": sensor, "location": {}}


# Test fixture shaped like one quarantine row joined to its bronze payload.
def row(
    raw,
    parsed=None,
    metric="humidity_pct",
    failed_rules=("humidity_pct_physical",),
    reason_codes=("range",),
    sensor_id=SENSOR_ID,
    reading_ts=TS,
    batch_id="b1",
    sensor_type="BME280",
):
    return (
        "sensor_community",
        metric,
        sensor_id,
        reading_ts,
        raw,
        None if parsed is None else Decimal(parsed),
        list(reason_codes),
        list(failed_rules),
        batch_id,
        payload(sensor_type),
    )


def values(rows):
    return pending_values(rows, CONTRACT)


def build(rows):
    return profile(values(rows), CONTRACT, RULES, STAMP)


# --- key ---


def test_key_joins_failed_rules_in_order():
    [value] = values([row("118.99", failed_rules=("b_rule", "a_rule"))])
    assert value.failed_rule == "b_rule+a_rule"
    assert value.key == ("sensor_community", "humidity_pct", "b_rule+a_rule", "BME280")


def test_key_without_failed_rules_uses_reason_code():
    [value] = values([row("abc", failed_rules=(), reason_codes=("not_a_number",))])
    assert value.failed_rule == "not_a_number"


def test_missing_sensor_type_is_unknown():
    [value] = values([row("118.99", sensor_type=None)])
    assert value.sensor_type == "unknown"


def test_every_value_lands_in_exactly_one_group():
    rows = [
        row("118.99"),
        row("118.99", sensor_type="DHT22"),
        row("-6", parsed="-6"),
        row("abc", failed_rules=(), reason_codes=("not_a_number",)),
        row("1037", parsed="10.37", metric="pressure_hpa",
            failed_rules=("pressure_hpa_plausible",)),
    ]
    groups = group(values(rows))
    assert len(groups) == 4
    assert sum(len(members) for members in groups.values()) == len(rows)
    members = [id(v) for g in groups.values() for v in g]
    assert len(members) == len(set(members))


# --- top values ---


def test_top_values_order_and_ties():
    rows = [row("3"), row("1"), row("2"), row("2"), row(None), row("1")]
    assert top_values(values(rows)) == [
        {"raw_value": "1", "count": 2},
        {"raw_value": "2", "count": 2},
        {"raw_value": None, "count": 1},
        {"raw_value": "3", "count": 1},
    ]


def test_top_values_cap_at_ten():
    rows = [row(str(n)) for n in range(15)] + [row("14")]
    top = top_values(values(rows))
    assert len(top) == 10
    assert top[0] == {"raw_value": "14", "count": 2}
    # ties by raw value as text
    assert [t["raw_value"] for t in top[1:]] == ["0", "1", "10", "11", "12", "13",
                                                 "2", "3", "4"]


# --- min / median / max ---


def test_spread_odd_count():
    rows = [row("x", parsed=p) for p in ("118.99", "-6", "101.5")]
    assert spread(values(rows)) == {"min": "-6", "median": "101.5", "max": "118.99"}


def test_spread_even_count_is_mean_of_middle_two():
    rows = [row("x", parsed=p) for p in ("118.99", "-6", "101.5", "200.25")]
    assert spread(values(rows)) == {"min": "-6", "median": "110.245", "max": "200.25"}


def test_spread_ignores_nulls_and_is_all_null_without_numbers():
    assert spread(values([row("abc")])) == {"min": None, "median": None, "max": None}
    assert spread(values([row("abc"), row("5", parsed="0.0000001")]))["min"] == (
        "0.0000001"
    )


# --- pass share ---


def test_pressure_in_hpa_passes_only_at_x100():
    rows = [
        row("1037", parsed="10.37", metric="pressure_hpa",
            failed_rules=("pressure_hpa_plausible",))
    ]
    assert build(rows)["pass_share"] == {
        "/10": "0.0000",
        "/100": "0.0000",
        "x10": "0.0000",
        "x100": "1.0000",
    }


def test_humidity_passes_at_divisions_only():
    assert build([row("118.99", parsed="118.99")])["pass_share"] == {
        "/10": "1.0000",
        "/100": "1.0000",
        "x10": "0.0000",
        "x100": "0.0000",
    }


def test_pass_share_rounds_half_up_to_four_places():
    # 2 of 3 pass at /10: 0.66666... -> 0.6667; 1 of 3 at x10 -> 0.3333
    rows = [row("118.99"), row("-6"), row("5")]
    shares = build(rows)["pass_share"]
    assert shares["/10"] == "0.6667"
    assert shares["x10"] == "0.3333"


def test_not_a_number_group_has_null_shares_and_spread():
    rows = [
        row("abc", failed_rules=(), reason_codes=("not_a_number",)),
        row("NaN", failed_rules=(), reason_codes=("not_a_number",)),
    ]
    built = build(rows)
    assert built["pass_share"] == {"/10": None, "/100": None, "x10": None, "x100": None}
    assert (built["min"], built["median"], built["max"]) == (None, None, None)


# --- profile ---


def test_profile_counts_and_stamp():
    rows = [
        row("118.99", batch_id="b1", reading_ts=TS),
        row("118.99", batch_id="b2", reading_ts=TS + timedelta(minutes=5),
            sensor_id="111"),
        row("120", batch_id="b2", reading_ts=TS - timedelta(minutes=5)),
    ]
    built = build(rows)
    assert built["count"] == 3
    assert built["sensors"] == 2
    assert built["pulls"] == 2
    assert built["first_seen"] == "2026-12-03T15:05:00+00:00"
    assert built["last_seen"] == "2026-12-03T15:15:00+00:00"
    assert (built["gate_run_id"], built["snapshot_bronze_id"], built["rules_version"]) == (
        7, 1234, 2
    )


def test_profile_holds_no_sensor_id():
    built = build([row("118.99", parsed="118.99"), row("-6", parsed="-6")])
    assert SENSOR_ID not in json.dumps(built)


def test_profile_does_not_depend_on_row_order():
    rows = [
        row("118.99", parsed="118.99", batch_id="b1"),
        row("-6", parsed="-6", batch_id="b2", reading_ts=TS + timedelta(minutes=1)),
        row("118.99", parsed="118.99", batch_id="b3", sensor_id="111"),
        row("101", parsed="101", batch_id="b1", reading_ts=TS - timedelta(minutes=1)),
    ]
    assert json.dumps(build(rows)) == json.dumps(build(list(reversed(rows))))


# --- writes ---


def issue(key, status, count, prof, issue_id):
    return {"id": issue_id, "status": status, "pending_count": count, "profile": prof}


def test_plan_writes_statuses_and_counts():
    a, b, c, d, e, f = (("s", "m", rule, "t") for rule in "abcdef")
    new = {"pending_count": 1, "profile": {"count": 1}}
    current = {a: new, b: new, c: new, d: new}
    existing = {
        b: issue(b, "resolved", 0, {"count": 1}, 2),   # reopened
        c: issue(c, "waiting", 1, {"count": 1}, 3),    # unchanged
        d: issue(d, "dismissed", 5, {"count": 5}, 4),  # updated, keeps dismissed
        e: issue(e, "open", 3, {"count": 3}, 5),       # resolved
        f: issue(f, "resolved", 0, {"count": 2}, 6),   # already resolved: untouched
    }
    plan = plan_writes(current, existing)
    assert [r["status"] for r in plan.inserts] == ["open"]
    assert {r["id"]: r["status"] for r in plan.updates} == {2: "open", 4: "dismissed"}
    assert plan.resolves == [5]
    assert dict(plan.counts) == {
        "created": 1, "reopened": 1, "unchanged": 1, "updated": 1, "resolved": 1
    }


def test_plan_writes_second_run_changes_nothing():
    key = ("s", "m", "r", "t")
    current = {key: {"pending_count": 2, "profile": {"count": 2}}}
    existing = {key: issue(key, "open", 2, {"count": 2}, 1)}
    plan = plan_writes(current, existing)
    assert (plan.inserts, plan.updates, plan.resolves) == ([], [], [])
