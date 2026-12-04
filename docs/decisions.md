# Switchyard v4.1 · Decision log

Owner: Alfred Ayomide Esan · Started: 2 December 2026 · Revised: 3 December 2026 (design session)

**Status:** Proposed · Accepted · Superseded. Once this log is committed, a reversal never edits an old entry; it adds a new one that supersedes it. Before the first commit, entries were edited in place.
**Type:** *Standard* = common company practice. *Custom* = my own choice for this build; the company alternative is named.

**v4.1** = the v4 design plus the changes from the design session on 2–3 December 2026. The AI no longer labels single values. It works per issue: it explains a group of failures and drafts a rule. Python proves the draft on history, I approve it, and the pipeline applies and replays it.

The v1 prototype's decisions (July 2026, D1–D14) are archived read-only in `docs/history/v1-decisions.md`. They no longer bind this build.

## v4.1 principles

| # | Principle |
|---|---|
| 1 | The AI never changes data and never runs code. |
| 2 | Rules check every value first. The AI only sees issues formed from quarantine. |
| 3 | Raw data is never touched. Silver = f(bronze, `rules.yaml`, code version), so it can always be rebuilt. |
| 4 | Every AI call and every human decision is logged. The decision log is append-only. |
| 5 | Every AI answer is checked against a schema. A broken answer becomes `NEED_MORE_DATA`. |
| 6 | Rules are config entries of registered types. New rule types enter only as reviewed code. |
| 7 | Every proposed rule is tried on history before approval. A human approves, the merge applies, replay runs automatically. |
| 8 | Data only changes through approved rules. |
| 9 | The AI can never stop data from flowing. |

---

## D1 · Repository
**Status:** Accepted · 2026-12-02 · **Type:** Standard
**Decision:** Build in the existing public repo `alfredesan/switchyard`, on `main`.
**Why:** One project, one link, one history. `main` held only an initial commit.
**Alternatives:** A new repo; renaming the old repo.

## D2 · Keeping the v1 prototype
**Status:** Accepted · 2026-12-02 · **Type:** Standard
**Decision:** v1 code lives on branch `archive/v1-prototype` and tag `v1-prototype`. PR #1 is closed as superseded. `main` holds only v4.1 code, plus the history: `docs/history/v1-decisions.md` (v1's D1–D14, read-only) and `docs/history/design-evolution.md` (v1 → v4.1, and why each step changed).
**Why:** `main` stays clean, and the history stays one click away.

## D3 · Decision log
**Status:** Accepted · 2026-12-02 · **Type:** Standard (decision records)
**Decision:** A fresh log starting at D1. v1's D1–D14 are kept read-only in `docs/history/`.

## D4 · Workspace
**Status:** Accepted · 2026-12-02 · **Type:** Standard
**Decision:** WSL2 (Ubuntu 24.04) opened in Cursor through Remote WSL. Repo at `~/projects/switchyard`.

## D5 · Where it runs
**Status:** Accepted · 2026-12-02 · **Type:** Standard for this stage
**Decision:** Local Docker Compose. Cloud deployment is a next step. Until then, nothing is described as deployed or in production.

## D6 · Storage
**Status:** Accepted · 2026-12-02 · **Type:** Standard (operational store)
**Decision:** Postgres 16 in Docker for every layer, in its own container (`switchyard-db`), separate from Airflow's metadata database. The README shows how gold would map to a warehouse such as Snowflake.
**Why:** The gate needs many small writes and lookups. Postgres is free, local and reproducible.

## D7 · Layers and tables
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** A local landing folder plus four Postgres schemas.

| Layer | Holds | Write pattern |
|---|---|---|
| Landing (`data/landing/`, git-ignored) | One file per pull, exactly as received | New file per pull, never overwritten |
| `bronze.raw_records` | One row per reading, as delivered | Append, insert only if new |
| `silver.clean_values`, `silver.sensors`, `silver.quarantine` | Validated values, sensor reference, failed values | Upsert |
| `ops.ingest_runs`, `ops.gate_runs`, `ops.issues`, `ops.ai_calls`, `ops.rule_proposals`, `ops.decision_log` | Run logs, issues, AI calls, proposals, decisions | Append (decision log append-only) |
| `gold.*` | Report tables | dbt full rebuild |

**Why:** Clear trust levels; every table has one job.

## D8 · Orchestration
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** Apache Airflow 3.3.0, LocalExecutor, custom image. Two DAGs:
- `switchyard_data`, every 4 minutes: pull → gate (replay first if the rules version changed) → dbt build. `max_active_runs=1`, catch-up off.
- `switchyard_triage`, every 15 minutes: refresh issues → AI triage. API errors are caught and logged; bugs in our own code fail the task.

**Why:** The AI can never delay or stop the data path. One DAG with a fork would still couple them through `max_active_runs`.
**Alternatives:** One DAG with a fork; triage triggered by an Airflow asset (next step).

## D9 · Schema changes
**Status:** Accepted · 2026-12-02 · **Type:** Custom
**Decision:** Numbered plain-SQL migrations applied by a small runner that records which files ran. An applied migration is never edited.
**Company alternative:** Flyway, Alembic or dbmate.

## D10 · Sources and contracts
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard (consumer-side data contracts)
**Decision:** Each source has one consumer-side contract file, `contracts/<source>.yaml`: endpoint, filters, User-Agent, record path, business key, field and metric mapping with units, null spellings, `hash_exclude_fields`, optional list-sort setting, indoor filter. One extractor per API style. First source: D27. Second source by config only: Sensor.Community dust sensors (stretch). Later: Luchtmeetnet, the Sensor.Community archive, CBS Open Data (check its API change first), RSS. OpenWeather is parked.
**Why:** Adding a source means adding a file, not rewriting the pipeline. "Consumer-side" because the source never agreed to a contract.

