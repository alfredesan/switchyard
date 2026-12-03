"""Rules engine (D11, D12): a registry of rule types and the rules.yaml loader.

Each rule type registers its params schema and its stage with @rule_type.
The list of allowed types (for the AI and the CI check) is read from REGISTRY.
RULES_DIR overrides the folder; the default is the repo's rules/.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_RULES_DIR = Path(__file__).resolve().parents[3] / "rules"

# Gate order (D12). Rejects run before numeric repairs: never repair garbage.
STAGES = ("text_repair", "reject", "numeric_repair", "check")
SEVERITIES = ("error", "warn")

Name = Annotated[str, Field(pattern=r"^[a-z0-9_]+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- the registry ---


@dataclass(frozen=True)
class RuleType:
    name: str
    stage: str
    params: type[BaseModel]
    func: Callable[..., Any]
    severities: tuple[str, ...]


REGISTRY: dict[str, RuleType] = {}


def rule_type(
    name: str,
    *,
    stage: str,
    params: type[BaseModel],
    severities: tuple[str, ...] = ("error",),
):
    """Decorator: register a rule type with its stage, params schema and allowed severities."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    if not severities or not set(severities) <= set(SEVERITIES):
        raise ValueError(f"severities must be a non-empty subset of {SEVERITIES}")

    def register(func):
        if name in REGISTRY:
            raise ValueError(f"rule type {name!r} is already registered")
        REGISTRY[name] = RuleType(name, stage, params, func, tuple(severities))
        return func

    return register



"""the rule file: Today's orders, checked at the door	Pydantic validates rules.yaml: known type, valid params, unique names"""
# --- the rules file ---


class Rule(_Strict):
    name: Name
    type: str
    source: Name
    metric: Name
    params: dict[str, Any] = {}
    severity: Literal["error", "warn"]
    proposal_id: int | None = None

    @model_validator(mode="after")
    def _known_type_and_params(self) -> Rule:
        found = REGISTRY.get(self.type)
        if found is None:
            allowed = sorted(REGISTRY)
            raise ValueError(f"unknown rule type {self.type!r}, allowed: {allowed}")
        found.params.model_validate(self.params)
        if self.severity not in found.severities:
            raise ValueError(
                f"rule type {self.type!r} allows severity {list(found.severities)},"
                f" got {self.severity!r}"
            )
        return self


class RuleSet(_Strict):
    version: int = Field(ge=1)
    rules: list[Rule]

    @model_validator(mode="after")
    def _unique_names(self) -> RuleSet:
        names = [rule.name for rule in self.rules]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"rule names used twice: {repeated}")
        return self


def rules_dir() -> Path:
    return Path(os.environ.get("RULES_DIR") or DEFAULT_RULES_DIR)


def load_rules(path: Path | None = None) -> RuleSet:
    """Read and validate rules.yaml (default: RULES_DIR/rules.yaml)."""
    path = Path(path) if path else rules_dir() / "rules.yaml"
    with path.open(encoding="utf-8") as handle:
        return RuleSet.model_validate(yaml.safe_load(handle))


"""The waiter picks one table's order	Rules for one source + metric, grouped by stage, in file order"""


# --- what the gate runs ---


@dataclass(frozen=True)
class Step:
    name: str
    type: str
    severity: str
    params: BaseModel
    func: Callable[..., Any]


def steps_for(ruleset: RuleSet, source: str, metric: str) -> dict[str, list[Step]]:
    """The rules for one source + metric, grouped by stage, in file order."""
    steps: dict[str, list[Step]] = {stage: [] for stage in STAGES}
    for rule in ruleset.rules:
        if rule.source != source or rule.metric != metric:
            continue
        found = REGISTRY[rule.type]
        params = found.params.model_validate(rule.params)
        steps[found.stage].append(
            Step(rule.name, rule.type, rule.severity, params, found.func)
        )
    return steps


# --- rule types ---


class RangeParams(_Strict):
    min: Decimal | None = None
    max: Decimal | None = None

    @model_validator(mode="after")
    def _has_a_bound(self) -> RangeParams:
        if self.min is None and self.max is None:
            raise ValueError("range needs min, max or both")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min is above max")
        return self


@rule_type("range", stage="check", params=RangeParams, severities=("error", "warn"))
def check_range(value: Decimal | None, params: RangeParams) -> bool:
    """True = pass. Bounds are inclusive. A null passes: not_null decides about nulls."""
    if value is None:
        return True
    above_min = params.min is None or value >= params.min
    below_max = params.max is None or value <= params.max
    return above_min and below_max


class RejectWhenParams(_Strict):
    below: Decimal | None = None
    above: Decimal | None = None
    equals: Annotated[list[Decimal], Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def _has_a_condition(self) -> RejectWhenParams:
        if self.below is None and self.above is None and self.equals is None:
            raise ValueError("reject_when needs below, above, equals or a mix")
        if (
            self.below is not None
            and self.above is not None
            and self.below > self.above
        ):
            raise ValueError(
                "below is greater than above: every value would be rejected"
            )
        return self


@rule_type("reject_when", stage="reject", params=RejectWhenParams)
def reject_when(value: Decimal, params: RejectWhenParams) -> bool:
    """True = reject. Bounds are strict; equals compares numbers, so 118.990 matches 118.99."""
    if params.below is not None and value < params.below:
        return True
    if params.above is not None and value > params.above:
        return True
    return params.equals is not None and value in params.equals


class PlaceholderToNullParams(_Strict):
    values: list[Decimal] = Field(min_length=1)


@rule_type(
    "placeholder_to_null", stage="numeric_repair", params=PlaceholderToNullParams
)
def placeholder_to_null(
    value: Decimal, params: PlaceholderToNullParams
) -> Decimal | None:
    """A listed value becomes None; anything else is unchanged."""
    return None if value in params.values else value


class LinearTransformParams(_Strict):
    multiply: Decimal = Decimal(1)
    add: Decimal = Decimal(0)
    round_to: int | None = Field(default=None, ge=0, le=10)
    when_below: Decimal | None = None
    when_above: Decimal | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> LinearTransformParams:
        if self.multiply == 0:
            raise ValueError("multiply must not be 0")
        if self.multiply == 1 and self.add == 0 and self.round_to is None:
            raise ValueError("linear_transform would change nothing")
        both = self.when_below is not None and self.when_above is not None
        if both and self.when_above >= self.when_below:
            raise ValueError("when_above must be below when_below")
        return self


def _in_band(value: Decimal, params: LinearTransformParams) -> bool:
    below = params.when_below is None or value < params.when_below
    above = params.when_above is None or value > params.when_above
    return below and above


@rule_type("linear_transform", stage="numeric_repair", params=LinearTransformParams)
def linear_transform(value: Decimal, params: LinearTransformParams) -> Decimal:
    """value * multiply + add inside the band (strict bounds); unchanged outside it."""
    if not _in_band(value, params):
        return value
    result = value * params.multiply + params.add
    if params.round_to is not None:
        # Half away from zero, like Postgres round().
        step = Decimal(1).scaleb(-params.round_to)
        try:
            result = result.quantize(step, ROUND_HALF_UP)
        except InvalidOperation:
            # Too many digits to round: leave the value so one row can't fail the run.
            return value
    return result


class NotNullParams(_Strict):
    pass


@rule_type("not_null", stage="check", params=NotNullParams)
def check_not_null(value: Decimal | None, params: NotNullParams) -> bool:
    """True = pass. Only a null fails."""
    return value is not None
