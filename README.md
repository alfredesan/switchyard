# Switchyard

Switchyard is a medallion pipeline (a landing folder, Postgres bronze / silver / ops / gold schemas, and dbt staging views) that runs on real Sensor.Community climate readings from the Netherlands, behind a rules-first quality gate.
Values that fail the gate wait in quarantine, unchanged.
Claude Haiku explains each issue and drafts a rule of an allowed type, Python tries the draft on history, a human approves it, the rule is merged through a pull request, and the next run replays the waiting values.

This is an Ironhack Data Engineering capstone, built and run locally.

## The loop in one picture

```mermaid
flowchart LR
    API[Sensor.Community API] -->|pull every 4 min| L[landing folder]
    L --> B[(bronze.raw_records)]
    B --> G{quality gate<br/>rules.yaml}
    G -->|pass| SC[(silver.clean_values)]
    G -->|fail| Q[(silver.quarantine)]
    Q --> I[ops.issues]
    I --> AI[Claude Haiku<br/>explains + drafts a rule]
    AI --> T[trial on history<br/>Python, in memory]
    T --> R[review app<br/>human accepts]
    R --> PR[pull request<br/>to rules.yaml]
    PR -->|next gate run| RP[replay waiting values]
    RP --> G
    SC --> GOLD[(gold via dbt)]
    Q --> GOLD
    I --> GOLD
    GOLD --> PBI[Power BI]
```

Two Airflow DAGs run the loop (D60): `switchyard_data` every 4 minutes (pull → gate → dbt build) and `switchyard_triage` every 15 minutes (refresh issues → triage → trial), so the data path never waits for the AI.

## Real numbers

As of **2026-12-04 03:12 UTC**. Bronze holds readings ingested from 2026-12-03 15:12 UTC onwards, so 4 December is a partial day.

| What | Number |
|---|---|
| Readings in bronze | 48,865 |
| Pulls | 27 succeeded, 0 failed (64,441 readings received, 48,865 inserted) |
| Gate runs (succeeded) | 32, now on rules version 3 |
| Values checked / clean / warned / quarantined (summed over gate runs) | 129,981 / 123,892 / 0 / 5,995 |
| Values replayed (summed over gate runs) | 931 |
| Rows now in `silver.clean_values` / sensors in `silver.sensors` | 112,012 / 1,109 |
| Quarantine by status | 2,613 `pending`, 2,793 `rejected` |
| Issues | 6: 2 open, 2 waiting, 2 resolved |
| AI calls | 7 answered (6 `auto`, 1 `rules_change`), 1 skipped (`proposal_open`) |
| AI tokens and cost | 47,966 input, 14,406 output, about $0.012 in total |
| Proposals | 10: 1 `deployed`, 1 `trial_failed`, 8 `proposed` (6 of them NEED_MORE_DATA) |
| Values handled by the learned rule (gold) | 566 |

The five D41 numbers, from `gold.data_health_daily` and `gold.learning_loop_daily` (definitions in [docs/metrics.md](docs/metrics.md)):

| Metric | 2026-12-03 | 2026-12-04 (so far) | Power BI card (all days) |
|---|---|---|---|
| Quarantine backlog at day end | 342 | 2,613 | Backlog now: 2,613 |
| Rules marked `deployed` | 0 | 1 (rules v3) | |
| Values handled by learned rules | 0 | 566 | 566 |
| Claude calls vs calls avoided | 4 / 0 | 3 / 1 | 7 / 1 |
| Claude calls per 1,000 failing values | 6.79 | 0.62 | 1.29 |
| Median hours from issue to rule | | 3.62 | 3.62 |
| Acceptance rate | | 1.000 (1 accept, 0 dismisses) | 100 % |
| Trial pass rate | 1.000 (1 of 1) | 0.667 (2 of 3) | 75 % |

![Power BI cards with the five D41 numbers](docs/img/powerbi_cards.png)

Tests: 165 pytest tests pass locally.

## What happened on real data

- **First proposal loop.** Claude was asked about 4 issues and answered all 4, for $0.0069 in total.
- **Error codes, not scale errors.** Claude treated humidity 118.99 as an error code to reject, not as a scale error.
- **Silver units.** Claude proposed a pressure value in silver units (hPa). The trial confirmed it matches raw Pa × 0.01 exactly.
- **The trial shows the gaps.** On real history one draft fixed 56 / 56 values with 0 clean values changed. Another fixed only 6 / 10, and the trial made that gap visible before anyone approved it.
- **The full loop.** A human accepted proposal 2 in the review function. Its YAML went into `rules.yaml` v3 through PR #18. The next gate run replayed 342 waiting values, rejected 61 and marked the proposal `deployed`. Two issues resolved. An overlapping draft re-ran its trial on v3, failed with fixed 0 / 0 and dropped out by itself.
- **An honest "I don't know".** For the BME280 pressure issue (× 100 rescues only about 4.5 % of values), Claude answered NEED_MORE_DATA. It asked for a reference barometer and per-sensor history instead of guessing a fix. After rules v3, the triage DAG asked again on its own (a `rules_change` call) and got the same answer.
- **Thinking tokens.** Answers used 1,803–2,642 output tokens. An earlier limit of 2,000 would have cut one answer, so the limit is now 8,000.
- **dbt.** 8 staging views, 2 gold tables and 30 tests (40 nodes PASS on real data). CI runs the whole suite in about 25–35 seconds.

