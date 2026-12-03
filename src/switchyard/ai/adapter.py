"""The Claude API adapter (D14, D38, D55): the only module that imports the SDK.

One call per request, with the API's structured output. The SDK does not retry: a failed
call is logged as api_error and the next run tries again.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import anthropic

from switchyard.ai.answer import VERDICT_TYPES, Answer
from switchyard.ai.config import TriageConfig
from switchyard.rules.engine import REGISTRY

ERROR_CHARS = 500
MILLION = Decimal(1_000_000)


def _params_schema() -> dict[str, Any]:
    """One object with every params field of the allowed rule types, none required."""
    fields: dict[str, Any] = {}
    owner: dict[str, str] = {}
    for name in sorted(set().union(*VERDICT_TYPES.values())):
        schema = anthropic.transform_schema(REGISTRY[name].params)
        for field, spec in schema.get("properties", {}).items():
            if field in fields:
                raise ValueError(
                    f"rule types {owner[field]!r} and {name!r} share the param {field!r}"
                )
            fields[field] = spec
            owner[field] = name
    return {"type": "object", "properties": fields, "additionalProperties": False}


def output_schema() -> dict[str, Any]:
    """The SDK's transform of Answer, with DraftRule.params listing the real fields.

    The plain transform turns dict[str, Any] into an object with no allowed fields, so
    every rule would arrive with empty params. parse_answer checks params per type.
    """
    schema = anthropic.transform_schema(Answer)
    try:
        draft = schema["$defs"]["DraftRule"]["properties"]
    except KeyError as error:
        raise ValueError(f"no DraftRule.params in the answer schema: {error}") from None
    draft["params"] = _params_schema()
    # A field with a default is not required, so Claude could leave out the tag that picks
    # the proposal shape, and parse_answer would reject the whole answer.
    for name in ("Tier1", "Tier2", "NeedMoreData"):
        required = schema["$defs"][name].setdefault("required", [])
        for tag in ("proposal_type", "verdict"):
            if tag not in required:
                required.append(tag)
    return schema


@dataclass(frozen=True)
class Reply:
    text: str | None
    model: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int
    error: str | None  # None if the call worked


def _first_text(content: list[Any]) -> str | None:
    for block in content:
        if getattr(block, "type", None) == "text":
            return block.text
    return None


def ask(request: dict, config: TriageConfig, client: Any = None) -> Reply:
    """Send one request. API errors become a Reply with error set and no tokens."""
    if client is None:
        client = anthropic.Anthropic(max_retries=0)
    started = time.monotonic()
    try:
        response = client.messages.create(
            **request,
            output_config={"format": {"type": "json_schema", "schema": output_schema()}},
            timeout=config.timeout_seconds,
        )
    except anthropic.APIError as error:
        return Reply(
            text=None,
            model=request["model"],
            input_tokens=None,
            output_tokens=None,
            latency_ms=round((time.monotonic() - started) * 1000),
            error=f"{type(error).__name__}: {error}"[:ERROR_CHARS],
        )
    return Reply(
        text=_first_text(response.content),
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        latency_ms=round((time.monotonic() - started) * 1000),
        error=None,
    )


def cost(input_tokens: int, output_tokens: int, config: TriageConfig) -> Decimal:
    """USD for one call, from the prices per million tokens in config."""
    prices = config.price_per_mtok
    return (input_tokens * prices.input + output_tokens * prices.output) / MILLION
