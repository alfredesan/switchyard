# Switchyard metrics

The five headline numbers from D41. Each comes from one of the two gold tables that dbt rebuilds in full on every data run (D59). Power BI reads them through the read-only `switchyard_bi` role, and each card is one measure in `powerbi/switchyard_cards.pbit`.

Days are UTC days, matching the AI budget day (D59).

## 1. Quarantine backlog, with rule deployments marked

- **Definition:** how many failed values are still waiting in quarantine at the end of each day. A value waits from its `first_seen_at` until it leaves `pending` (it is replayed, rejected or superseded). Days on which a rule was marked `deployed` are shown next to it, so you can see the backlog drop after a merged rule.
- **Gold:** `gold.data_health_daily.backlog_at_day_end`, read with `gold.data_health_daily.rules_deployed`.
- **Power BI measure:** **Backlog now**, the `backlog_at_day_end` of the latest day.
- **Known limit:** `rebuild-silver` restarts quarantine history, so the backlog history in gold restarts too. Deploy time is the proposal's `updated_at`.

## 2. Values handled by learned rules

- **Definition:** values that a learned rule decided each day. A learned rule is the tested rule (`trial_results.rule.name`) of a proposal that has a `deployed_rules_version`. The count adds clean values whose `applied_rules` include a learned rule (by `validated_at` day) and rejected quarantine values whose `failed_rules` include one (by the day they left `pending`).
- **Gold:** `gold.learning_loop_daily.values_handled_by_learned_rules`.
- **Power BI measure:** **Values fixed by learned rules**, the sum over all days.
- **Known limit:** only rules that came through a proposal count. A hand-written rule, such as v2's `temperature_c_impossible_cold`, is never counted here.

## 3. Claude calls vs calls avoided, and calls per 1,000 failing values

- **Definition:** calls made to Claude (every outcome except `skipped`) next to logged skips (proposal already open, dismissed and unchanged, same question already asked, budget used up). Calls per 1,000 failing values divides calls by the values first quarantined that day. A low number means the AI cost follows new problems, not data volume.
- **Gold:** `gold.learning_loop_daily.ai_calls`, `ai_calls_avoided` (split into `avoided_proposal_open`, `avoided_dismissed_unchanged`, `avoided_same_fingerprint`, `avoided_budget`), `new_failing_values` and `ai_calls_per_1000_failing_values`. Cost and tokens are in `ai_cost_usd`, `ai_input_tokens` and `ai_output_tokens`.
- **Power BI measures:** **Claude calls vs avoided** (calls / skips over all days) and **Calls per 1000 failing values** (all calls divided by all new failing values, × 1,000).
- **Known limit:** only logged skips count as avoided. A question skipped as `too_large` writes no row, so it is not counted.

## 4. Median time from issue to rule

- **Definition:** hours from the issue's `created_at` to the moment its proposal was marked `deployed`, as a median over the proposals marked that day.
- **Gold:** `gold.learning_loop_daily.median_hours_issue_to_deploy`.
- **Power BI measure:** **Median hours issue to rule**, the median of the daily medians.
- **Known limit:** a median of daily medians is exact only while there is one rule marked `deployed`. A gold per-proposal table would give a true median (next step). Deploy time is the proposal's `updated_at`.

## 5. Proposal acceptance rate, next to the trial pass rate

- **Definition:** acceptance rate is accepts divided by accepts plus dismisses in `ops.decision_log`. Trial pass rate is the share of proposals whose latest trial passed (clean changed 0, every test case passed, fixed above 0). Shown side by side, so a high acceptance rate can be checked against how often drafts really passed on history.
- **Gold:** `gold.learning_loop_daily.accepts`, `dismisses`, `acceptance_rate`, `trials`, `trials_passed` and `trial_pass_rate`.
- **Power BI measures:** **Acceptance rate** and **Trial pass rate**, both summed over all days before dividing.
- **Known limit:** a trial re-run overwrites the earlier one, so each proposal counts once, on its latest trial day. For `equals` lists of out-of-range values, "clean changed 0" holds by construction. With few decisions the rate moves a lot from one decision.
