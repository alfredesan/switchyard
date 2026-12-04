"""Switchyard review page (D17, D58): issues, their proposals, accept / dismiss / ask.

Every read and action goes through switchyard.review, the same functions the
terminal uses. The page holds no SQL and never writes rules.yaml or any file.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from switchyard.contracts import load_contract
from switchyard.db import connect
from switchyard.review import (
    accept,
    actor,
    ask_claude,
    dismiss,
    issue_detail,
    list_issues,
)
from switchyard.rules.engine import load_rules

STATUSES = ["open", "waiting", "dismissed", "resolved"]
DEFAULT_STATUSES = ["open", "waiting"]
DISMISSABLE = ("proposed", "trial_failed", "approved")
ERRORS = (ValueError, LookupError, RuntimeError)
TABLE_COLUMNS = [
    "id",
    "status",
    "pending_count",
    "metric",
    "failed_rule",
    "sensor_type",
    "open_proposals",
    "rule_proposals",
]

st.set_page_config(page_title="Switchyard review", layout="wide")
st.title("Switchyard review")


# --- results that must survive st.rerun() ---------------------------------------------


def remember(kind: str, payload: Any) -> None:
    st.session_state["last_result"] = (kind, payload)


def show_last_result() -> None:
    result = st.session_state.pop("last_result", None)
    if result is None:
        return
    kind, payload = result
    if kind == "accepted":
        st.success(
            f"Proposal {payload['proposal_id']} approved (issue {payload['issue_id']})."
        )
        st.markdown(
            "Add this under `rules:` in rules.yaml, set "
            f"`version: {payload['next_version']}`, one proposal per PR."
        )
        st.code(payload["yaml"], language="yaml")
    elif kind == "dismissed":
        st.success(
            f"Proposal {payload['proposal_id']} dismissed; "
            f"issue is now {payload['status']}."
        )
    elif kind == "asked":
        st.success(f"Asked Claude about issue {payload['issue_id']}.")
        if not payload["lines"]:
            st.write("No triage lines returned.")
        for line in payload["lines"]:
            st.write(
                f"issue {line['issue_id']}: {line['trigger']} -> {line['outcome']}"
            )


# --- setup: rules and source, fresh on every rerun ------------------------------------

try:
    ruleset = load_rules()
    source = load_contract("sensor_community_climate").source
except ERRORS as error:
    st.error(str(error))
    st.stop()

show_last_result()


# --- sidebar --------------------------------------------------------------------------

with st.sidebar:
    picked = st.multiselect("Status", STATUSES, default=DEFAULT_STATUSES)
    st.caption(f"Rules v{ruleset.version} · acting as {actor()}")

everything = any(status not in DEFAULT_STATUSES for status in picked)


# --- issues list ----------------------------------------------------------------------

try:
    with connect() as conn:
        rows = list_issues(conn, source, everything=everything)
except ERRORS as error:
    st.error(str(error))
    st.stop()

rows = [row for row in rows if row["status"] in picked]

st.subheader("Issues")
if not rows:
    st.info("No issues with the selected statuses.")
    st.stop()

st.dataframe(
    [{column: row.get(column) for column in TABLE_COLUMNS} for row in rows],
    hide_index=True,
    width="stretch",
)

labels = {
    row["id"]: (
        f"#{row['id']} · {row['status']} · {row['metric']} / {row['failed_rule']}"
        f" / {row['sensor_type']} · pending {row['pending_count']}"
    )
    for row in rows
}
issue_id = st.selectbox(
    "Issue", options=list(labels), index=0, format_func=lambda key: labels[key]
)


# --- issue detail ---------------------------------------------------------------------

try:
    with connect() as conn:
        issue, proposals = issue_detail(conn, issue_id, ruleset)
except ERRORS as error:
    st.error(str(error))
    st.stop()

st.subheader(f"Issue {issue['id']}")
cols = st.columns(5)
cols[0].metric("Metric", str(issue.get("metric")))
cols[1].metric("Failed rule", str(issue.get("failed_rule")))
cols[2].metric("Sensor type", str(issue.get("sensor_type")))
cols[3].metric("Status", str(issue.get("status")))
cols[4].metric("Pending", str(issue.get("pending_count")))

profile = issue.get("profile") or {}
if not isinstance(profile, dict):
    profile = {}

counts = [
    (label, profile[key])
    for label, key in (("Count", "count"), ("Sensors", "sensors"), ("Pulls", "pulls"))
    if key in profile
]
if counts:
    count_cols = st.columns(len(counts))
    for col, (label, value) in zip(count_cols, counts, strict=True):
        col.metric(label, str(value))

spread = {key: profile[key] for key in ("min", "median", "max") if key in profile}
if spread:
    st.write("Spread: " + " · ".join(f"{key} {value}" for key, value in spread.items()))

seen = [
    f"{label} {profile[key]}"
    for label, key in (("first seen", "first_seen"), ("last seen", "last_seen"))
    if key in profile
]
if seen:
    st.write(" · ".join(seen))

top = profile.get("top_values")
if top:
    st.markdown("**Top values**")
    st.dataframe(top, hide_index=True)

shares = profile.get("pass_share")
if shares:
    st.markdown("**Pass shares** (hints, not proof)")
    if isinstance(shares, dict):
        st.dataframe(
            [{"factor": key, "share": value} for key, value in shares.items()],
            hide_index=True,
        )
    else:
        st.write(shares)


# --- ask Claude -----------------------------------------------------------------------

if st.button("Ask Claude", key=f"ask-{issue_id}"):
    try:
        with connect() as conn:
            lines = ask_claude(conn, issue_id, ruleset)
    except ERRORS as error:
        st.error(str(error))
    else:
        remember(
            "asked",
            {
                "issue_id": issue_id,
                "lines": [
                    {
                        "issue_id": line.issue_id,
                        "trigger": line.trigger,
                        "outcome": line.outcome,
                    }
                    for line in lines
                ],
            },
        )
        st.rerun()


# --- proposals ------------------------------------------------------------------------

st.subheader("Proposals")
if not proposals:
    st.write("No proposals for this issue.")

for row in proposals:
    proposal = row.get("proposal") or {}
    if not isinstance(proposal, dict):
        proposal = {}
    kind = row.get("proposal_type") or "need_more_data"
    with st.container(border=True):
        st.markdown(
            f"**#{row['id']}** · {row.get('verdict')} · {kind} · {row.get('status')}"
        )
        st.write(f"Trial: {row.get('trial')}")

        trial_results = row.get("trial_results") or {}
        failed = (trial_results.get("tests") or {}).get("failed") or []
        if failed:
            st.markdown("**Failed test cases**")
            st.dataframe(failed, hide_index=True)

        if proposal.get("explanation"):
            st.markdown("**Explanation**")
            st.write(proposal["explanation"])
        if proposal.get("summary"):
            st.markdown("**Summary**")
            st.write(proposal["summary"])
        if proposal.get("missing"):
            st.markdown("**Missing**")
            st.write(proposal["missing"])
        if proposal.get("risks"):
            st.markdown("**Risks**")
            st.write(proposal["risks"])
        if proposal.get("test_cases"):
            st.markdown("**Test cases**")
            st.dataframe(proposal["test_cases"], hide_index=True)
        if proposal.get("confidence") is not None:
            st.write(f"Confidence (display only): {proposal['confidence']}")

        if kind == "tier2_new_primitive":
            st.caption("Tier 2 code: read only, never run.")
            if proposal.get("function"):
                st.code(proposal["function"], language="python")
            if proposal.get("pytest"):
                st.code(proposal["pytest"], language="python")

        blocked = row.get("blocked")
        if st.button(
            "Accept, copy YAML",
            key=f"accept-{row['id']}",
            disabled=blocked is not None,
            help=blocked,
        ):
            try:
                with connect() as conn:
                    done = accept(conn, row["id"], ruleset, actor())
            except ERRORS as error:
                st.error(str(error))
            else:
                remember(
                    "accepted",
                    {
                        "proposal_id": done.proposal_id,
                        "issue_id": done.issue_id,
                        "yaml": done.yaml,
                        "next_version": done.next_version,
                    },
                )
                st.rerun()

        if row.get("proposal_type") is not None and row.get("status") in DISMISSABLE:
            reason = st.text_input("Reason to dismiss", key=f"reason-{row['id']}")
            if st.button(
                "Dismiss",
                key=f"dismiss-{row['id']}",
                disabled=not reason.strip(),
            ):
                try:
                    with connect() as conn:
                        status = dismiss(conn, row["id"], reason, ruleset, actor())
                except ERRORS as error:
                    st.error(str(error))
                else:
                    remember("dismissed", {"proposal_id": row["id"], "status": status})
                    st.rerun()
