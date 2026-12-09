# Penny question bank: G523

[codex-g523.json](codex-g523.json) contains **132 distinct user turns in 124
cases** across 12 jobs. Eight are two-turn conversations. All case names,
amounts and activity are synthetic. G523 was authored independently of
G522, then converted to the same JSON schema; the banks are not deduplicated
against each other here.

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

`meta.sources` records 18 UK public sources: direct links, what they
informed and the date they were read (9 December 2026).
`meta.case_context` links cases to those sources. For example, [Monzo
Community's Left to Spend discussion](https://community.monzo.com/t/left-to-spend-date/151767)
shows confusion between balance, target and end date; the [MoneySavingExpert
weekly-pay thread](https://forums.moneysavingexpert.com/discussion/6676179/budgeting-when-paid-weekly-and-bills-are-monthly)
contrasts wages with monthly bills; [Emma's recurring payments
help](https://help.emma-app.com/en/article/how-can-i-check-my-recurring-subscriptions-hxlh8/)
distinguishes spotting a charge from cancelling the service. Sources inform
the wording and intent, not the correct behaviour of Sorted. No forum
quotes, usernames or customer transaction histories are used.

App research covered [the surface map](../../../CLAUDE.md),
[Product](../../../PRODUCT.md), [Behaviours](../../../BEHAVIOURS.md) and
[the tool catalogue](../../../PENNY_TOOLS.md). Capability labels follow
[the tool outputs](../../../backend/app/services/penny_tools.py) and
[Penny's live rules](../../../backend/app/services/penny_agent.py).
Coverage includes Home's cash estimate, Spend and Spend shape, Upcoming's
date and account forecasts, Planning's goals and Cards, Penny's payday
plans and conversations, and the Accounts, Settings, Tax and Receipts
paths. Retired Insights and the Grow redirect are not separate chat views.

## Load and use

Validate with G522's shared loader and G521's offline CLI, from the repo root:

```bash
backend/.venv/bin/python backend/scripts/penny_model_eval_g521.py \
  --validate-bank docs/penny/question-bank/codex-g523.json
```

- The shared JSON shape is `meta`, `must_not_defaults`, `questions`. Each
  case has an ID, category, `answerable_today` and ordered turns. Each turn
  contains `user`, `expected_tools` and `must_include`. When several tool
  routes are possible, the structural rules distinguish alternatives
  from tools that must all be called.
- **52 turns in 49 cases** use the existing G521 demo (8 December 2026,
  Europe/London). **80 turns in 75 cases** have extra synthetic preconditions
  in `note` and must not be scored against the standard demo. No live model
  run was made; validation loads the data and verifies its structure, not
  a model's answers.
- `meta.case_context` records each screen key, fixture and per-turn support:
  **97 answerable**, **4 clarify**, **14 partial**, **17 unsupported**.
  Clarification is a supported response when the user has not supplied a
  required parameter. The **31 cases** with a limited or unsupported turn
  have explicit `gap` notes. These distinguish missing capabilities
  (for example, issuer statement data or an actual money transfer) from
  available but bounded answers (for example, `spend_from` headroom or a
  bill's `account_name`).
- `money_from_truth`, `date_from_truth` and `name_from_truth` reference
  engine-computed G521 values. `structural` rules record the required
  meaning, and the `g521_check` structural rule preserves native G521
  predicates for tool arguments, exclusions, fixtures and wording. Its
  nested `check` can be passed to the G521 scorer after binding any
  `{"fact": "bills.0.2"}` reference to the named truth result. The shared
  validator loads these rules but does not execute them. Check semantic
  details such as which amount belongs to which account as well.