## D11 · Rules file
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard (configuration as code)
**Decision:** `rules/rules.yaml` with a `version` that only goes up (a revert is a new version). Each entry: name, type, source, metric, params, severity, optional `proposal_id`. Rules change only through a pull request, one approved proposal per PR. CI validates the file. Replay is protected scope.

## D12 · Rules engine and gate order
**Status:** Accepted · revised 2026-12-03 · **Type:** Custom
**Decision:** A Python engine with a decorator registry. Each rule type registers its params schema and its stage. The list of allowed types for the AI and the CI check are built from the registry. Gate order: split → contract → text repairs → cast → rejects → numeric repairs → checks → route. Rejects run before numeric repairs: never repair garbage.

| Type | Stage | Scope |
|---|---|---|
| `reject_when` | Reject | Core |
| `placeholder_to_null` | Numeric repair | Core |
| `linear_transform` (Decimal maths, `round_to`) | Numeric repair | Core |
| `not_null` | Check | Core |
| `range` (severity error / warn) | Check | Core |
| `clean_number` (listed suffixes and whitespace only) | Text repair | Stretch |
| `allowed_values` | Check | Stretch |

**Company alternative:** Great Expectations, Soda, dbt tests or Databricks DQX for the checks.
**Why custom:** Switchyard routes each value with its reasons, re-checks the same values on replay, and tries draft rules on history.

## D13 · AI model
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** Claude Haiku 5.5 (`claude-haiku-5-5`) through the Claude API as the default. Model ID and prices per job live in config. Sonnet 5.5 is compared on the first real issues by re-sending stored requests. The exact model ID is proven by one test call at the start of SY-08.

## D14 · AI integration
**Status:** Accepted · 2026-12-02 · **Type:** Standard (ports and adapters)
**Decision:** The official Anthropic Python SDK plus Pydantic, behind one adapter module. Provider and model are config values. Requests use the API's structured output.
**Alternatives:** LiteLLM, Pydantic AI, LangChain.

## D15 · AI answer shape
**Status:** Accepted · revised 2026-12-03 · **Type:** Custom
**Decision:** One answer per issue: `problem_kind` (SCALE_ERROR, PLACEHOLDER, STUCK_SENSOR, SPIKE, UNPARSEABLE, UNIT_MISMATCH, OTHER), a short explanation, and up to 3 proposals. Each proposal has a verdict (`TRANSFORM_RULE`, `THRESHOLD_ADJUST` defaulting to a warn band, `REJECT_RULE`, `NEED_MORE_DATA`), test cases, a confidence (display only), and risks. `proposal_type` is either `tier1_config` (a structured rule; Python writes the YAML) or `tier2_new_primitive` (a Python function and pytest snippet, shown only, never run). A Pydantic discriminated union checks every answer; anything invalid becomes `NEED_MORE_DATA`.

## D16 · Triggers and limits
**Status:** Accepted · revised 2026-12-03 · **Type:** Custom (to be tuned)
**Decision:** All values are config keys.
- First call when an open issue has ≥ 5 values over ≥ 2 pulls, or on the manual "Ask Claude" button.
- Before every call: skip if a proposal is open or waiting, if the issue was dismissed and nothing important changed, if the same question fingerprint was already answered, or if the daily budget is used up. Every skip is logged.
- Re-ask (stretch): after `NEED_MORE_DATA` at 2× growth, after a dismissal at 3×, minimum count 10, a new pattern in the top 10 values, or a rules change. Core: manual button and rules change.
- Budget: 50 calls and $0.50 per day in config, plus a spend limit on the Claude Console workspace.
- Prompt cap: 15 examples, about 8,000 tokens.

## D17 · Human review
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard (internal review app)
**Decision:** A Streamlit review app in its own container, bound to localhost. Core: one screen with the issues list (default open and waiting, sorted by pending count) and the issue detail. Actions: "Accept, copy YAML" (disabled if the trial failed, the trial is stale, or the proposal is Tier 2), Dismiss (reason required), Ask Claude. The logic lives in one review function that also works from the terminal. The app never writes `rules.yaml`; rejects only happen through rules. The real approval is the PR merge.
**Alternatives:** FastAPI + HTML, Retool or Appsmith, an Airflow trigger form.

## D18 · Review and ownership
**Status:** Accepted · 2026-12-02 · **Type:** Standard
**Decision:** Every change is reviewed line by line and explained before it's committed. Alfred runs every git step himself: branch, commit, push, pull request and merge.

## D19 · Git workflow
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard (GitHub flow)
**Decision:** Protected `main`, one branch per story (`type/ID-slug`), Conventional Commits, PR with the CI check, squash merge, delete the branch. Rule changes: one approved proposal per PR.

## D20 · Testing
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** pytest for hashing, the rule registry and every rule type, the gate order, Pydantic validation (including deliberately invalid answers as fixtures), the checks before each call, the trial, the review function and replay. dbt tests on silver and gold. No real API calls in tests.

## D21 · Secrets
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** `.env` is never committed; `.env.example` lists names only. A pre-commit secret scan (gitleaks) runs on every commit. CI never receives the Claude API key. Secrets are never logged. An exposed key is revoked first, then cleaned up.

## D22 · Visibility
**Status:** Accepted · 2026-12-02 · **Type:** Custom (a company repo would be private)
**Decision:** The repo is public, as a portfolio piece. No data is ever committed.

## D23 · Name and version
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** "Switchyard v4.1": the v4 principles reconfigured by the design session on 2–3 December 2026. Ideas for a v5 go on the next-steps list.

