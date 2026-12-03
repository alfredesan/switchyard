"""Claude's answer for one issue (D15, D54): checked by Pydantic before anything uses it.

Anything that fails the checks becomes NEED_MORE_DATA (principle 5). A tier-1 rule must be
a registered rule type with valid params, and its type must fit the verdict. Cut 4: error
rules only, so THRESHOLD_ADJUST means an error range, never a warn band.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from switchyard.rules.engine import REGISTRY

ProblemKind = Literal[
    "SCALE_ERROR",
    "PLACEHOLDER",
    "STUCK_SENSOR",
    "SPIKE",
    "UNPARSEABLE",
    "UNIT_MISMATCH",
    "OTHER",
]
Verdict = Literal["TRANSFORM_RULE", "THRESHOLD_ADJUST", "REJECT_RULE"]
Confidence = Literal["low", "medium", "high"]
Route = Literal["clean", "quarantine", "rejected", "null"]
Short = Annotated[str, Field(min_length=1, max_length=400)]

# Which rule types each verdict may use.
VERDICT_TYPES = {
    "TRANSFORM_RULE": {"linear_transform", "placeholder_to_null"},
    "REJECT_RULE": {"reject_when"},
    "THRESHOLD_ADJUST": {"range"},
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)





class Case(_Strict):
    """One raw value as sent, and what the gate should do with it once the rule is in."""

    raw_value: str = Field(max_length=50)
    expect: Route
    value: str | None = None  # the silver value, when expect is clean


class DraftRule(_Strict):
    """A rule of a registered type. Python adds name, source, metric and severity."""

    type: str
    params: dict[str, Any] = {}

    @model_validator(mode="after")
    def _registered(self) -> DraftRule:
        found = REGISTRY.get(self.type)
        if found is None:
            raise ValueError(f"unknown rule type {self.type!r}")
        try:
            found.params.model_validate(self.params)
        except ValidationError as error:
            raise ValueError(f"params don't fit {self.type!r}: {error}") from None
        return self






class Tier1(_Strict):
    """A structured rule (tier1_config). Python writes the YAML; the trial proves it."""

    proposal_type: Literal["tier1_config"]
    verdict: Verdict
    rule: DraftRule
    summary: Short
    test_cases: list[Case] = Field(min_length=1, max_length=10)
    confidence: Confidence  # shown, never used to route (D39)
    risks: Short

    @model_validator(mode="after")
    def _type_fits_verdict(self) -> Tier1:
        if self.rule.type not in VERDICT_TYPES[self.verdict]:
            raise ValueError(f"{self.verdict} can't use rule type {self.rule.type!r}")
        return self


class Tier2(_Strict):
    """A new rule type as code (tier2_new_primitive): shown to the reviewer, never run."""

    proposal_type: Literal["tier2_new_primitive"]
    verdict: Verdict
    function: str = Field(min_length=1, max_length=3000)
    pytest: str = Field(min_length=1, max_length=3000)
    summary: Short
    confidence: Confidence
    risks: Short


class NeedMoreData(_Strict):
    """No fix yet: what's missing. Stored with proposal_type NULL."""

    proposal_type: Literal["need_more_data"] = "need_more_data"
    verdict: Literal["NEED_MORE_DATA"] = "NEED_MORE_DATA"
    missing: Short





Proposal = Annotated[Tier1 | Tier2 | NeedMoreData, Field(discriminator="proposal_type")]


class Answer(_Strict):
    problem_kind: ProblemKind
    explanation: str = Field(min_length=1, max_length=1200)
    proposals: list[Proposal] = Field(min_length=1, max_length=3)


def parse_answer(raw: str | bytes | dict) -> tuple[Answer, str | None]:
    """The checked answer and None, or NEED_MORE_DATA and the reason (principle 5)."""
    try:
        if isinstance(raw, dict):
            return Answer.model_validate(raw), None
        return Answer.model_validate_json(raw), None
    except ValidationError as error:
        reason = f"invalid answer, {error.error_count()} problem(s): {error}"[:1000]
    fallback = Answer(
        problem_kind="OTHER",
        explanation="The answer failed the schema checks, so nothing from it is used.",
        proposals=[NeedMoreData(missing="a valid answer (see the logged error)")],
    )
    return fallback, reason
