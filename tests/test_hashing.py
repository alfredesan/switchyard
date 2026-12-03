import copy

from switchyard.hashing import record_hash

# Test fixture shaped like one Sensor.Community reading.
READING = {
    "id": 1,
    "timestamp": "2026-12-03 14:15:26",
    "sensor": {"id": 42, "sensor_type": {"name": "BME280"}},
    "sensordatavalues": [
        {"value_type": "temperature", "value": "4.20"},
        {"value_type": "humidity", "value": "81.30"},
    ],
}


def test_hash_is_sha256_hex():
    digest = record_hash(READING)
    assert len(digest) == 64
    assert all(c in "0123456789abcdef" for c in digest)


def test_key_order_gives_same_hash():
    reordered = dict(reversed(list(READING.items())))
    assert record_hash(reordered) == record_hash(READING)


def test_value_change_gives_new_hash():
    changed = copy.deepcopy(READING)
    changed["sensordatavalues"][0]["value"] = "4.21"
    assert record_hash(changed) != record_hash(READING)


def test_number_and_text_hash_the_same():
    as_text = copy.deepcopy(READING)
    as_text["id"] = "1"
    assert record_hash(as_text) == record_hash(READING)


def test_excluded_field_is_ignored():
    other = copy.deepcopy(READING)
    other["id"] = 2
    other["sensor"]["sensor_type"]["name"] = "BMP280"
    assert record_hash(other) != record_hash(READING)
    exclude = ["id", "sensor.sensor_type.name"]
    assert record_hash(other, exclude) == record_hash(READING, exclude)


def test_list_sort_setting():
    shuffled = copy.deepcopy(READING)
    shuffled["sensordatavalues"].reverse()
    assert record_hash(shuffled) != record_hash(READING)
    sort = ["sensordatavalues"]
    assert record_hash(shuffled, [], sort) == record_hash(READING, [], sort)


def test_reading_is_not_changed():
    before = copy.deepcopy(READING)
    record_hash(READING, ["id", "sensor.id"], ["sensordatavalues"])
    assert READING == before