## D24 · Reporting
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** Power BI in Import mode reads gold through a read-only `switchyard_bi` role. One page with the five headline numbers (D41); a business page is a stretch. The repo holds a `.pbit` template and screenshots; the `.pbix` stays local, because in Import mode it contains the data.

## D25 · Scope and cut order
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** Build a thin slice of the whole loop in one day (Thursday 3 December 2026): ingest, gate, quarantine, replay, issues, AI proposals, trial, review, dbt, two DAGs, CI, Power BI, README.
**Protected (never cut):** gate, replay, AI proposal, trial.
**Cut order if late:** (1) Power BI to the cards row, (2) business mart and page, (3) issue extras (automatic re-asks, nearby readings), (4) warn severity to error only, (5) review app to a read-only list with decisions from the terminal, (6) CI to local pytest only.
**Next steps (not in this build):** Tier 2 sandbox, SQL checks, context checks (stuck, spike), auto-approval of rejects, PR bot, object storage, Spark and Delta or Iceberg, incremental gold, sensor history snapshots, Write-Audit-Publish, full database role split, alerts, dependency scans, archive backfill, "what if rules v1" comparison, prompt caching, Batch API, more sources, cloud deployment.

## D26 · Continuous integration
**Status:** Accepted · revised 2026-12-03 · **Type:** Standard
**Decision:** GitHub Actions runs linting, pytest and a `rules.yaml` schema check on every pull request. A check that the rules version went up when the file changed is a stretch. The full Docker stack stays local.

## D27 · First source
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Sensor.Community, v1 filter endpoint (every measurement as sent), Netherlands, climate sensors (temperature, humidity, pressure), pulled every 4 minutes. Indoor sensors are excluded.
**Why:** Thousands of DIY sensors that nobody cleans: a real, messy, changing source. The v2 files are averaged per sensor and hide the glitches the product exists to catch.
**Measured in SY-05 (3 Dec 2026, 3 pulls 4 min apart, 13:28–13:36 UTC):** about 2,370–2,400 readings and 1,110 sensors per pull (1,119 in total); 9 sensor types (BME280, DHT22, SHT31, HTU21D, SHT35, BMP280, DS18B20, SHT30, BMP180); 4.66 % of outdoor values (682 / 14,632) fail the spike's draft ranges. Top 3 reasons: pressure out of range (317, e.g. 597–709 hPa from stuck sensors), temperature out of range (276, around −140 to −148 °C), humidity out of range (89: 118.99, NaN, −6).

## D28 · Landing and idempotency
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** One landing file per pull: `data/landing/sensor_community/<date>/<timestamp>_<batch_id>.json`. The batch ID comes from the real pull time, not Airflow's slot time. Retries read the saved file, never the API. Catch-up is off. Each layer has its own idempotent write pattern (D7). Inserts are batched, one transaction per pull. Landing files are kept 30 days.
**Why:** The live API only serves the last 5 minutes and can't replay the past.

## D29 · Bronze
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** One row per reading: the reading as delivered (JSONB) plus labels `source`, `batch_id`, `source_file`, `ingested_at`, `source_record_id`, `business_key`, `record_hash`. Unique on (`source`, `record_hash`). `ops.ingest_runs` logs every pull: URL, HTTP status, readings received, inserted, changed, and step timings.

## D30 · Record hash
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** SHA-256 of the whole reading as canonical JSON (sorted keys, values as text), minus `hash_exclude_fields` (nested paths allowed). An optional contract setting sorts a list before hashing, used only if the source shuffles list order. Exact copies are dropped; real versions are both kept, and the latest wins in silver; changed versions are counted. Changing the exclude list is logged as a decision.
**Why:** Works for any source, including sources without IDs or with revised data.
**Alternatives:** The source's reading ID only; the business key only; no duplicate check in bronze.

## D31 · Silver
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Long grain: one row per value. Key (`source`, `sensor_id`, `reading_ts`, `metric`). Metric names carry units (`temperature_c`, `humidity_pct`, `pressure_hpa`). Columns: value (`NUMERIC`), `bronze_id`, `rules_version`, `applied_rules`, `warnings`, `validated_at`. Writes use `INSERT … ON CONFLICT DO UPDATE`. `silver.sensors` holds sensor type and coordinates rounded to about 1 km. Typing and rounding happen in the gate. The gate's bookmark is the last successful run's `snapshot_bronze_id` in `ops.gate_runs`, moved in the same transaction as the silver writes, with one run at a time.
**Why:** One bad value never blocks good ones, and one rule covers one metric.

## D32 · Gates and quarantine
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:**

| Gate | Judges | Failures go to |
|---|---|---|
| 0 · Pull check | The whole pull | `ops.ingest_runs`, Airflow retry |
| 1 · Silver gate | Each value | `silver.quarantine` |
| 2 · dbt tests | Whole tables | Run fails with an alert |

One `silver.quarantine` table with a `gate` column. Key (`bronze_id`, `metric`). Columns: source, sensor, time, `raw_value`, `parsed_value`, `reason_codes`, `failed_rules`, `rules_version`, `last_rules_version`, `last_evaluated_at`, `batch_id`, status (`pending`, `rejected`, `replayed`, `superseded`), first and last seen. A new field from the source raises an alert; a missing required field goes to quarantine.

## D33 · Severity
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** `error` sends a value to quarantine. `warn` lets it into silver with the rule's name in `warnings`. Often-firing warnings are candidates for new rules.