## Run it

Local only. Every port binds to `127.0.0.1`.

1. Copy `.env.example` to `.env` and fill in the values.
2. `make up` builds and starts the stack.
3. `make migrate` applies the database migrations.
4. `make bi-password` sets the password of the read-only `switchyard_bi` role.
5. Open Airflow at http://127.0.0.1:8080 and unpause `switchyard_data` and `switchyard_triage`.
6. `make review-app` starts the review page at http://127.0.0.1:8501.
7. `make review ARGS="list"` gives the same review from the terminal.
8. `make dbt-build` rebuilds staging and gold and runs the dbt tests.
9. `make test` runs pytest.

## Stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| Database | Postgres 16 |
| Orchestration | Apache Airflow 3.3.0, LocalExecutor, Docker Compose |
| Transformations | dbt-core 1.12.8 + dbt-postgres 1.11.0 |
| Validation | Pydantic 2.13.4 |
| AI | Anthropic SDK 2.16.0 with Claude Haiku 5.5 (`claude-haiku-5-5`) |
| Review app | Streamlit 1.68.0 |
| Reporting | Power BI Desktop, Import mode (`.pbit` template in `powerbi/`) |
| CI | GitHub Actions: ruff, pytest, config validation |

## Responsible AI

Based on D39 and principles 1–9 in [docs/decisions.md](docs/decisions.md).

- The AI never changes data and never runs code. Rules check every value first.
- It works per issue, not per value. It sees sensor aliases (S1, S2, …), never sensor IDs or coordinates.
- Data goes to it in its own block, and the instructions treat that block as data only.
- Every answer is checked against a schema. A broken answer becomes NEED_MORE_DATA.
- Every call and every skip is logged in `ops.ai_calls`, with tokens and cost.
- Confidence is shown to the reviewer, never used to route anything.
- A budget guard in `config/triage.yaml` caps calls and spend per day (50 calls, $0.50). An over-long question is skipped.
- A human approves every rule, and the rule only takes effect when its pull request is merged.
- The pipeline runs fully without the AI. The triage DAG is separate from the data DAG.

## Data handling

Based on D40.

- Raw coordinates stay only in local bronze. Silver rounds them to 2 decimals (about 1 km).
- Indoor sensors are excluded.
- No data is committed to this repository.
- Power BI reads gold only, through the read-only `switchyard_bi` role. The `.pbix` file stays local because in Import mode it contains data.

Readings come from Sensor.Community (https://sensor.community), a contributor-run network that publishes open environmental data.
The exact data licence is still to be confirmed on Sensor.Community's own pages before it is named here (D40).

Code licence: MIT (see [LICENSE](LICENSE)).

## Known limits

- In-range but implausible values pass the gate.
- Nulls are only counted.
- Per-sensor problems (unit mix-ups from some sensors, the BME280 pressure family) need a per-sensor rule scope. Until then that backlog keeps growing while new readings arrive.
- Rebuild and the trial read all of bronze into memory.
- `rebuild-silver` restarts quarantine history, and so the backlog history in gold.
- Pass shares in an issue profile are hints, not proof.
- An over-long question is skipped as `too_large`.
- For `equals` lists of out-of-range values, "clean changed 0" holds by construction.
- Deploy time is the proposal's `updated_at`.
- The median-hours card is a median of daily medians. It is exact while there is one rule marked `deployed`.
- A failed pull is logged in `ops.ingest_runs`. This is proven by unit tests, not yet by a live outage.
- A crash while marking a run failed can leave a `running` row.
- Snapshot safety relies on the pull → gate order in the data DAG.

## Next steps

- A per-sensor rule scope.
- A gold per-proposal table for a true median time from issue to rule.
- Mark older quarantined twins `superseded`.
- Batch the rebuild and the trial.
- Trigger triage with an Airflow asset when the gate finishes.
- Pin GitHub Actions to commit SHAs, with Dependabot.
- Incremental gold.
- Cloud deployment.
- A second source (Sensor.Community dust sensors) by config only.

## Design decisions

Every design choice is recorded in [docs/decisions.md](docs/decisions.md) (D1–D60). Metric definitions are in [docs/metrics.md](docs/metrics.md).
