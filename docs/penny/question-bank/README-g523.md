# Penny question bank: G523

[codex-g523.yaml](codex-g523.yaml) contains **132 distinct user turns in 124 cases**.
Eight cases are two-turn conversations. All names, dates, amounts and data
scenarios are synthetic. This bank was authored independently of G522.

| Job | User turns |
| --- | ---: |
| Left to spend | 10 |
| Bills and dates | 11 |
| Cards and debt | 11 |
| Payday and income | 10 |
| Goals and set-asides | 11 |
| Affordability | 10 |
| Spending patterns | 12 |
| Accounts and sync | 12 |
| Subscriptions | 9 |
| What-ifs | 8 |
| Multi-turn follow-ups | 16 |
| Scope, advice and refusal controls | 12 |

## Research

The bank's `sources` records 18 UK public sources with direct links, what each
source informed, and the date it was read (9 December 2026). A case's
`source_ids` links to that record. For example, [Monzo Community's Left to
Spend discussion](https://community.monzo.com/t/left-to-spend-date/151767)
shows confusion between balance, target and end date; the [MoneySavingExpert
weekly-pay thread](https://forums.moneysavingexpert.com/discussion/6676179/budgeting-when-paid-weekly-and-bills-are-monthly)
contrasts wages with monthly bills; [Emma's recurring payments
help](https://help.emma-app.com/en/article/how-can-i-check-my-recurring-subscriptions-hxlh8/)
distinguishes spotting a charge from cancelling the service. Sources inform
the wording and intent, not the correct behaviour of Sorted. No forum
quotes, usernames or customer transaction histories are used.

App research started from [the surface map](../../../CLAUDE.md),
[Product](../../../PRODUCT.md), [Behaviours](../../../BEHAVIOURS.md) and
[the tool catalogue](../../../PENNY_TOOLS.md). Capability labels follow
[the registered tools and dispatcher](../../../backend/app/services/penny_tools.py)
and [Penny's live rules](../../../backend/app/services/penny_agent.py),
rather than older planning notes.

| App surfaces checked | What the bank tests |
| --- | --- |
| Home | Cash forecast versus balances and credit; per-account headroom, stale data and buying decisions. |
| Spend and Spend shape | Pay period versus calendar dates; refunds, transfers and currencies; references versus targets. The retired Insights route is not a separate screen. |
| Upcoming | Server-side date and card filters; paying account, pending payments, set-asides and confirmed app-only edits. |
| Planning, Grow redirect and Cards | Long-term goals, savings buffer and debt; the ladder itself is not a Penny read. |
| Penny | Payday plans, what-ifs and follow-up scope. `/penny` uses the `other` screen key. |
| Accounts, Settings, Tax and Receipts | Activity, sync and consent; preferences; recorded tax facts versus advice; no receipt-line read. |

## Load and score

From the repository root, validate the structure and list cases offline:

```bash
backend/.venv/bin/python backend/scripts/penny_model_eval_g521.py \
  --bank docs/penny/question-bank/codex-g523.yaml --list-bank
```

The file uses JSON syntax, a subset of YAML 1.2, so the loader needs only
the standard library. The schema is versioned. Each case has a stable
`g523-` ID, a job, a screen key, source references and ordered turns; one
case is one conversation. No tool or application module is imported by
the offline list operation.

- `g521-demo`: **52 turns in 49 cases** use the existing synthetic demo
  (8 December 2026, Europe/London). `--bank` adds an opt-in selectable corpus
  to G521, without changing its original 29 messages. Use `--tag` with a
  case's job or `--only` with exact IDs. `--max-turns` keeps threads intact.
- `custom`: **80 turns in 75 cases** have explicit fixture preconditions and
  grading criteria. They are listed offline, but not run against the demo.
  Explicitly selecting one for a live run is refused. Unless specified
  otherwise, use the same date and time zone when building these fixtures.
- `support` describes the literal ask: **91 answerable**, **24 partial**
  with limits, **17 unsupported**. A refusal can be demo-ready.
  `gap` distinguishes unavailable inputs or app capabilities from a wrong
  model answer. `tools` names the expected route or alternatives; a
  `propose_*` route prepares an app change only, never a bank action.
- `expect` states the complete semantic rubric for a reviewer.
  `checks` uses native G521 assertions for figures, dates, positive and
  negative evidence, and exact tool arguments where practical.
  `truth` names an engine resolver; `{"fact": "bills.0.2"}` reads from its
  output, not from the model's answer. With no explicit tool check, a
  non-empty `tools` list supplies an any-of routing check. G521 also applies
  grounding, copy rules and, on marked turns, prediction hedging. Check
  semantic details such as which amount belongs to which account against
  `expect` as well; one passing token match is not a complete verdict.

Use `--rescore RESULTS --bank PATH` on saved results without calling a
model. An actual model run still requires the existing G521 live flags,
a budget and a separate scratch ledger; it seeds only a disposable test
database. No model runs were made to create or validate this bank.