## D34 · The AI works per issue
**Status:** Accepted · 2026-12-03 · **Type:** Custom
**Decision:** Python groups pending values into issues by source + metric + failed rule + sensor type and builds a profile: count, sensors, pulls, top 10 raw values, min / median / max, share that would pass after ÷10 or ÷100, first and last seen. Claude receives the instructions, the metric description, current rules for that metric, the profile, 15 examples in a fixed order with the other metrics from the same packet, a few clean values, the allowed rule types and the dismissed proposals. Sensors appear as aliases; no coordinates, real sensor IDs or hashes are sent. Claude never changes data, writes tables, runs code, approves anything or sees the database.
**Why:** Calls follow the number of new problems, not data volume, and the engineer reviews a few tested fixes instead of thousands of labels.

## D35 · Proposals and the trial
**Status:** Accepted · 2026-12-03 · **Type:** Custom
**Decision:** `ops.rule_proposals` statuses: `proposed`, `trial_failed`, `approved`, `dismissed`, `deployed`, `superseded`. The trial re-runs the gate in memory on all in-scope bronze with the current rules plus the draft, and compares each value's old and new result: fixed, unchanged, or a clean value changed (must be 0), plus the proposal's test cases. Results and `trial_rules_version` are stored; a stale trial re-runs before approval. A proposal becomes `deployed` when replay runs a rules version that contains its `proposal_id`. A `switchyard trial` command for hand-written rules is a stretch.

## D36 · Ledger
**Status:** Accepted · 2026-12-03 · **Type:** Custom
**Decision:** `ops.ai_calls` logs every call and every logged skip (fingerprint, model, prompt and rules version, request, response, outcome, tokens, cost, latency). `ops.decision_log` is append-only, enforced by a trigger. `ops.issues` holds status (`open`, `waiting`, `dismissed`, `resolved`) and the state at the last answer; new pending values reopen a resolved issue. `ops.gate_runs` holds the snapshot bronze ID, rules version, code version and counts. The question fingerprint is a SHA-256 of the exact request, built only from values up to the run's snapshot.
**Company alternative:** An LLM observability tool (such as Langfuse or LangSmith) and an insert-only audit store.

## D37 · Autonomy, replay and rebuild
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Autonomy level L2: the pipeline proposes and proves changes to itself; a human approves; it applies and replays them. At the start of each data run, if the rules version changed, pending values with `last_rules_version <> current` are replayed: one attempt per value per version. Nothing edits silver by hand. `rebuild-silver` clears silver and re-runs the gate over all of bronze (pause the data DAG first). Rollback = revert the rule in a new version, then rebuild.

## D38 · Cost and AI dependency
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Budget guards and prompt cap as in D16. The AI branch is separate (D8). Calls time out; API errors are logged as `api_error` and retried on the next run. Prompt caching and the Batch API are next steps. The pipeline works fully without the AI.
**Why per issue, honestly:** Haiku 5.5 is cheap enough that per-value labelling would only cost cents. Per issue is chosen for review load, rate limits and independence from the API, not price.

## D39 · Trusting the AI
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Confidence is shown, never used to route. Quality is measured by acceptance rate, trial pass rate and dismissal reasons, per model and prompt version. Stored requests are re-sent to compare models or prompts. Data goes in its own block, the instructions treat it as data only, and long text values are cut at 50 characters. API structured output plus Pydantic.

## D40 · Privacy, security and honest claims
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Treat sensor locations as possibly personal data: raw coordinates stay only in local bronze, everything downstream is rounded (never called "anonymised"), Claude sees aliases, indoor sensors are excluded, and no data goes into the repo. The data licence is confirmed on Sensor.Community's site before the README credits it. Docker ports bind to `127.0.0.1`. Power BI uses the read-only `switchyard_bi` role. The README has short "Responsible AI" and "Data handling" sections and never claims: deployed, production, Spark, columnar storage, Azure, LangChain, "three agents", anonymised, 100 % availability, unique.

## D41 · Metrics
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Five headline numbers: quarantine backlog over time with rule deployments marked; values handled by learned rules per day; Claude calls vs calls avoided, and calls per 1,000 failing values; median time from issue to deployed rule; proposal acceptance rate next to the trial pass rate. Gold models: `gold.data_health_daily`, `gold.learning_loop_daily` (AI use included), and `gold.climate_hourly` (stretch). dbt source freshness on bronze. Definitions live in dbt docs and `docs/metrics.md`. The data DAG keeps running after the build to collect real history.

## D42 · Migration bookkeeping table
**Status:** Accepted · 2026-12-03 · **Type:** Custom (supports D9)
**Decision:** The migration runner records applied files in `ops.schema_migrations` (filename, sha256, applied_at), and stops with an error if an applied file's sha256 has changed.
**Why:** `ops` holds run logs, so the record belongs there. The checksum enforces D9's "an applied migration is never edited" instead of relying on discipline.
**Alternatives:** `public.schema_migrations` (v1 style); Flyway or Alembic, which keep the same kind of table.

## D43 · Airflow image Python version
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** The image builds from `apache/airflow:3.3.0-python3.12`, not the plain `3.3.0` tag (which ships Python 3.13).
**Why:** The pins and the Airflow constraints file were checked for Python 3.12, and local tests run on WSL's Python 3.12, so containers and tests use the same Python.
**Alternatives:** Python 3.13 with the 3.13 constraints file (pins not re-checked).

## D44 · Password for the `switchyard_bi` role
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Migration `012` creates `switchyard_bi` (login, no password) and its read-only grants on `gold`, including default privileges for future gold tables. `make bi-password` sets the password from `SWITCHYARD_BI_PASSWORD` in `.env`, passed to psql through an environment variable and quoted by psql, never on a command line. No password in any committed file.
**Why:** Grants stay versioned and reviewed with the schema; the secret stays in `.env` (D21).
**Alternatives:** Role created outside migrations by a script; roles and passwords managed by infrastructure-as-code with a secrets manager (company practice).


