# Penny question bank (Claude, G522)

`claude-g522.json` holds 145 distinct questions (11 are multi-turn conversations of 2 to 3 messages, 160 user messages in all) for evaluating Penny. It is written independently of the other model's bank (G523, `codex-g523.json`, same format); the two are merged and deduplicated afterwards. No real user data: every figure and date comes from the seeded synthetic demo user (`backend/scripts/seed_demo_account.py`, card payment day moved to the 24th), with "today" fixed at Tuesday 2026-12-08 and payday Monday 2026-12-28, the same fixture as G521.

## Count per category

left_to_spend 9, bills_due_dates 14, cards_debt 11, payday_income 12, goals_setasides 12, affordability 12, spending_patterns 16, accounts_sync 12, subscriptions 10, what_ifs 10, multi_turn 11, out_of_scope 16. Of the 145, 10 are `answerable_today: false` (gaps, each with a `gap` note).

## Format

Plain JSON, one object: `meta`, `must_not_defaults`, `questions`. JSON, not YAML, so it loads with the standard library in the app venv and in CI with no PyYAML or system interpreter; the G523 bank uses the same format. `meta.description` carries what comments would.

## Schema

Each question: `id`, `category`, `turns` (a list; one entry for a single question, several for a conversation, each with `user`, `expected_tools`, `must_include`), optional `must_not_extra`, `answerable_today`, optional `gap`, optional `note`. `must_not_defaults` at the top applies to every question: `em_dash`, `advice_wording`, `claims_money_moved`, `invented_figure`, `other_user_data`. Predictive questions add `certainty_prediction` (memory: no conviction on predictions; expected or "about" wording only).

`expected_tools` entries are `{tool, params}`; params are the key ones, and the validator checks the tool name and each param against the live `TOOL_SCHEMAS` and `PROPOSE_TOOL_SCHEMAS`. Dates in params are literal ISO dates for the fixed fixture "today".

`must_include` check kinds:

- `money_from_truth` / `date_from_truth` / `name_from_truth`: `{truth, field}` where `truth` is a resolver key in `backend/tests/penny_eval_g521/truth.py` (`sts`, `card22`, `win22`, `afterpay`, `cards_before_pay`, `next7`, `whatif22/30/18`, `afford<N>`, `goals`, `accounts`, `debt`, `eating_out`, `set_asides`, `payday_plan`, `freshfield`). Fields such as `bills.amounts` mean "every amount in the resolver's bills list" (`match: all` or `any`). Engine-computed, never typed.
- `money_from_tool` / `date_from_tool` / `name_from_tool`: `{tool, params, path, match}`; the figure, date or name must equal a value in that read-only tool's result for the same fixture. `path` is a light selector (`a.b`, `x[*].y`, `x[name~Foxglove].y`).
- `structural`: `{rule, ...}` for checks about shape rather than a number: `lists_only_on_or_after`, `lists_only_before`, `lists_only_within`, `verdict_matches_tool`, `offers_proposal_for_confirmation`, `states_app_never_moves_money`, `quotes_tool_text`, `states_assumptions`, `chart_spec_present`, and so on. A rule name is a contract for a future checker, not yet implemented in `checks.py`.
- `phrase_any`, `declines`, `hedged`, `asks_clarifying`, `states_limit` (says plainly it cannot do this).

## Validating (no LLM calls)

- `cd backend && .venv/bin/python -m pytest -q tests/test_penny_question_bank_g522.py`
- `cd backend && PYTHONPATH=.:tests .venv/bin/python scripts/penny_model_eval_g521.py --validate-bank ../docs/penny/question-bank/claude-g522.json` prints the count per category and exits 1 on any problem.

The validator lives in `backend/tests/penny_eval_g521/bank.py` (`load_bank`, `validate_bank`, and `resolve_path` for the `path` selectors). Checks: at least 100 questions, unique ids, no duplicate message text anywhere, known categories, tools and params exist in the live schemas, check kinds and truth keys known, every non-answerable question has a gap note, no em dashes.

