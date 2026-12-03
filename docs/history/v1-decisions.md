# Switchyard v1 · Decision log (archived, read-only)

These are the original v1 decisions from July 2026. They no longer bind the build: Switchyard v4.1 re-decided everything in `docs/decisions.md`. They are kept as history, so the path from v1 to v4.1 can be traced.

**Edits made when archiving:** the wording is as logged in July 2026, except that the role labels of the working framework used at the time were replaced by "Alfred" (the project owner, who made or confirmed every decision). Nothing else was changed.

## Where each v1 decision stands in v4.1

| v1 | Decision | Status in v4.1 |
|---|---|---|
| D1 | Sources: OpenWeather, RSS, a Dutch open-data API | Superseded. First source is Sensor.Community (D10, D27). CBS and RSS are later sources; OpenWeather is parked |
| D2 | LangChain-thin agent framework | Superseded by D14 (Anthropic SDK + Pydantic, no LangChain). The v1 agent itself called the OpenAI API directly, without LangChain |
| D3 | Local Docker Compose, no cloud yet | Carried into D5 |
| D4 | gpt-4o-mini for all routing decisions | Superseded by D13 and D34. The AI never routes; Claude Haiku 5.5 explains issues and drafts rules |
| D5 | CLI review tool, web view later | Superseded by D17 (Streamlit review app with a review function that also works from the terminal) |
| D6 | Standard Apache Airflow via Docker Compose | Carried, refined by D8 (Airflow 3.3.0 custom image, two DAGs) |
| D7 | Numbered plain-SQL migrations, no ORM | Carried into D9 |
| D8 | Single repo, protected `main`, one PR per phase | Carried into D18 and D19 (one branch and PR per story) |
| D9 | Pragmatic testing + an evaluation harness later | Extended by D20 and D39 |
| D10 | Name: Switchyard | Carried |
| D11 | CBS Open Data as the Dutch source | Moved to later sources (D10), after checking its API change |
| D12 | Confidence as a 0–1 decimal | Kept as a 0–1 number, shown only, never used to route (D15, D39) |
| D13 | LocalExecutor over Celery | Carried into D8 |
| D14 | Public repo, branch protection enforced | Carried into D19 and D22 |

---

## 2026-07-18 — D1: Data sources
What was decided: OpenWeather API (rate-limited), RSS news feeds (schema-messy), Dutch/NL public open-data API (slow/unreliable).
Why: three distinct failure modes → three distinct kinds of agent judgment (pacing, interpretation, fallback).
Alternatives considered: finance trio (CoinGecko/FRED); rejected for API volatility and weaker generality.
Who decided: Alfred.

## 2026-07-18 — D2: Agent framework
What was decided: LangChain-thin. Framework for agent loop + tool-calling only; prompts, decision schemas, and decision ledger in plain Python we own.
Why: keep control of the control flow while retaining the LangChain credential.
Exit ramp: drop to raw OpenAI tool-calling if the abstraction fights us.
Alternatives considered: raw tool-calling; full LangGraph.
Who decided: Alfred.

## 2026-07-18 — D3: Environment
What was decided: local Docker Compose until Phase 5. No cloud before there is something worth deploying.
Who decided: Alfred.

## 2026-07-18 — D4: Model strategy
What was decided: cheap-model-only (gpt-4o-mini class) for all v1 routing decisions. Tiered escalation deferred to Phase 4+; the decision ledger makes the future swap trivial.
Who decided: Alfred.

## 2026-07-18 — D5: Human review interface
What was decided: CLI approval tool in Phase 2; minimal web view deferred to Phase 5 polish.
Who decided: Alfred.

## 2026-07-18 — D6: Orchestrator
What was decided: standard Apache Airflow via official Docker Compose.
Who decided: Alfred.

## 2026-07-18 — D7: Schema management
What was decided: numbered plain-SQL migration scripts from Day 1. No ORM.
Why: the project's purpose is understanding; the database stays visible.
Who decided: Alfred.

## 2026-07-18 — D8: Repo & branching
What was decided: single repo, protected main, feature/phase-N-description branches, one PR per phase. Alfred makes all commits.
Who decided: Alfred.

## 2026-07-18 — D9: Testing bar
What was decided: pragmatic — unit tests for validation + ledger logic; decision-quality via evaluation harness in Phase 4.
Who decided: Alfred.

## 2026-07-18 — D10: Project name
What was decided: Switchyard.
Why: metaphor for routing data to the correct destination based on judgment, mirroring a rail switchyard routing train cars to the correct track.
Who decided: Alfred.

## 2026-07-29 — D11: Third data source — specific endpoint
What was decided: CBS Open Data (opendata.cbs.nl) — Statistics Netherlands' public dataset API — as the concrete source referenced generically in D1.
Why: free, no API key required, and known for inconsistent response times — exactly the "slow/unreliable" behavior D1 wanted the agent to learn to handle.
Alternatives considered: none formally evaluated; D1 named the category ("a Dutch open-data API") without pinning the specific endpoint. This closes that gap.
Who decided: Alfred.

## 2026-07-29 — D12: Confidence representation in decision_ledger
What was decided: keep confidence as a 0–1 decimal (NUMERIC(4,3)), not a categorical High/Med/Low label. Approved as already built.
Why: a numeric value can always be bucketed into a label later (e.g. >0.8 = "High"), but a label can never be recovered back into a precise number. Keeping the more detailed representation preserves optionality for the Phase 4 evaluation harness (D9).
Alternatives considered: categorical confidence (High/Med/Low).
Who decided: Alfred.

## 2026-07-29 — D13: Airflow executor
What was decided: LocalExecutor over CeleryExecutor in docker-compose.yml. Approved as already built.
Why: single-laptop, solo project — Celery's value is distributing tasks across multiple machines, which isn't needed yet. LocalExecutor runs everything on the one machine already in use, with far fewer moving parts. Nothing about this choice blocks a future move to Celery if multiple machines are ever needed.
Alternatives considered: CeleryExecutor (the official Apache reference docker-compose setup).
Who decided: Alfred.

## 2026-07-29 — D14: Repo visibility & branch protection (operational)
What was decided: Switchyard GitHub repo is public; branch protection on main is fully enforced.
Why: operational execution of the repo/branching policy already decided in D8 (protected main, feature branches) — not a new architectural trade-off, so no alternatives were weighed.
Alternatives considered: n/a — implementation of a prior decision.
Who decided: Alfred.
