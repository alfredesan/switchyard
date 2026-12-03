"""When to ask Claude, and when to skip (D16, D54). Pure: the caller loads the numbers.

Triggers: auto (first call), rules_change (re-ask after a rules change) and manual (the
review app). No automatic re-asks on growth (cut 3). Skips follow D16's order, and the
caller logs every skip in ops.ai_calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from switchyard.ai.config import TriageConfig


@dataclass(frozen=True)
class IssueState:
    status: str
    pending_count: int
    pulls: int
    answered_rules_version: int | None  # None: never answered
    answered_count: int | None


@dataclass(frozen=True)
class Usage:
    open_proposals: int
    fingerprint_answered: bool
    calls_today: int
    usd_today: Decimal


def trigger_for(
    issue: IssueState, rules_version: int, config: TriageConfig
) -> str | None:
    """auto or rules_change, or None. Only open issues ask by themselves."""
    if issue.status != "open":
        return None
    if issue.answered_rules_version is None:
        enough = (
            issue.pending_count >= config.first_call.min_values
            and issue.pulls >= config.first_call.min_pulls
        )
        return "auto" if enough else None
    if issue.answered_rules_version != rules_version:
        return "rules_change"
    return None





def skip_reason(
    issue: IssueState, rules_version: int, usage: Usage, config: TriageConfig
) -> str | None:
    """The first reason not to call, in D16's order, or None: call."""
    if usage.open_proposals > 0 or issue.status == "waiting":
        return "proposal_open"
    unchanged = (
        issue.pending_count == issue.answered_count
        and issue.answered_rules_version == rules_version
    )
    if issue.status == "dismissed" and unchanged:
        return "dismissed_unchanged"
    if usage.fingerprint_answered:
        return "same_fingerprint"
    over_budget = (
        usage.calls_today >= config.budget.calls_per_day
        or usage.usd_today >= config.budget.usd_per_day
    )
    return "budget" if over_budget else None