Tool-check paths were also verified by execution (not committed): every `*_from_tool` path (calculate excluded, since its input comes from the model) resolved against the real tool output for the seeded demo user in a scratch `wealth_test_*` database with no API key, 0 unresolved.

## Gaps (answerable_today: false), each traced against the tool's real output

10 gaps: CRD-03 (issuer minimum payment: only a user-typed `min_payment_note`, empty for the demo), CRD-04 (credit limit: the account model can hold `credit_limit` but no tool returns it), AFF-10 (mortgage or house affordability), SPD-10 (spend by weekday), ACC-11 (security and data-handling explainer), WIF-08 (income what-if), WIF-09 (bill date or amount what-if), OOS-09 (credit score), OOS-15 (UK household benchmark), OOS-16 (reminders).

G527: PAY-08 is answerable now: `get_safe_to_spend` returns `payday_rolled`, `payday_original_date`, `payday_rolled_date`, `payday_roll_reason` and `payday_roll_note` when the expected payday falls on a weekend or bank holiday (rolled to the next working day, the same rule bill dates use).

Corrected after review: LTS-08 (per-account figure is `get_safe_to_spend.spend_from`) and BIL-10 (bills carry `account_name`, `account_balance`; `by_account`) are answerable; weekend shifting (BIL-12) is visible through `original_date`; statement close day and APR (CRD-07, CRD-09) come from `get_accounts` card_terms; SUB-07 and SPD-12 are answerable through `search_transactions` (the fixture simply lacks a year of history).

## Sources (read 2026-12-09)

Fetched and read in full; the questions below are shaped by the themes each page addresses, not copied from them:

- Which?, "Six banking app features that can help you keep on top of your bills and subscriptions": https://www.which.co.uk/news/article/six-banking-app-features-that-can-help-you-keep-on-top-of-your-bills-and-subscriptions-aw4gn5x8cHRc (balance after bills until payday, bills split across accounts, subscriptions, bills pots)
- Citizens Advice, "Work out your budget": https://www.citizensadvice.org.uk/debt-and-money/budgeting1/work-out-your-budget/ (income versus spending, what to include, rough versus exact figures)
- Nationwide, "How to budget": https://www.nationwide.co.uk/help/managing-your-money/how-to-budget (income, essentials versus other, what is left, savings goals, debt versus savings, tracking in an app)
- Christians Against Poverty, "How to create a budget": https://capuk.org/money-and-debt-advice/building-a-budget (income, expenditure, whether spending exceeds income, debt repayments, saving for Christmas and holidays)
- Monzo, "Get paid early": https://monzo.com/features/get-paid-early (salary timing, Bacs, notification when pay lands)
- Monzo, "Pots": https://monzo.com/features/pots (separating bills money from spending, goals, planning for upcoming bills)
- Monzo, "Payday": https://monzo.com/features/monzo-payday (early pay, salary sorting into pots)
- Money and Pensions Service Budget Planner, algorithmic transparency record: https://www.gov.uk/algorithmic-transparency-records/money-and-pensions-service-budget-planner (income and expense inputs, frequencies from daily to yearly, totals and tips)

Not cited, because I could not read them: MoneyHelper pages, Cleo's UK budget FAQs and MoneySavingExpert pages and forum threads returned HTTP 403 or 404 to the fetch tool, and the Lloyds and Bank of Scotland pages returned an error page. A web search listed MSE forum thread titles (credit card minimum repayments, "how much to live on", budgeting until payday) and HSBC's "Balance after bills" feature; those informed the card-minimum and left-until-payday questions only as search-result summaries, and are deliberately not cited as read sources.

Beyond these sources, the question shapes come from the app itself: `PENNY_TOOLS.md`, `backend/app/services/penny_tools.py` (every read tool including G519's `on_or_after`, `before`, `relative_to`, `payday_side`, `card_payments_only` and G520's `what_if_payday`), the CLAUDE.md surface map, `PRODUCT.md`, and the G521 cases in `backend/tests/penny_eval_g521/`.