## D45 · Business key format in bronze
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** `business_key` is the contract's `records.business_key` fields as text joined with `|`; for Sensor.Community that is `<sensor.id>|<timestamp>` (e.g. `12345|2026-12-03 14:15:26`). A reading with a missing key part is still stored in bronze: the missing part becomes empty text, the pull logs a warning with the count, and the gate quarantines the reading (D32). The pull never fails for it.
**Why:** Readable in SQL, and `|` appears in neither part. Bronze keeps every reading as delivered, and one bad reading never blocks a pull whose retries read the same file (D28).
**Alternatives:** A JSON array as the key; separate typed key columns; failing the whole pull on a missing key part.


## D46 · Starting rules (`rules.yaml` v1)
**Status:** Accepted · 2026-12-03 · **Type:** Standard (plausibility checks)
**Decision:** Version 1 holds three `range` rules, all `error`, in silver units: `temperature_c` −40…60, `humidity_pct` 0…100, `pressure_hpa` 870…1085. The pressure bounds sit at the WMO world records: 870 hPa (Typhoon Tip, 1979) and 1083.8 hPa (Agata, 1968, stations below 750 m), rounded up to 1085. No rejects or repairs.
**Why:** Only impossible values fail, so the real SY-05 problems (stuck pressure 597–709 hPa, −140…−148 °C, humidity 118.99 and −6) reach the AI loop as issues instead of being fixed by hand.
**Alternatives:** Warn bands now; tighter Dutch bands; hand-written `reject_when` rules for the known error values.

## D47 · Local test dependencies
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** `requirements-dev.txt` also pins `pydantic`, `pyyaml`, `psycopg[binary]` and `requests` at the same versions as `requirements.txt`, installed into the local `.venv`. Tests run on the host with `make test`; CI installs the same file. The install replaced PyYAML 6.0.4 (pulled in earlier by pre-commit) with the pinned 6.0.3; `pip check` found no broken requirements.
**Why:** The gate and its tests load the real contract and rules files and import `lookup` from `ingest.py`, and pytest isn't in the Airflow image.
**Alternatives:** pytest inside the container; a rules engine that doesn't import contracts.

## D48 · Same-key twins
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** Bronze keeps every version (D30). Per silver key, the gate keeps only the value from the highest bronze id in a run and counts the others as `twins_dropped`. The silver upsert overwrites only when the incoming `bronze_id` is at least the stored one. Known limits, both next steps: ingest's `changed` counts only versions that match earlier pulls, not twins inside one pull; an older quarantined twin is not marked `superseded`, and a newer version that fails leaves the older clean value in silver.
**Why:** "Latest wins" stays deterministic, and one statement never updates the same silver row twice (seen on real data: sensor 72226, two readings for 2026-12-03 15:10:00 in one pull).
**Alternatives:** Route every twin and de-duplicate only the silver insert; `DISTINCT ON` per reading; count twins in ingest with a window function.

## D49 · Gate details
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:**
- A value that is null after the contract's null spellings and the repairs, and that fails no check, gets no silver row and no quarantine row. It is counted: `values_checked − clean − warned − quarantined`. A `not_null` rule quarantines nulls for a metric.
- Cast: the text must fully match a plain number before `Decimal()`. Anything else (`NaN`, `Infinity`, spaces, `1_0`) goes to quarantine as `not_a_number`.
- The contract's scale is applied right after the cast, so rules are written in silver units (pressure in hPa). `raw_value` keeps the text as delivered.
- `reason_codes` hold the rule type (`range`) or `not_a_number` / `missing_key`; `failed_rules` hold rule names.
- One run at a time through a Postgres advisory lock. The snapshot is the highest bronze id at the start of the run; safe because the data DAG runs pull, then gate.
- `code_version` is the first 12 hex characters of a SHA-256 over `gate.py`, `contracts.py` and `rules/engine.py`.
- Indoor readings and ignored value types are skipped after bronze. A new value type is logged as an alert with its count and stays in bronze only.
**Why:** Quarantine holds only problems a rule can fix, numbers stay exact, and silver stays a function of bronze, rules and code.
**Alternatives:** Quarantine every null; plain `Decimal()` parsing; a "running" row as the lock; a git SHA passed in through an environment variable.

