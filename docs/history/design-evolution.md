# How the Switchyard design evolved: v1 → v4.1

Switchyard started as "an AI agent judges every record" and ended as "rules judge every value; the AI explains groups of failures and drafts rules that a human approves". Each step fixed a problem the previous version exposed.

## The versions

| Version | When | The idea | Problem found | What changed next |
|---|---|---|---|---|
| v1 | Jul–Aug 2026 | An AI agent (gpt-4o-mini) judges every record, gives a confidence and routes it to curated, rejected or human review | Too expensive and slow at volume, rate limits, different answers to the same question, and the pipeline stalls when the AI is down | Rules first; the AI only on what rules can't settle |
| v2 | 5 Nov 2026 | Rules first. Failures go to quarantine, a ledger check skips records already decided, the AI suggests fixes, and fixed records go back through the rules | The ledger only hits on exact repeats (215, 198 and 223 each get a new hash), and an AI that suggests new numbers is risky | A second fingerprint for the kind of problem, not the data |
| v3 | Nov 2026 | An issue signature groups records by problem. When a problem repeats, an AI drafts a new rule as code and opens a pull request | The AI still changed values, and AI-written code is hard to review | The AI only diagnoses; rules become config entries |
| v4 | 8 Nov 2026 | AI job 1 labels each quarantined value from a fixed menu. Python counts issues. AI job 2 drafts a rule entry. Backtest, pull request, CI, human approval, replay | Per-value labels add little for the engineer; the rule drafter (the useful part) was planned as a later phase | The design session below |
| v4.1 | 2–3 Dec 2026 | The AI works per issue: it explains a group of failures and drafts up to three rules of allowed types. Python tries each draft on history. A human approves through a pull request, and the pipeline replays the waiting values | — | This is what gets built |

## What v1 actually built

Phase 0 (July 2026): Docker Compose with Airflow and a separate Postgres, five numbered migrations, an idempotent migration runner and a smoke-test DAG, all verified on a live database. Phase 1: a first agent that judged one real Amsterdam weather reading with 0.95 confidence, routed it to curated and logged the decision. The agent called the OpenAI API directly, without LangChain. That code is preserved on branch `archive/v1-prototype` and tag `v1-prototype`.

## v4 → v4.1: what the design session changed

| Area | v4 | v4.1 | Decision |
|---|---|---|---|
| Source | OpenWeather, RSS, CBS | Sensor.Community climate sensors, Netherlands, every reading as sent (the averaged endpoint hides glitches) | D10, D27 |
| Layers | Bronze, silver, ops, gold | Plus a landing folder; one row per reading in bronze, one row per value in silver | D7, D29, D31 |
| Duplicates | Hash, in principle | Hash of the whole reading with an exclude list; exact copies dropped, real versions kept | D30 |
| Gates | One validation step | Three gates (pull, silver, dbt tests); only value-level failures go to quarantine | D32 |
| Rules | Checks and repairs | A registry of rule types, a fixed gate order (rejects before repairs), error and warn | D12, D33 |
| The AI's job | Label every quarantined value | Explain each issue and draft up to three rules; never per value | D15, D34 |
| AI-written code | Not allowed | Shown as a suggestion for a new rule type; never run; enters only as reviewed code | D15 |
| Proof before review | Backtest (later phase) | Trial on all in-scope history for every draft, before approval | D35 |
| Ledger | One table, per-value labels, cache by record hash | AI calls, proposals and an append-only decision log; cache by question fingerprint | D36 |
| Autonomy | Approve, merge, replay | L2: proposes and proves, a human approves, it applies and replays; silver can be rebuilt from bronze | D37 |
| Orchestration | One DAG | Two DAGs, so the AI can never delay or stop the data path | D8, D38 |
| Trust | Confidence threshold 0.85 | Confidence shown only; quality measured by acceptance and trial pass rates | D39 |
| Privacy and security | Not designed | Rounded locations, aliases for the AI, indoor sensors excluded, localhost ports, read-only reporting role | D40 |
| Proof of "smarter over time" | Not defined | Five headline numbers with exact definitions | D41 |

## Lessons along the way

- An AI that judges every record is the expensive, fragile version. Rules should do the routine work.
- Caching on the data rarely helps on live data; grouping by problem does.
- An AI that changes numbers, or writes code that runs, is hard to trust. One that explains and drafts, with a trial on history and a human approval, is not.
- The real value for an engineer is a tested fix, not a label.
- The pipeline must keep working without the AI.
