"""Rules engine (D11, D12): a registry of rule types and the rules.yaml loader.

Each rule type registers its params schema and its stage with @rule_type.
The list of allowed types (for the AI and the CI check) is read from REGISTRY.
RULES_DIR overrides the folder; the default is the repo's rules/.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_RULES_DIR = Path(__file__).resolve().parents[3] / "rules"

# Gate order (D12). Rejects run before numeric repairs: never repair garbage.
STAGES = ("text_repair", "reject", "numeric_repair", "check")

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


REGISTRY: dict[str, RuleType] = {}


def rule_type(name: str, *, stage: str, params: type[BaseModel]):
    """Decorator: register a rule type with its stage and params schema."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")

    def register(func):
        if name in REGISTRY:
            raise ValueError(f"rule type {name!r} is already registered")
        REGISTRY[name] = RuleType(name, stage, params, func)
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


@rule_type("range", stage="check", params=RangeParams)
def check_range(value: Decimal | None, params: RangeParams) -> bool:
    """True = pass. Bounds are inclusive. A null passes: not_null decides about nulls."""
    if value is None:
        return True
    above_min = params.min is None or value >= params.min
    below_max = params.max is None or value <= params.max
    return above_min and below_max