## D50 · Remaining rule types and `silver.sensors`
**Status:** Accepted · 2026-12-03 · **Type:** Custom (supports D12)
**Decision:**
- Each rule type registers the severities it allows. `range`: `error` or `warn`. `reject_when`, `placeholder_to_null`, `linear_transform` and `not_null`: `error` only. Loading `rules.yaml` fails otherwise.
- `reject_when` (reject): `below`, `above` and `equals` (a list), any mix, at least one. A value below `below` or above `above` (both strict), or equal to a listed value, is rejected: quarantine status `rejected`, never replayed.
- `placeholder_to_null` (numeric repair): `values` (a non-empty list). A listed value becomes null.
- `linear_transform` (numeric repair): value × `multiply` + `add` (defaults 1 and 0), optional `round_to` (half away from zero, like Postgres `round()`), optional `when_below` / `when_above` (strict) so only values inside the band change. A transform that changes nothing fails validation. A value too large to round (beyond Decimal's 28-digit precision) is left unchanged, so one absurd value can't fail a gate run.
- `not_null` (check): no params. A null fails with reason `not_null`.
- Params are in silver units (after the contract's scale). Decimal maths only.
- The gate upserts `silver.sensors` in its write transaction from every outdoor reading it reads: sensor type and coordinates rounded to 2 decimals from the newest reading (a missing, non-numeric or out-of-range coordinate becomes null); `first_seen_at` / `last_seen_at` are the earliest and latest reading times. Raw coordinates are never logged.
**Why:** A rule that loads but does nothing is worse than one that fails to load. The band lets one rule fix a unit mix-up from some sensors (sensor 72226 sends hPa) without touching clean values, so the trial can show "clean changed 0". Reading times keep silver a function of bronze, rules and code, so a rebuild gives the same rows.
**Alternatives:** Severity documented, not checked; transforms on the whole metric only; a per-sensor rule scope (a design change, next steps); `now()` for the seen times.

## D51 · Replay and rebuild
**Status:** Accepted · 2026-12-03 · **Type:** Standard (supports D37)
**Decision:**
- Replay runs inside every gate run, before the new rows, in the same write transaction. It judges again the pending quarantine values whose `last_rules_version` differs from the current rules version, for their own metric only.
- A value that now passes becomes `replayed` (its old reasons stay as history) and, unless it is null, is upserted into silver. A value that still fails stays `pending` with its new reasons. A rejected value becomes `rejected`. Every value judged again gets the current `last_rules_version`, so it is tried once per rules version. `last_seen_at` is not touched: the source didn't send it again.
- `ops.gate_runs.replayed` counts the values judged again; the command also prints how many passed, were rejected or still fail.
- `make rebuild-silver` runs `python -m switchyard.gate --rebuild`: one transaction empties `silver.clean_values`, `silver.quarantine` and `silver.sensors` and judges all of bronze again. If it fails, nothing changes. Quarantine history (`first_seen_at`, `replayed` statuses) starts over. Rebuild reads all of bronze into memory: fine at this size, batching is a next step.
- Marking proposals `deployed` (D35) is built in SY-16.
**Why:** One run, one lock, one transaction: replay can't half-apply, and silver stays a function of bronze, rules and code.
**Alternatives:** A separate replay command and DAG task; an SQL truncate followed by a normal run (a failure in between leaves silver empty); marking `deployed` in SY-10.

## D52 · Rules v2: reject impossible cold
**Status:** Accepted · 2026-12-03 · **Type:** Standard
**Decision:** `rules.yaml` version 2 adds one hand-written rule, `temperature_c_impossible_cold`: `reject_when` with `below: -100` on `temperature_c`. Values around −140…−148 °C (seen on real data in SY-05) become `rejected`: known garbage, never sent to the AI and never replayed. The humidity 118.99 / −6 families and sensor 72226's pressure stay `pending` for the AI loop (Checkpoint C).
**Why:** Proves replay on real data (Checkpoint B): a merged rules change is applied to the waiting values by the next run. −100 °C sits well below the lowest air temperature ever recorded (−89.2 °C, Vostok, 1983) and well above the error family.
**Alternatives:** Leave the family for the AI; reject at −90 °C; per-sensor rules (next steps).

## D53 · Issues and profiles
**Status:** Accepted · 2026-12-03 · **Type:** Custom (supports D34, D36)
**Decision:**
- An issue groups `pending` quarantine values (never `rejected`) by source + metric + failed rule + sensor type. `failed_rule` is the value's `failed_rules` joined with `+`; an empty array uses its reason code (`not_a_number`, `missing_key`). Every pending value belongs to exactly one issue. The sensor type comes from the reading's own bronze payload through the contract path; a missing type is stored as `unknown`.
- The profile holds: count, sensors, pulls, the top 10 raw values (ties by text), min / median / max, the share that would pass after ÷10, ÷100, ×10 and ×100 (judged by the gate's own `evaluate` under the current rules), first and last seen, and the gate run, snapshot bronze id and rules version it was built from. Numbers are exact text, never floats. No sensor IDs or coordinates.
- `first_seen_at` / `last_seen_at` are reading times.
- A new group opens as `open`. A pending count of 0 makes an issue `resolved`, whatever its status. New pending values reopen a `resolved` issue. `waiting` and `dismissed` are set by the AI loop and the review app. Rows are never deleted.
- `python -m switchyard.issues` (`make issues`) refreshes all issues from quarantine in one transaction; one run at a time through an advisory lock.
**Why:** Issue counts add up to the pending total, so they can be checked against a plain `GROUP BY`. Real data needs ×100: sensor 72226 sends hPa, which the contract's ×0.01 turns into about 10.37 hPa. Reading times survive a rebuild.
**Alternatives:** One issue per failed rule (values counted twice); ÷10 and ÷100 only (D34 as first written); quarantine times for first and last seen.

## D54 · AI answer, prompt and call checks
**Status:** Accepted · 2026-12-03 · **Type:** Custom (supports D15, D16, D34, D36, D39)
**Decision:**
- Code lives in `src/switchyard/ai/`: `answer.py` (Pydantic answer models), `prompt.py` (request builder, aliases, fingerprint), `checks.py` (when to call or skip) and `config.py` (settings). All of it is pure; the database reads and the SDK call come in SY-08b.
- Settings live in `config/triage.yaml`, validated by Pydantic and changed only through pull requests: model `claude-haiku-5-5`, prices per million tokens ($0.10 input, $0.50 output for prompts up to 100,000 tokens), first call at 5 values over 2 pulls, a budget of 50 calls and $0.50 a day, 15 examples, 5 clean values, values cut at 50 characters, and a request capped at 32,000 characters (about 8,000 tokens).
- A tier-1 proposal holds only a rule type and its params, checked against the engine's registry, and the type must fit the verdict: TRANSFORM_RULE uses `linear_transform` or `placeholder_to_null`, REJECT_RULE uses `reject_when`, THRESHOLD_ADJUST uses `range` (error only, cut 4). When a proposal is accepted, Python adds source, metric, severity `error`, a name and the rule's `proposal_id`. NEED_MORE_DATA uses `proposal_type` `need_more_data` in the answer and NULL in `ops.rule_proposals`. Confidence is `low`, `medium` or `high`, for display only. Any invalid answer becomes NEED_MORE_DATA, with the reason logged.
- Examples are a fixed shuffle (SHA-256 of bronze id and metric): the first 15, shown in reading-time order, each with the other values from the same reading. Sensors become S1, S2, … in example order. The profile is sent without its gate-run stamp, so the fingerprint (SHA-256 of the exact request) changes only when the data does. The instructions call pass shares hints, not proof.
- Calls: `auto` for an open issue that was never answered and has at least 5 values over at least 2 pulls; `rules_change` for an open, answered issue whose last answer used another rules version; `manual` from the review app. Skips, in D16's order: `proposal_open`, `dismissed_unchanged` (same count and rules version as the last answer), `same_fingerprint`, `budget`. No re-asks on growth (cut 3).
**Why:** The shuffle spreads 15 examples over many sensors and pulls but stays the same for the same data, so the fingerprint catches repeat questions. Python owns names, scope and severity, so Claude can't break `rules.yaml`. Settings in a reviewed file follow the same path as rules and contracts.
**Alternatives:** The newest 15, or one example per sensor; Claude writes the full rule; settings in environment variables or code constants; a 0–1 confidence.

## D55 · AI calls and the triage run
**Status:** Accepted · 2026-12-03 · **Type:** Custom (supports D14, D16, D36, D38)
**Decision:**
- `python -m switchyard.triage` (`make triage`) runs one at a time. For each issue with pending values it finds the trigger (`auto`, `rules_change`, or `manual` with `--issue`), reads the context up to the gate run's snapshot, builds the request, runs the skip checks and makes at most one call. `--dry-run` does everything except the call and the writes, and prints trigger, skip reason, size and fingerprint per issue. A question over the size cap prints `too_large` for that issue, writes nothing, and the run goes on.
- `src/switchyard/ai/adapter.py` is the only module that imports the SDK. It sends the request with the API's structured output. The schema is the SDK's transform of `Answer`, with the free `params` object replaced by one that lists every param field of the allowed rule types (all optional), built from the registry, because the plain transform allows no fields there. `parse_answer` then checks the params against the chosen type. `proposal_type` and `verdict` are required in every proposal shape, because the transform doesn't require a field that has a default. The timeout comes from config and the SDK doesn't retry: a failed call is `api_error`, and the next run tries again.
- Every call and every skip is a row in `ops.ai_calls`, with the alias map stored in the response. An answer's proposals go to `ops.rule_proposals` as `proposed`; an invalid answer stores its NEED_MORE_DATA fallback as one proposal. An answered issue records `last_answered_at` and `state_at_last_answer`, and becomes `waiting` when it has a rule proposal. A manual ask is logged in `ops.decision_log`. Open proposals are rule proposals (never NEED_MORE_DATA) that are `proposed` or `approved`; usage counts calls since 00:00 UTC.
- `max_output_tokens` is 8000: Haiku 5.5 thinks by default (effort medium), and thinking tokens count toward the limit.
**Why:** The pure core stays untouched and tested; each piece of plumbing has one module. The dry run proves the questions on real data before any call costs money.
**Alternatives:** Per-type params in `answer.py`; no structured output; no proposal row for an invalid answer; SDK retries.

## D56 · Checkpoint D moved to Friday
**Status:** Accepted · 2026-12-03 · **Type:** Custom (changes D25's timing, not its cut order)
**Decision:** The build stops on 3 December after SY-17 (Checkpoint C evidence). Checkpoint D moves to Friday 4 December 2026 at 15:00 (Amsterdam); Block 5 runs on Friday with nothing cut. If D is missed then, cut steps 5–6 apply without debate. Lane B scaffolding runs in a second git worktree, on its own branch, while Lane A is typed in the main folder.
**Why:** At about 1.3× the time boxes, Block 5 would end near 05:30 and trigger cuts 5–6. A rested Friday block keeps the full scope and avoids tired mistakes. Separate folders mean an editor can never save into the wrong branch.
**Alternatives:** Keep D at 01:34 and apply cuts 5–6; move D to 05:00 that night.

## D57 · The trial
**Status:** Accepted · 2026-12-04 · **Type:** Custom (supports D35, D54)
**Decision:**
- `python -m switchyard.trial` (`make trial`) runs one at a time through an advisory lock. It tries every tier-1 proposal that is `proposed` or `trial_failed` and was never tried or is stale; `--proposal N` tries one now. Tier 2 and NEED_MORE_DATA are never tried.
- Scope: every value of the proposal's metric in bronze up to the last succeeded gate run's snapshot, all sensor types, through the gate's own `split`, `latest_per_key` and `evaluate`, in memory only. Old = the current rules; new = the current rules plus the draft. Python adds source, metric, severity `error`, the name `<metric>_<type>_p<id>` and `proposal_id` (D54).
- Per value: `fixed` (the issue's own quarantined values that leave quarantine, split into `fixed_to_rejected`, `fixed_to_clean` and `fixed_to_null`), `other_fixed` (other quarantined values that leave; reported, not a failure), `clean_changed` (a clean or null value whose route or number changes) and `unchanged`. Each test case runs as a raw value through `evaluate` with the draft in; for `clean`, a promised value must match as a number.
- The status becomes `trial_failed` when clean changed > 0, a test case fails, or fixed is 0; otherwise it stays `proposed`. Stored: `trial_results` (the full rule, counts, failed test cases with what really happened, passed, snapshot bronze id, code version), `trial_rules_version` and `trial_ran_at`.
- Stale = `trial_rules_version` differs from the current rules version. New bronze alone doesn't make a trial stale. A stale `trial_failed` proposal is tried again.
**Why:** The trial can't disagree with the gate, because it is the gate's code. Whole-metric scope matches where a merged rule really runs. A rule that fixes nothing isn't worth a review.
**Known limits:** For `equals` lists of values that are already out of range, clean changed is 0 by construction; the guard matters most for transforms. The trial reads all of a source's bronze into memory, like rebuild.
**Alternatives:** The issue's sensor type only; D35 as written (fixing nothing passes); stale on new bronze as well; the trial inside the triage run.

## D58 · Review function and deploy
**Status:** Accepted · 2026-12-04 · **Type:** Custom (supports D17, D35, D51)
**Decision:**
- `src/switchyard/review.py` holds the review logic that the Streamlit page and the terminal share: `python -m switchyard.review list | show ISSUE | accept PROPOSAL | dismiss PROPOSAL --reason TEXT | ask ISSUE` (`make review ARGS="…"`).
- Accept works only for a tier-1 proposal that is `proposed` with a fresh, passed trial. It sets `approved`, logs `accept` in `ops.decision_log` with the rule and its YAML, and prints the YAML built from `trial_results.rule` (the exact tested rule; empty params left out). The issue stays `waiting`. It never writes `rules.yaml`.
- Dismiss needs a reason and works on rule proposals that are `proposed`, `trial_failed` or `approved`. It logs `dismiss` with the reason. When no rule proposal of the issue is `proposed` or `approved` any more, an `open` or `waiting` issue becomes `dismissed`. This settles the trial-failed case too: the reviewer dismisses a failed draft with a reason.
- Ask Claude runs one manual triage call (D55) with all its skip checks.
- Every gate run marks the `approved` proposals whose `proposal_id` is in the running rules as `deployed`, with `deployed_rules_version`, in the same transaction as replay. No other status becomes `deployed`.
- Accept and dismiss lock the proposal and issue rows (`FOR UPDATE`), so two clicks can't both act.
**Why:** One function for page and terminal keeps the review rules in one tested place. Only approved → deployed keeps a skipped review visible. Dismissing every open draft ends the wait; triage asks again only when the data or the rules change (D16).
**Alternatives:** Accept also supersedes the issue's other proposals; any proposal found in `rules.yaml` becomes deployed; dismiss returns the issue to `open`, or leaves it `waiting`.

## D59 · dbt project and gold models
**Status:** Accepted · 2026-12-04 · **Type:** Standard (supports D7, D24, D41)
**Decision:**
- dbt lives in `dbt/` and runs inside the Airflow image (`/opt/dbt-venv`): `make dbt-build`, `make dbt-freshness`. `profiles.yml` is committed and reads the `SWITCHYARD_DB_*` variables, so no secret is in a file. dbt connects as the user that ran migration 012, so new gold tables are readable by `switchyard_bi`. No dbt packages.
- Staging is one view per silver and ops table in a fifth schema, `staging` (amends D7's four). `switchyard_bi` has no grant there. Gold views would have let `switchyard_bi` read silver and ops through them.
- Gold, rebuilt in full every run: `gold.data_health_daily` (pulls, gate counts, backlog, deployments) and `gold.learning_loop_daily` (learned-rule values, AI calls and skips, proposals, trials, decisions, time to deploy). One row per UTC day, matching the AI budget day (D55).
- The backlog is rebuilt from quarantine times: a value waits from `first_seen_at` until `last_evaluated_at` once it is `replayed`, `rejected` or `superseded`.
- A learned rule is the tested rule (`trial_results.rule.name`) of a proposal with a `deployed_rules_version`, so the name is joined, not guessed, and a later `superseded` status doesn't hide it.
- Source freshness on `bronze.raw_records.ingested_at`: warn after 15 minutes (about 3 missed pulls), error after 60.
**Why:** Standard dbt layering, testable staging, and five D41 numbers from two tables that Power BI reads through the read-only role.
**Known limits:** `rebuild-silver` restarts quarantine times, so backlog history restarts too. Deploy time is the proposal's `updated_at` (D58). A trial re-run overwrites the earlier one, so each proposal counts once, on its latest trial day.
**Alternatives:** Ephemeral staging (no database objects, keeps four schemas); Amsterdam days; incremental gold with a backlog snapshot per run (next steps).

## D60 · The two DAGs and failed pulls
**Status:** Accepted · 2026-12-04 · **Type:** Standard (supports D8, D38, D57)
**Decision:**
- `switchyard_data`, every 4 minutes: `pull_and_ingest` → `gate` → `dbt_build`. `switchyard_triage`, every 15 minutes: `refresh_issues` → `triage` → `trial`. Both: catch-up off, one run at a time, paused at creation, start date 4 December 2026 (UTC).
- This adds the trial to D8's triage DAG, so a new draft is tried within the same run and is ready for review without a manual `make trial`.
- Each task is a `BashOperator` running the same command as the Makefile, so a step runs the same way by hand and on a schedule. Retries 0: the next scheduled run is the retry. Every task has an execution timeout, and each DAG a run timeout, so a hung step can't block the next runs forever.
- A pull that fails (network, HTTP status, unreadable body) is logged in `ops.ingest_runs` as `failed` with its batch id, URL, HTTP status and error, then the task fails, so the gate and dbt skip that run.
**Why:** The data path never waits for the AI (principle 9). Failed pulls become visible in gold (`pulls_failed`) instead of only in Airflow logs.
**Alternatives:** D8 exactly (trial stays manual); triage triggered by an Airflow asset when the gate finishes (next steps); `@task` Python functions instead of the CLIs; retries with a delay.
