from decimal import Decimal
from types import SimpleNamespace

import anthropic

from switchyard.ai.adapter import ask, cost, output_schema
from switchyard.ai.answer import Answer, NeedMoreData, parse_answer
from switchyard.ai.config import load_triage_config
from switchyard.contracts import load_contract
from switchyard.triage import packet, proposal_rows, restore_aliases, status_after

CONFIG = load_triage_config()
CONTRACT = load_contract("sensor_community_climate")
REQUEST = {
    "model": "claude-haiku-5-5",
    "max_tokens": 2000,
    "system": "instructions",
    "messages": [{"role": "user", "content": "<data>{}</data>"}],
}

TIER1 = {
    "proposal_type": "tier1_config",
    "verdict": "TRANSFORM_RULE",
    "rule": {"type": "linear_transform", "params": {"multiply": "100"}},
    "summary": "hPa sent where Pa is expected",
    "test_cases": [{"raw_value": "1013.2", "expect": "clean", "value": "1013.2"}],
    "confidence": "high",
    "risks": "none known",
}


# Test fixture shaped like one Sensor.Community reading.
def reading(values):
    return {
        "timestamp": "2026-12-03 15:10:00",
        "sensor": {"id": 42, "sensor_type": {"name": "BME280"}},
        "location": {"indoor": 0},
        "sensordatavalues": [{"value_type": t, "value": v} for t, v in values],
    }


class FakeClient:
    def __init__(self, response=None, error=None):
        self.sent = None
        self.messages = SimpleNamespace(create=self._create)
        self._response = response
        self._error = error

    def _create(self, **kwargs):
        self.sent = kwargs
        if self._error is not None:
            raise self._error
        return self._response


class Boom(anthropic.APIError):
    def __init__(self, message):
        Exception.__init__(self, message)


def test_output_schema_lists_every_param_field():
    params = output_schema()["$defs"]["DraftRule"]["properties"]["params"]
    assert sorted(params["properties"]) == [
        "above",
        "add",
        "below",
        "equals",
        "max",
        "min",
        "multiply",
        "round_to",
        "values",
        "when_above",
        "when_below",
    ]
    assert params["additionalProperties"] is False
    assert not params.get("required")


def test_ask_success_fills_text_tokens_and_latency():
    response = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text='{"ok": true}'),
        ],
        model="claude-haiku-5-5",
        usage=SimpleNamespace(input_tokens=18, output_tokens=4),
    )
    client = FakeClient(response=response)
    reply = ask(REQUEST, CONFIG, client=client)
    assert reply.error is None
    assert reply.text == '{"ok": true}'
    assert (reply.input_tokens, reply.output_tokens) == (18, 4)
    assert reply.latency_ms >= 0
    assert client.sent["timeout"] == CONFIG.timeout_seconds
    assert client.sent["output_config"]["format"]["type"] == "json_schema"


def test_ask_api_error_gives_error_and_no_tokens():
    reply = ask(REQUEST, CONFIG, client=FakeClient(error=Boom("x" * 900)))
    assert reply.error.startswith("Boom: x")
    assert len(reply.error) == 500
    assert reply.text is None
    assert reply.input_tokens is None and reply.output_tokens is None


def test_cost_per_million_tokens():
    assert cost(18, 4, CONFIG) == Decimal("0.0000038")


def test_packet_holds_the_other_metrics_from_the_same_reading():
    payload = reading([("temperature", "-145.3"), ("humidity", "80"), ("pressure", None)])
    assert packet(7, "b1", payload, "temperature_c", CONTRACT) == {
        "humidity_pct": "80",
        "pressure_hpa": None,
    }


def test_restore_aliases_whole_words_only():
    text = "S1 and sensor S2 drift; S12 and XS1 stay."
    assert restore_aliases(text, {"S1": "101", "S2": "202"}) == (
        "sensor 101 and sensor 202 drift; S12 and XS1 stay."
    )


def test_proposal_rows_store_need_more_data_as_null_type():
    answer = Answer.model_validate(
        {
            "problem_kind": "SCALE_ERROR",
            "explanation": "hPa in a Pa field",
            "proposals": [TIER1, {"proposal_type": "need_more_data", "missing": "more pulls"}],
        }
    )
    rows = proposal_rows(answer)
    assert [row["position"] for row in rows] == [1, 2]
    assert rows[0]["proposal_type"] == "tier1_config"
    assert rows[0]["verdict"] == "TRANSFORM_RULE"
    assert rows[1]["proposal_type"] is None
    assert rows[1]["verdict"] == "NEED_MORE_DATA"
    assert rows[1]["proposal"]["missing"] == "more pulls"


def test_invalid_answer_stores_one_need_more_data_row():
    answer, reason = parse_answer("not json")
    assert reason is not None
    rows = proposal_rows(answer)
    assert len(rows) == 1 and rows[0]["proposal_type"] is None


def test_issue_waits_after_a_rule_proposal():
    answer = Answer.model_validate(
        {"problem_kind": "SCALE_ERROR", "explanation": "x", "proposals": [TIER1]}
    )
    assert status_after("open", proposal_rows(answer)) == "waiting"


def test_issue_status_unchanged_after_need_more_data():
    answer = Answer(
        problem_kind="OTHER", explanation="x", proposals=[NeedMoreData(missing="pulls")]
    )
    assert status_after("open", proposal_rows(answer)) == "open"
    assert status_after("dismissed", proposal_rows(answer)) == "dismissed"


def test_output_schema_requires_the_proposal_tag():
    defs = output_schema()["$defs"]
    for name in ("Tier1", "Tier2", "NeedMoreData"):
        assert {"proposal_type", "verdict"} <= set(defs[name]["required"])
