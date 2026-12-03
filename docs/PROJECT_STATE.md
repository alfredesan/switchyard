# PROJECT_STATE

**Last updated:** 3 December 2026, end of the design session (before the build)

## What Switchyard v4.1 is

A data pipeline on a medallion layout in Postgres (landing, bronze, silver, ops, gold) for messy sensor data. Rules check every value. Values that fail go to quarantine, unchanged, with reasons. Python groups failures into issues. Claude Haiku explains each issue and drafts a fix as a rule of an allowed type; it never changes data and never runs code. Python tries every draft on history (it must fix failures and change zero clean values). I approve it, merge it through a pull request, and the pipeline replays the waiting values by itself. Over time, more problems are caught by rules and fewer reach the AI. dbt builds gold, Airflow runs two DAGs (data and triage), Power BI shows the numbers.

## Where we are

| Stage | Status |
|---|---|
| Day 0: decisions | ✅ Done (2 Dec) |
| Design session: the whole idea re-discussed | ✅ Done (2–3 Dec). v4.1, D1–D41 Accepted in `docs/decisions.md` |
| Build day: the whole thin slice | ⏭️ Thursday 3 December 2026 |
| v4.1 code | None yet |

## Verified environment (terminal output, 2 Dec 2026)

| Item | Value |
|---|---|
| OS | Ubuntu 24.04.5 LTS on WSL2, Python 3.12.3 |
| Docker | 29.9.0, Compose v5.6.0, running inside WSL |
| Resources visible to WSL | 19 GiB RAM, 6 cores, ~927 GB free disk |
| Airflow image on disk | `apache/airflow:3.3.0` |
| dbt available | dbt-core 1.12.7 |
| GitHub | SSH authenticates as `alfredesan` |

## Repo state (last verified 2 Dec 2026, re-check at SY-01)

| Item | State |
|---|---|
| `main` | Initial commit only |
| `feature/phase-0-foundations` | v1 prototype; PR #1 open, to be archived (D2) |

## Build order (Thursday 3 December)

| # | Story |
|---|---|
| 1 | SY-01 Archive v1 and reset the repo |
| 2 | SY-02 Workspace, tooling and the docs PR |
| 3 | SY-03 Foundations: Compose, image, config, secret scan, migration runner, localhost ports |
| 4 | SY-04 Schemas: bronze, silver, ops tables, decision-log trigger, `switchyard_bi` role |
| 5 | SY-05 Source check on real Sensor.Community data → fill in D27 |
| 6 | SY-06 Contract, extractor, hash, ingest → bronze |
| 7 | SY-07 Gate: registry, rule types, silver, quarantine, bookmark |
| 8 | SY-10 Replay and `rebuild-silver` (protected) |
| 9 | SY-09 Issues and profiles |
| 10 | SY-08 AI triage: checks, prompt, adapter, Pydantic, logging |
| 11 | SY-17 Proposals and the trial |
| 12 | SY-16 Review app |
| 13 | SY-11 dbt staging, gold, tests, freshness |
| 14 | SY-12 Two DAGs |
| 15 | SY-13 CI |
| 16 | SY-14 Power BI (`.pbit` + screenshots) |
| 17 | SY-15 README, `docs/metrics.md` |

## Facts to confirm in SY-05

Type and country filters combine in one request · coordinate decimals · timestamp timezone · pressure unit · every reading has a unique `id` · the same reading is identical in two overlapping pulls · list order of values is stable · an indoor flag exists · the data licence on Sensor.Community's site.

## Open risks

| Risk | Plan |
|---|---|
| The whole build in one day | Clear time boxes, checkpoints and the D25 cut order. Gate, replay, AI proposal and trial are protected |
| The gate (SY-07) runs long and blocks everything after it | Checkpoint after SY-07. If late, start the cut order straight away |
| The source rarely fails, leaving quarantine nearly empty | SY-05 measures it; fallback is dust sensors or a wider area. Low demo thresholds and the manual "Ask Claude" button |
| Airflow 3 differs from earlier Airflow 2 work | Airflow 3 docs only, pinned image |
| A Claude API key is needed before SY-08 | Create it early in the day, put it only in `.env`, set a workspace spend limit |

## Done log

| Date | What | Evidence |
|---|---|---|
| 2 Dec 2026 | Day 0: environment verified, D1–D26 drafted | Pasted terminal output in the Day 0 chat |
| 2–3 Dec 2026 | Design session: v4.1, D1–D41 | `docs/decisions.md` (no code) |
