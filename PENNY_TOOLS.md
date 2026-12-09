# PENNY_TOOLS.md, Penny as an agent over the app's engines

Status: **Ground-up loop-first rebuild, owner decision 2026-08-26**,
superseding the original phased plan below (kept for record, see
"Phasing" section). Why: the first live question asked of the phased
build, "How can I improve my entertainment spending", was captured by the
deterministic ladder's category-synonym match on "entertainment" and
confidently answered with a current-period total, a different question
than the one asked, and the tool-calling loop that could have actually
reasoned about it was never even consulted.

Catalog expanded 13 -> 17 tools, 2026-08-27, driven by a screen-by-screen
question inventory (see "Coverage checklist" below): four new tools
(`get_today_brief`, `get_recurring_payments`, `get_account_activity`,
`get_mirror`), `get_page_explainer` replaced by a single `explain(topic)`
covering three new registries (jargon terms, headline-number reconciliation,
how-do-I action walkthroughs) on top of the original page/topic copy, and
an enrichment pass wiring through why-fields six existing tools were
dropping (`get_debt_position`, `get_upcoming_bills`, `get_insights`,
`get_accounts`, `get_goals`, `get_spend_verdict`). All still read-only,
uid-scoped, currency-aware, raw+formatted GBP.

---

## The problem (unchanged diagnosis, now acted on fully)

One message takes one trip: question, then roughly 4,900 lines of hand-built
routing in `backend/app/routers/can_i.py` (synonym tables, domain ladder,
per-screen vocabulary, out-of-scope gate), then one engine's facts, then one
Haiku call that phrases them. The model never comes back to the app, so
every new question shape needs another rung of routing code. Phase 1 let the
loop answer only the ladder's terminal refusal; the entertainment-spend bug
showed that a confident wrong route never REACHES a refusal at all, so a
fallback-only loop can never fix the class of bug it exists to fix.

---

## The change

Penny's backend runs a tool loop, and now runs it FIRST. The model receives
the message plus a catalog of tool schemas and may reply with a tool call
instead of text. The backend executes the tool against the existing engine,
appends the compact JSON result, and calls the model again. Capped loop,
then a final phrased answer.

Doctrine holds: tools ARE the deterministic engines. The model gains agency
over retrieval, which engine to consult, what to search, and keeps zero
agency over arithmetic and verdicts. Every tool returns pre-derived verdict
words, hedged dates, and pre-formatted GBP strings the model must quote
verbatim. The LLM decides what to look up, never what the numbers are.

---

## Tool catalog

| Tool | Backs onto | Returns |
| --- | --- | --- |
| `get_safe_to_spend` | `compute_safe_to_spend` (`analytics.py`) | cash-led Left to spend after bills and set-asides, plus card growth as a separate fact with repayment wording/due date and a fallback reserve only when no repayment series is learned. G336, G436: `spend_from` (`{name, bank, amount, requires_move}`: each current account's own figure after its payments, goals and set-asides, which adds up to the left-to-spend figure apart from set-asides paid from a non-current account; per current account that can give at least £5 without going short, from the Home eligibility via `penny_consolidation.classify_sources`), `excluded` (pots, savings, credit cards) and `own_account_moves_change_total: false`: a suggested move between the user's own accounts never changes the figure. G527: `payday_rolled`, `payday_original_date`, `payday_rolled_date`, `payday_roll_reason` (`weekend` or `bank_holiday`) and `payday_roll_note` are present ONLY when `next_payday` falls on a weekend or an England and Wales bank holiday; the usual landing date is the PREVIOUS working day (Kevin 2026-12-09; weekends and bank holidays skipped, chaining back across Easter or Christmas), the opposite of bill dates, which still roll forward (`analytics._next_working_day`); the wording is hedged ("Pay usually lands on ..."); it is a note only, no figure or window moves and nothing uses the rolled date. G481: each account is its cash now less whatever its payments before payday exceed its money in before payday (money in only offsets payments and never adds); Penny reads the same per-account figures Home reads |
| `get_upcoming_bills` | the cashflow engine, `_compute_cashflow_patterns` LIVE on a cache miss (mirrors `GET /cashflow`, audit fix 2026-08-26) | hedged, dated bill and income events, each with account name/bank/balance, kind, pending/edited/days-past-due/original-date/rule_label state (enrichment pass, 2026-08-27); G519 (2026-12-08): optional server-side filters `on_or_after` (inclusive ISO date), `before` (exclusive), `relative_to: "payday"` with `payday_side` (`before` or `on_or_after` the next payday) and `card_payments_only`; the model never filters dates itself; every item carries ISO `expected_date`, `weekday` and `days_away`; one `expected_income` figure (`amount`, `date`, `weekday`, `days_away`) is Left to spend's `payday_income`, the same total Home and Upcoming build from, never an individual predicted credit's amount; lists are capped (10, or 30 when filtered), so `truncated`, `bills_total` and `income_total` give the true counts and Penny says "and N more", never calling a truncated list complete; also `observed_income` (G362): pay that has already landed, display only; `insufficient_data` only when the user has no connected accounts at all |
| `search_transactions(q, category, merchants, from, to, txn_type, as_table?, amount?, transaction_ids?)` | the same query builder as `GET /transactions/search` | at most 20 compact rows plus `matched_*` totals; G243: `match_kind` (`text`, `category` or `filters`) says how the rows matched, and a text that matches no merchant but names one of the user's own categories (built-in or custom) falls back to that category (`matched_category`, `match_note`); G254: names match ignoring case, spaces, punctuation and suffixes (LLC, Ltd, .com), `amount` matches the home amount, `original_amount` or a figure in the description, nothing found falls back to the user's closest own merchant (`match_kind: fuzzy`, `matched_merchant`), `transaction_ids: "last_result"` re-reads the previous answer's rows (ids stored on the chat, never sent to the client), rows carry `fx` only where the row states a rate or fee and `fx_fields` counts them |
| `get_accounts` | account service, plus a twin of `accountKind.ts`'s substring classifier (kind/dormant have no backend field), `preferences.home_pinned_accounts`, `sync_freshness.last_bank_sync` | balances, names, providers, types, kind label, status, dormant flag, pinned, last_synced; never credentials or tokens |
| `get_spend_verdict(period_offset)` | the spend verdict service | reading (with "move" jargon translated to plain prose), pills, pace, quiet_flags, unresolved (count/materiality/largest), moved breakdown by kind, notables' cause lists and consequence lines, period.closed/days_left (enrichment pass, 2026-08-27) |
| `get_savings_position` | savings cashflow | current savings, Savings-tab surplus semantics, and (B60) the buffer's own setting: `target_type` (months or amount), `target_months`, `account_names` (labelled, a holder-named account is never named), `days_covered`. The Grow ladder rung states (`starter_buffer`, `full_fund`) are not returned: they need the whole Grow computation, which is too heavy for a chat lookup |
| `get_debt_position` | debt plan engine | balances, plan state, terms asked never assumed; per-card `repayment_plan` (G475: the user's own plan for that card, its schedule label and next payment, never called a goal or savings), rate_schedule/classification/classification_evidence/movement.monthly-basis-periods_used/potential_monthly_interest/usage(_conflict), plus top-level scenario_b, extra_to_clear, transfer_routes (refinance_options) (enrichment pass, 2026-08-27). **G525 (2026-12-09)**: each card carries a `statement` block from STORED data only (no provider call): `credit_limit` (Finexer limit on the account, null with `limit_known: false` when none is stored, never guessed), `utilisation_pct`, `statement_balance` with `statement_balance_basis` (the engine's estimate from the card balance and transactions since close, or the user's own entered figure; never an issuer statement), `statement_close` and `payment_due` (ISO `date`, `weekday`, `days_away`, as G519), and `minimum_payment` with `minimum_known` and `minimum_source`. The minimum is known only when a numeric `minimum_payment` is recorded on the card terms or supplied by issuer data on the account; otherwise it is null, `minimum_known` is false and the model must say it is not known, never estimate it, and never present a fixed or learned payment or the free-text `min_payment_note` as the minimum. Statement figures are hedged (`hedge`). Kept in the block rather than a new tool so a card's balance, rate and statement answer in one call. Over MCP the block passes through `mask_output` unchanged apart from the usual rules: banking identifiers dropped by key (F40), advice fields dropped (F42), no transaction rows; the block holds facts only |
| `get_goals` | `app.routers.commitments.list_commitments` (the same route Planning's Commitments block calls, replacing a thin `commitments_col` read, 2026-08-27) | active/done savings goals (a card repayment plan is NOT a goal and is never listed here, G475) with progress, per_period_slice (this period, eased if so), usual_slice, eased_this_period (G228), paid_from and paid_from_inferred (G230: the current account the contribution leaves, and whether that is a guess from recent transfers, so hedge it), periods_left, on_track, feasibility(_note), pace_note, shared_pot_goals, funding_pots |
| `get_investment_value` | `app.services.investment_growth.account_value` and `price_dating` over the user's `investment_accounts` (G338, renamed from `get_investment_growth`: investments are a value snapshot; user scoped, optional `account` name filter, max 5) | per account: `name`, `provider`, `value` (`{raw, formatted}`), `prices_as_of`, `prices_oldest`, `price_confidence` and the `caveat` sentence ("Estimated from your holdings and recent prices. For the exact value, check <provider>."); or `status: "no_holdings_yet"`; always `capital_at_risk`. No gain, growth, return or paid-in figure is returned or computed. Read only; exposed over MCP as `accounts:read` |
| `check_affordability(amount, timeframe?)` | `app.services.affordability` (extracted from the deleted ladder's own what-if arithmetic) | a final, quote-verbatim `verdict` sentence, the £ figures raw+formatted, nearest-yes/savings-pace facts; `ask_when: true` + `timeframe_assumed: "current_period"` when a large amount was judged against the current period for lack of a timeframe (restored ladder behaviour, audit fix 2026-08-26) |
| `get_category_spend(category?, months?, as_table?, as_chart?, categories?)` | `compute_spend_verdict` (this period) + raw transaction rows (top merchants / N-month total), home-currency filtered the same way `_load_period_txns` is (audit fix 2026-08-26) | per-category totals, payment counts, top 3 merchants — server-aggregated, never summed by the model; G243: `category` accepts any of the user's categories, custom included, case-insensitively (`categories.resolve_category_name`), and a name that is no category returns `category_recognised: false` with `available_categories`; G265: `months` without `category` is a per-category aggregate over the window, and every result carries a deterministic `period.label` |
| `get_insights` | `savings_insights_col`, ordered the same way GET /savings-insights orders it | title, summary (the tip's own dated facts), triggered_by, deadline_at, is_new, return_reason. G283 (2026-10-17): no saving estimate, no verified or saved figure, no value-delivered summary; the tool never claims or estimates a saving and never names a best option |
| `explain(topic)` | one flat registry in `penny_tools.py`: fixed screen/topic copy moved verbatim from the deleted ladder, PLUS four new registries (2026-08-27) | (a) per-screen/topic copy (isa_capability/saving_vs_investing/categorisation), (b) 14 jargon-term definitions grounded in code, (c) 8 headline-number reconciliations (what a figure includes/excludes and which sibling it disagrees with), (d) 13 how-do-I action walkthroughs, (e) 16 UK money-basics explainers (isa-allowance, cash-vs-ss-isa, lisa, personal-savings-allowance, emergency-fund, high-interest-debt-first, pension-match, pension-tax-relief, compound-interest, investment-fees, diversification, dividend-allowance, cgt-allowance, tax-year-dates, premium-bonds, marriage-allowance), imported from `app.content.money_basics.MONEY_BASICS` (the retired "Money basics" rotating Home card's own content, now grounding here instead) rather than copy-pasted, so the two can never drift; unknown topic returns the full valid-key list. 63 keys total (`checkpoint` is a second key aliasing `aim`'s own entry, same concept named both ways in the app, so 62 distinct pieces of copy). Replaces `get_page_explainer`. F16 (2026-09-10, reworked same day after rejection in review) added `mcp_connector` — what the MCP connector is, that it's read-only with no raw transactions, where to get the URL (Settings' Connected assistants card), that sign-in is required, and the Plus tier it ships on (B53: Connect and Max were replaced by Plus). `MCP_CONNECTOR_ENABLED` (A17) gates the topic's EXISTENCE, not its copy: on a deployment where the flag is off (production, pending the Finexer compliance answers), `mcp_connector` is not a valid topic at all — absent from this tool's own description (`_explain_tool_description`, read at call time so a test can monkeypatch the flag), absent from `_exec_explain`'s unknown-topic valid-key list, and unreachable by any path. The first pass instead wrote a second not-yet-available copy variant for the flag-off case; rejected, because A17 exists specifically so a connector-off deployment ships with the connector entirely absent (hidden from Settings, stripped from the legal pages), and describing it at all, even to say it isn't live yet, puts it back into production through a different door and promises timing Kevin has not committed to. There is exactly one reply string, `_MCP_CONNECTOR_REPLY`, used only when the flag is genuinely on. |
| `get_tax_position` | `app.routers.chat.build_tax_fact_pack` (shared with `answer_tax_question`, extracted 2026-08-26) | the user's OWN income, pension, adjusted net income, personal allowance remaining, Child Benefit status |
| `get_today_brief` | `app.services.companion.compute_today_items` (the engine behind `GET /today`), live plus a `payday_preview=1` fallback when nothing is live | the companion feed items (move/payday_plan/cliff/celebration/ask/rhythm/needle/intent_pace/trajectory), with `move` items' full plan (plan_dest, source legs, covered, sources_safe, residual, income_note) and the payday plan split, live or previewable |
| `get_recurring_payments` | the same cashflow-cache patterns (`recurring_spend`) behind `GET /cashflow`'s upcoming bills, cadence labelled from the detector's own weekly/fortnightly/monthly day-count bands | per-series name, cadence, typical amount, next expected date, billing account/bank, kind, pending/edited/days-past-due state |
| `get_account_activity(account_id_or_name?, days?=30)` | server-side aggregation over the same 5-collection union `search_transactions` reads, home-currency filtered, spend-vs-movement split via `app.services.categories.is_non_spend` | money in/out (spend vs movement), net, top 5 transactions, current balance, per account or every account; a NAME matching more than one account returns `{ambiguous: true, matches: [...]}` (never guesses, audit fix 2026-08-27), an `id` from `get_accounts` always resolves precisely |
| `get_mirror` | `app.services.behaviour.compute_portrait` (`GET /mirror`'s engine) plus `app.services.checkpoints.list_active` (`GET /checkpoints`'s engine); merges the user's persisted keep/change choice onto a fresh in-memory compute without writing back | traits (title, narrative, evidence, kind, choice), computed_at, window_days, active aims (category, aim_amount, spent_so_far, days_left, on_track) |
| `calculate(expression?, inputs?, unit?, project_from?, period?, growth?)` | `app.services.safe_calc.evaluate`, owner-approved 2026-08-30 — generic arithmetic via Python `ast` parsing against a strict whitelist (numeric literals, `+ - * / // % **`, unary minus, parentheses, and calls to exactly `round`/`abs`/`min`/`max`/`series_sum(first, step, count)`/`days_between("YYYY-MM-DD","YYYY-MM-DD")`/`pct(x, p)`, plus from G241 `sum`/`avg`/`shortfall(target, current)`/`periods_to_reach(target, current, rate)`/`per_week(total, days)`/`pct_change(old, new)`/`share(part, whole)`, and names that resolve ONLY from the caller's `inputs`), never `eval`/`exec`. Names, attribute access, subscripts, strings outside `days_between`, comprehensions, lambdas and any other call are all rejected by construction. Bounds: expression ≤ 400 chars, ≤ 150 AST nodes, `**` exponent \|e\| ≤ 12, `series_sum` count ≤ 5000, \|result\| < 1e12, division by zero and every other rejection return a clean `{"ok": false, "error": "..."}` rather than raising. `series_sum` is the owner's own envelope case: a daily savings-challenge payment rising a fixed step each day, e.g. `series_sum(8.96, 0.04, 27)` for a first payment of £8.96 rising 4p a day for 27 days. `days_between` is inclusive of the first date, exclusive of the second. | `{ok, result, error}` plus the echoed `expression`, so a reply or a proposal's consequence line can show its working. **G241 (2026-10-08) extended it** (see "G241" below): optional `inputs` (named figures, `£` strings and `{raw}` money values accepted), `unit` -> `result_formatted`, `inputs_used`, and an optional hedged date projection (`project_from` + `period` -> `projected_date`, `projected_text`). **G245 (2026-10-09)** added `growth` {monthly_contribution, annual_rate_pct, months, starting_balance?} (instead of `expression`) -> `future_value`, `total_contributed`, `growth`, a per-year table, a fixed `hedge` and the stated assumptions; also whitelisted in expressions as `future_value(monthly, rate_pct, months[, starting])` |
| `preview_trend_intent(category, answer)` | `app.services.spend_impact.compute_intent_preview` (`POST /spend/intent-preview`'s own engine), added B17, 2026-09-08 (B12 stage 5) | for `answer='new_normal'`: `{title, lines}` pricing what filing the category's current overspend as the new normal actually changes (usual figure, payday move, horizon), requires the category to be currently notable (a tool error otherwise, same as the route); for `answer='one_off'`: a static note that nothing recalculates, no engine call, no notability required (one-off has nothing to preview, the real UI never shows a preview for that choice either) |
| `plan_consolidation(target_account_id_or_name, amount?, include_savings?, exclude_account_ids_or_names?)` | `build_today_payload`'s `account_eligibility` (the SAME per-account figures Home's Spend from card reads, after bills and plans, capped at the pooled Left to spend), planned by the pure `penny_consolidation.plan_consolidation_legs` (G334) | a server-built, quote-verbatim `summary` sentence, `legs` (source account, amount, keeps), `total` (never above Left to spend), `pool`, `requested`, `shortfall`, `skipped` with reason codes (`nothing_spare`, `set_aside_pot`, `savings`, `credit_card`, `excluded`, `excluded_by_user`, `no_data`). The user's exclusions are skipped as "left out as you asked"; a term matching no account comes back in `unmatched_exclusions` and the summary says "I could not match {term} to one of your accounts."; `left_to_spend_unchanged: true` and the summary ends "Moving money between your own accounts does not change your left to spend." G336 reply guards (`penny_reply_guards`): a reply carrying any £ figure the tool did not return is replaced by the summary, and a sentence claiming a move changes left to spend is replaced by the unchanged sentence. Set-aside pots never move, savings only when asked, holder-named accounts read "Your HSBC account". The app never moves money: a recommendation sentence only, plus a `_move_plan` card block (private key, validated by `penny_move_plan`, drawn under the reply with the Home move-route diagram, no button). Exposed over MCP as `accounts:read` (the card block is stripped) |
| `get_set_asides` | `app.routers.allocations.list_allocations` (the same route Upcoming reads) plus `get_accounts` for the fill account name, in `penny_set_asides.py` (B59) | the current pay period's set-asides: id, name, `target` (this period), `usual_per_period`, `filled`, `remaining`, `fill_account`, `status` (active, paused, completed, starts later), `repeats`, `period` label and `how_to_edit` ("Ask me to change it, or open Upcoming in the app."). Records an allocation focus on the conversation so "that pot" resolves later. Changes go through `propose_update_allocation` and `propose_delete_allocation`. Exposed over MCP as `plans:read` |
| `get_payday_plan` | the `get_today_brief` computation (`compute_today_items`, live item else the preview, never persisted) in `penny_payday_plan.py` (B60) | the payday plan the next salary is expected to follow: `total`, `salary` (stays), `dests` (bills, typical spend, move, `reasons`: the goals and set-asides whose money leaves from that account, and `salary.keeps`: goal and set-aside money the plan keeps in the salary account; `buffer` is still in the payload but is no longer spelled out in the card), `over_salary` (set only when the suggested moves add up to more than the pay) and `left_out` (moves left out this month, with kind), `next_pay`, `payday_split` (what leaves each account on payday), `payday_split_risk`, `estimated` and a server-built hedged `summary`. Account names follow the G337 label (a holder-named account is never named). A recommendation with no lifecycle (G172). Exposed over MCP as `accounts:read` |
| `get_pay_split(reference?)` | `get_money_shape_cached` (the engine behind `GET /money-shape`) plus the `pay_split_reference` preference, in `penny_pay_split.py` (B60); `GUIDES` and `compare_shape` port `frontend/lib/paySplitReference.ts` and `check:b60-pay-split-parity` fails if the numbers drift | the latest period's take-home, the four jobs (amount, share), the selected reference (50/30/20, Conscious Spending Plan 60/20/20 example, or Pay yourself first with no percentages), per-job `comparison` rows (`actual_pct`, `guide_pct`, `delta_pct`), 3, 6 and 12 month average shares, the what-works line and a server-built `summary`. Facts about one reference, never a target. Exposed over MCP as `insights:read` |
| `what_if_payday(date)` | the window inputs, pooled walk and per-account walk rerun with a hypothetical pay date, in `penny_what_if_payday.py` (G520); read-only, nothing stored | the hypothetical date (ISO, weekday, days away), expected payments before and on or after it, which switch side against the current payday, the lowest expected balance and any short account beside the current prediction, the expected pay figure and a hedged `summary`. Only a date after today within the current or next pay period. Penny only, not exposed over MCP |
| `what_if_pay_amount(amount? \| change?)` | the same window inputs, pooled walk and per-account walk with a different pay amount on the expected payday, in `penny_what_if_scenarios.py` (G526); read-only, nothing stored | the hypothetical and current pay, lowest expected balance before payday (unchanged, the pay lands on payday), balance expected just after payday and the next period's lowest point, before and after, any short account, bills due on payday, hedged `summary`. Penny only, not exposed over MCP |
| `what_if_bill_change(bill, new_date?, new_amount?, occurrence_date?)` | same engine, one occurrence of an expected bill moved and/or re-priced (G526); read-only | the bill before and after, whether it crosses payday, lowest expected balance, payday and next-period figures, short accounts, each beside the current prediction, hedged `summary`. Only a date within the current or next pay period. Penny only, not exposed over MCP |
| `what_if_instalments(dates, total? \| amount_each?, label?, account?)` | same engine, a purchase split into 2 to 12 instalments on given dates (G526); read-only | each instalment (amount, side of payday), any not covered because they fall after the next period, the same before/after figures and short accounts, hedged `summary`; no fees or interest assumed. Penny only, not exposed over MCP |
| (decline) combined life scenarios | none | Penny can combine at most one of the what-ifs above at a time and does not model life events (a move, a partner's pay, childcare); it says so rather than approximating. The life simulator stays removed (G246) |
| `preview_goal_schedule(description?, ...)` | the schedule engine `app.services.goal_schedule`, via `penny_goal_schedule.py` (G351), plus the source account suggestion | a goal contribution schedule that is not equal amounts (a challenge rising by a step each day, fixed amounts, a percentage of pay): `parsed` fields or `needs`, the total, this pay period's amount, the next three periods, the end date and a `summary` sentence to quote verbatim. A small deterministic parser reads the user's words; the model does no arithmetic. Every date carries its real weekday, `today` and `current_period` are in every result, and `ask_date` (ISO, today, tomorrow or a weekday word) returns `on_date` with the weekday, day number and amount for that day (G355). The server keeps the goal draft between turns on the stored chat turn (an omitted argument stays as agreed, a passed one changes only that field); `existing_match` names a same-name set-aside or goal that could be converted instead of duplicated. A day number the user gives ("day 287/365", "until day 365") is counted as days of the challenge, never as the day of the year (G356): `needs` may hold `day_number` with the question in `needs_questions`. A source the user named that resolved to one account carries `confirmed: true` and is not asked about again. Read only, creates nothing. |

| `get_spend_by_weekday(months?)` | `spend_verdict._load_period_txns` and `spending.classify_flow` (the Spend page's own definition: income, own-account moves and Not counted categories out, refunds netted), in `penny_app_reads.py` (G528) | per weekday Monday to Sunday: `spent`, `payments_count`, `days_in_period`, `average_per_day`; the period `total`, `highest_by_total`, `highest_by_average` and a labelled `period` (this pay period, or a rolling `months` window). The weekday totals add up to `total` (tested against `bucket_transactions`). Aggregates only, no rows. Penny only, NOT exposed over MCP (the connector's data scope stays as submitted to Finexer, F48) |
| `get_transfer_review` | the stored Review transfers state (`analytics.get_review_state`, the source behind `/transactions/miscategorised` and the pair suggestions), in `penny_app_reads.py` (G528) | `waiting_count` (the sheet's own count), possible same-transfer pairs, recurring own-transfers filed in a spending category with the guardrail's evidence turned into a `reason`, payments reviewed separately, each capped at 10, and `where` (Spend banner or the Review transfers chip). It is not the whole transfer feed. Acts on nothing: confirming or dismissing is on the sheet. NOT exposed over MCP: items are bank rows (merchant, description, date, amount) and the connector returns no transaction rows |
| `get_grow_ladder` | `GET /grow`'s `ladder` and `period_gate` (`routers.grow.grow_view`), in `penny_app_reads.py` (G528) | per rung `key`, `title`, `state` (done, active or locked) and the server's `detail`, the `active_rung`, `period_gate` (`short`, `to_cover`, `period_end`). Options text is not returned. Savings held never make a rung done. Penny only, NOT exposed over MCP (F48 scope) |
| `get_receipts(shop?, item?, date_from?, date_to?, limit?)` | `shopping_baskets` (what the Receipts screen scans and lists; user scoped), in `penny_app_reads.py` (G528) | newest first, at most 20: shop, date and weekday, total, item count and the stored item lines (name, qty, line price, category, at most 40 per receipt). Receipts are scanned from a photo and not linked to transactions, so the result says a transaction amount is never a receipt line. NOT exposed over MCP: item names are untrusted text from a photo and the connector returns no purchase-level detail |

G528 also adds the `security_and_data` explain topic: every sentence is quoted verbatim from `PRIVACY.md` or `SECURITY.md`, listed with its section in `penny_app_reads.SECURITY_DATA_SOURCES`, and a test fails if a sentence is not in those files. It makes no promise of its own.

All of the above are read-only (and `calculate` still has no side effect).

## Write tools (propose-only)

Status: **Owner-approved, 2026-08-30 — Penny Agent Mode v1.** Supersedes the
"No write tools" line below (kept as history, not deleted, per this doc's own
style): Penny may now PROPOSE eight app actions (six at v1 launch, plus
`propose_recategorise_transaction` added the same day — see the "Doctrine
amendment" note below the table — and `propose_set_card_apr`, added later
the same day as "Doctrine amendment #2"), gated behind a one-time consent
moment. She still never executes anything herself.

Architecture, settled by an owner-reviewed study plus four owner decisions:
(1) confirm-as-is cards, no inline edits inside the proposal itself; (2) a
ONE-TIME consent moment before Penny may propose ANY action at all
(`penny_agent_consent` on preferences, granted via `POST
/penny/agent-consent`, checked by `app.services.penny_agent` before it even
offers a write-tool schema to the model); (3) an executed proposal's real
artefact carries `created_via: "penny"` (allocations/planned/commitments
docs, exposed on their own GET payloads); (4) a single 15-minute proposal
TTL (`penny_proposals_col`, Mongo TTL index on `expires_at`).

A170 (2026-10-20): proposal execution now has two durable ordering points.
An atomic proposal claim reserves the action against duplicate confirms and
Cancel. A conditional write on the user's preferences document then orders
authorisation against revocation's consent clear and monotonic generation
increment. If revocation wins, no executor is called. If authorisation wins,
the reserved action may finish after revocation returns and is not reported
as cancelled. Proposal creation stamps that generation, so delayed inserts
missed by cancellation cannot revive after a later consent grant. Legacy
proposals/preferences use generation zero; grant never resets the counter.
Revocation cancels only unclaimed proposals from earlier generations, so an
old cleanup cannot cancel a newly granted generation's proposals.

Completed executions replay their stored result. An in-flight or uncertain
attempt returns 409 on subsequent confirmation, with no automatic takeover,
lease expiry or retry. Executors can partially write before an HTTP error,
process cancellation or failed result save, so retaining the claim prevents
duplicate dispatch; it does not guarantee that every claimed action completes.
The existing 15-minute proposal TTL and account-erasure retention still apply.
No bank payments or money movement are added by this change.

Follow-up, same day: the original contract only shipped the grant side, with
no way for a Settings toggle to turn Penny's write access back off. Added:
`DELETE /penny/agent-consent` clears `penny_agent_consent` back to falsy,
idempotently. It takes effect in two places — `app.services.penny_agent`
reads the field live on every call (no caching), so the very next question
excludes the propose-tool schemas exactly as a never-consented user's would;
and `POST /penny/proposals/{id}/execute` re-checks consent AT EXECUTE TIME
too, not only at proposal-creation time, so a proposal built while consented
but still sitting unactioned inside its 15-minute window cannot be executed
after revocation fires (rejects 403 with a human-readable `detail`, distinct
from the 410s used for expired/cancelled). An already-executed proposal's
idempotent replay is unaffected by revocation — replaying history is never
itself a new write.

CORE PRINCIPLE: **Penny proposes, never executes.** Every write tool below
builds a validated PROPOSAL row (`{proposal_id, kind, summary, consequence,
params}`) and never mutates real data itself. A separate pair of endpoints —
`POST /penny/proposals/{id}/execute` and `.../cancel`, both in
`app.routers.can_i`, neither ever touched by the LLM — is the ONLY code path
that turns a proposal into a real write, and it does that by replaying the
proposal's own stored `params` through the SAME router-level function the
app's own confirm sheet already calls for that action (re-validating
ownership/conflicts live, exactly like a normal user request). Execute is
idempotent (a second call replays the stored `result`, never double-creates)
and logs one audit line (`penny_proposal_audit uid=... proposal_id=...
kind=... executed_at=... source=penny`) to `journalctl -u wealth-api`.

| Tool | Defers to (router function) | Risk tier |
| --- | --- | --- |
| `propose_mirror_choice(trait_id, choice)` | `app.routers.behaviour.set_mirror_choice` | Low — records a keep/change choice on a trait, nothing financial moves |
| `propose_dismiss_recurring(key)` | `app.routers.analytics.dismiss_recurring` | Low — stops a series being predicted, reversible via restore |
| `propose_restore_recurring(key)` | `app.routers.analytics.restore_recurring` | Low — undoes a dismiss |
| `propose_add_planned(name, amount, date, account_id?)` | `app.routers.planned.create_planned_expense` | Medium — adds a one-off future payment to the projection, reduces shown left to spend |
| `propose_create_allocation(name, amount_per_period, fill_account_id, match_type, match_value, recurrence, effective_from?)` | `app.routers.allocations.create_allocation` | Medium — reserves a per-period amount from left to spend going forward |
| `propose_create_commitment(name, amount, target_date, funding_pots?)` | `app.routers.commitments.create_commitment` | Medium — reserves a recurring per-period slice from left to spend until the target date |
| `propose_create_scheduled_goal(name, description?, ...)` | `app.routers.commitments.create_commitment` with a `schedule` and `source_account_id` (G351) | Medium: reserves each pay period's scheduled amount from left to spend. Needs a name and a resolved source account (stated, stored or a detected one the user agreed to); without them it returns `needs` and creates nothing. `convert_from_set_aside` pauses that set-aside only on the same confirmation, and its past fills are not carried over. G355: a same-name set-aside or goal returns `needs` `convert_decision` until the model passes `convert_from_set_aside` or `create_alongside`; the account is `stated` only when the user's own words name its bank or a distinctive word of its name, otherwise it is the model's pick and needs `use_detected_source`; the draft (`_draft`, injected by the loop, never model-supplied) fills any argument the model leaves out. Accounts resolve by bank, product word, nickname and kind ("my Monzo current account"), and lists use the G337 label with the kind, never a raw name. Nothing moves until the user moves it. |
| `propose_recategorise_transaction(transaction_ref, new_category, scope)` | `app.routers.transactions.update_transaction` (`scope="just_once"`), or that same function followed by `app.routers.categories.add_rule` (`scope="always"` — PATCH-then-rule, the same two-step order `TeachingSheet.tsx`'s own `commitSpend`-then-`handleAlways` already follows) | Medium — refiles one transaction, or one transaction plus every matching past one under a new rule; never touches the miscategorised-guardrail queue |
| `propose_set_card_apr(card_ref, apr_pct)` | `app.routers.card_terms.save_card_terms` (read-modify-write: the existing terms doc is read first via that router's own `_serialize_terms`, every field but `apr_pct` carried forward unchanged) | Medium — sets one credit card's standard APR, feeds the card plan and interest projections; VERBATIM-PROVENANCE gated, see "Doctrine amendment #2" below |
| `propose_update_planned(planned_ref, name?, amount?, date?)` | `app.routers.planned.update_planned_expense` | Medium — changes a one-off's name/amount/date, not `account_id` (stays UI-only this stage) |
| `propose_delete_planned(planned_ref)` | `app.routers.planned.delete_planned_expense` | Medium — removes a one-off from the projection entirely |
| `propose_update_allocation(allocation_ref, name?, amount_per_period?, recurrence?, paused?)` | `app.routers.allocations.update_allocation` | Medium — changes an envelope's label/amount/recurrence or pauses/resumes it, not the fill account or match rule (stays UI-only this stage) |
| `propose_delete_allocation(allocation_ref)` | `app.routers.allocations.delete_allocation` | Medium — deletes an envelope, its unfilled remainder stops being reserved |
| `propose_update_commitment(commitment_ref, name?, amount?, target_date?, schedule fields?)` | `app.routers.commitments.update_commitment` | Medium — changes a goal's name/amount/target date, not `funding_pots`/`contribute_delta`/`status` (stay UI-only this stage) |
| `propose_delete_commitment(commitment_ref)` | `app.routers.commitments.delete_commitment` | Medium — cancels a goal (soft cancel, `status: "cancelled"`, never erased) |
| `propose_delete_checkpoint(checkpoint_ref)` | `app.routers.checkpoints.delete_checkpoint` | Low — cancels an active spend aim. G242 added `PATCH /checkpoints/{id}` (edit the amount) for the app's own aim editor; it has no Penny twin yet (cancel and set a new one is the Penny route), and Penny cannot read pace figures through a tool either (`get_mirror` returns each aim's `on_track` only). Follow-up: a `get_aims` read tool returning `pace` |
| `propose_skip_occurrence(key_or_name, date)` | `app.routers.analytics.skip_occurrence` | Medium — skips one occurrence of a recurring bill/income, reversible via `propose_clear_override` |
| `propose_edit_occurrence(key_or_name, date, new_date?, new_amount?, scope)` | `app.routers.analytics.edit_upcoming` | Medium — overrides one occurrence's date/amount (`scope` "one" or "future"), reversible via `propose_clear_override` |
| `propose_clear_override(key_or_name, date)` | `app.routers.analytics.clear_override` | Low — reverts a prior skip/edit override on one occurrence |
| `propose_set_pay_period(config)` | `app.routers.preferences.update_preferences` (`pay_period_config`) | Medium — resets the current pay period window, Left to spend recalculates against it; scoped to the types Settings' own Pay Period picker offers (G527 added `four_weekly`: every 28 days, 13 paydays a year, same `weekday` + `referenceDate` fields as `biweekly`) |
| `propose_set_income(amount_annual?, bracket?)` | `app.routers.preferences.update_preferences` (`income_value`, `income_bracket` auto-derived) | Low — feeds the tax position (personal allowance, Child Benefit charge check); `bracket` alone never invents a figure, asks for a number instead |
| `propose_set_pension_contributions(amount_annual)` | `app.routers.preferences.update_preferences` (`pension_annual`) | Low — feeds adjusted net income and the personal allowance taper |
| `propose_set_child_benefit(receiving)` | `app.routers.preferences.update_preferences` (`has_child_benefit`) | Low — feeds the High Income Child Benefit Charge check |
| `propose_set_debt_target(months)` | `app.routers.preferences.update_preferences` (`debt_target_months`) | Low — feeds the repayment timelines shown on Cards and Planning |
| `propose_set_debt_tracking_start(date)` | `app.routers.preferences.update_preferences` (`debt_tracking_start`) | Low — feeds the reference point debt movement is measured from on Cards and Planning |
| `propose_set_cover_plan_exclusions(account_refs)` | `app.routers.preferences.update_preferences` (`cover_plan_excluded_accounts`) | Medium — changes which of the user's own accounts count towards covering a bill shortfall |
| `propose_set_hide_balances(hidden)` | `app.routers.preferences.update_preferences` (`hide_net_worth`) | Low — display only, never touches a calculation |
| `propose_create_offline_account(name, account_type, balance)` | `app.routers.manual_accounts.create_manual_account` | Low — adds a new hand-tracked account, reversible by deleting it |
| `propose_update_offline_account(account_ref, name?, account_type?, balance?)` | `app.routers.manual_accounts.update_manual_account` | Medium — changes a hand-tracked account's own record (name/type/balance) |
| `propose_delete_offline_account(account_ref)` | `app.routers.manual_accounts.delete_manual_account` | Medium — deletes an offline account, its whole ledger, and any mirror rule targeting it; irreversible from Penny |
| `propose_add_ledger_entry(account_ref, amount, description, date, direction)` | `app.routers.manual_accounts.add_manual_transaction` | Low — one hand-entered transaction on an offline account, easy to delete again |
| `propose_update_ledger_entry(account_ref, entry_ref, amount?, description?, date?, direction?)` | `app.routers.manual_accounts.update_manual_transaction` | Medium — changes one hand-entered entry and the account balance it feeds |
| `propose_delete_ledger_entry(account_ref, entry_ref)` | `app.routers.manual_accounts.delete_manual_transaction` | Medium — deletes one hand-entered entry, reverses its balance effect |
| `propose_create_account_rule(name, target_account_ref, match_type, match_value, sign, match_field?, source_account_ref?, backfill)` | `app.routers.manual_accounts.create_rule` | Medium — starts auto-posting matching transactions onto an offline account |
| `propose_update_account_rule(rule_ref, name?, match_type?, match_value?, sign?, match_field?, source_account_ref?, active?, backfill?)` | `app.routers.manual_accounts.update_rule` | Medium — changes a mirror rule's match condition, scope, or active state |
| `propose_delete_account_rule(rule_ref)` | `app.routers.manual_accounts.delete_rule` | Medium — deletes a mirror rule and reverses its past postings |
| `propose_disconnect_bank(connection_or_account_ref)` | `app.services.retention.disconnect_connection` (the same function `DELETE /connections/{id}` defers to) | High — removes every account and transaction a whole bank connection brought in, in one call; the biggest single blast radius of any propose tool in this table (every prior tool touches one record, this touches a connection's entire account/transaction history at once), irreversible from Penny (the user must reconnect the bank to get it back) |
| `propose_sync_now()` | `app.routers.accounts.sync_all` | Low — a refresh, changes nothing about what's stored, only how current it is |
| `propose_set_card_terms(card_ref, status?, apr_pct?, promos?, bt_offers?, min_payment_note?, product_key?, usage?)` | `app.routers.card_terms.save_card_terms` (read-modify-write, generalising `propose_set_card_apr`'s own doctrine to every field the router accepts — see "B17" below) | Medium — sets one credit card's status/APR/promos/BT offers/minimum-payment note/product key/usage, feeds the card plan, repayment projection and interest calculations |
| `propose_set_card_rates(card_ref, purchase_apr_pct?, cash_apr_pct?)` | `app.routers.card_terms.save_card_rates` (the scoped rates update, see "G472" below) | Medium — sets one card's purchase and/or cash rate and nothing else |
| `propose_add_card_offer(card_ref, offer_type, apr_pct, until, balance?, revert_apr_pct?)` | `_update_scoped_terms` (the scoped update under `save_card_rates`), stored offers re-read at confirm time plus one offer | Medium — adds one rate offer to a card; the card's other offers are untouched |
| `propose_update_card_offer(card_ref, offer_id, offer_type?, apr_pct?, until?, balance?, revert_apr_pct?)` | `_update_scoped_terms`, one offer changed by id | Medium — changes only the supplied fields of that offer; id kept, null clears balance or revert rate |
| `propose_remove_card_offer(card_ref, offer_id)` | `_update_scoped_terms`, one offer dropped by id | Medium — removes one offer; the others are untouched |
| `propose_record_trend_intent(category, answer)` | `app.routers.checkpoints.post_intent` (`app.services.checkpoints.record_intent`) | Low — files a category's current overspend as one-off or the user's new normal; `new_normal` changes the usual figure future spend checks compare against |
| `propose_undo_trend_intent(category)` | `app.routers.spend_verdict.delete_intent_answer` (`app.services.checkpoints.delete_intent`) | Low — undoes a just-recorded trend answer for this period; idempotent, a no-op if nothing was recorded |
| `propose_mark_insight_opened(insight_ref)` | `app.routers.savings_insights.mark_insight_opened` | Low — an engagement signal only, no figures change |
| `propose_save_insight_context(insight_ref, answers)` | `app.routers.savings_insights.save_insight_context` | Medium — saves the user's answers to an insight's own context workflow and regenerates its advice |
| `propose_dismiss_insight(insight_ref)` | `app.routers.savings_insights.dismiss_spotlight_insight` | Low — dismisses an insight from the Home spotlight for 30 days, still visible on the Insights list |
| `propose_pin_insight(insight_ref, pinned)` | `app.routers.savings_insights.toggle_pin_insight` (a TOGGLE — the executor reads current state first and only calls it when state actually needs to change) | Low — pins/unpins an insight, changing its expiry and list position only |
| `propose_label_merchant(merchant, label)` | `app.routers.savings_insights.label_bill` | Medium — labels a merchant as a bill type (or 'skip'), changes unknown-bill detection for it going forward |
| `propose_set_savings_goal(target_type, target_months?, target_amount?, account_names?)` | `app.routers.savings.save_savings_goal` (PUT /savings/goal), validated by the shared `build_savings_goal_doc` (B60) | Low — changes the safety buffer target only, setting it again is the undo. Card carries before and after ("Not set" when none). The `payday_buffer` preference is a separate thing and is not writable |
| `propose_clear_savings_goal()` | `app.routers.savings.delete_savings_goal` (DELETE /savings/goal) (B60) | Low — removes the target only, accounts and balances untouched |
| `propose_connect_bank(bank?)` | none: record-only executor `can_i._execute_connect_bank` returns `{recorded, open: "bank_picker", bank}` and writes nothing (B60) | Low — Penny never connects a bank. The card shows the Finexer and agency disclosure (`app/content/regulatory.py`, pinned to `frontend/lib/regulatoryCopy.ts` by `check:b60-regulatory-parity`) and a Continue to Finexer button; only that tap opens the bank picker and the normal consent flow. Nothing is connected until the user finishes with Finexer |
| `propose_remove_merchant_label(merchant_key)` | `app.routers.savings_insights.delete_bill_label` | Low — removes a merchant's label, it may resurface as an unknown bill again |

**B17, 2026-09-08 (B12 stages 4-5).** Nine further propose tools plus one
new read tool, shipped in one item, stages 4 and 5 of the same B12 plan
B14-B16 built out. Stage 4: `propose_set_card_terms` generalises
`propose_set_card_apr`'s own read-modify-write doctrine (see "Doctrine
amendment #2" above) to EVERY field `app.routers.card_terms.save_card_terms`
accepts, not just standard APR — status, promo rate windows, balance-
transfer offers, the minimum-payment note, product key, and usage. Every
validator (`CardPromo`/`BtOffer`/`_normalise_promos`/`_normalise_bt_offers`/
`_clip_note`) is that router's own module-level function, imported and
called directly rather than reimplemented, so the two can never drift. Only
the fields the model actually supplies are stored in the proposal's
`params` (never a full replace of the whole document), and the executor
(`app.routers.can_i._execute_set_card_terms`) reads the freshest existing
doc again AT EXECUTE TIME (never a stale propose-time snapshot) and merges
before calling `save_card_terms`, which replaces the whole document on every
call — exactly the same "carry every other field forward unchanged" shape
the APR tool already established, generalised rather than duplicated.
`status='skipped'` ("ask me later") is a genuinely different shape in
`save_card_terms` itself (it wipes apr_pct/promos/min_payment_note/
bt_offers and reads only its OWN copy of `usage` from the existing doc), so
the propose-side refuses that status alongside any other field, and the
executor replays it directly with no merge of its own — mirroring the
router's real branch rather than inventing a second implementation of it. A
single promo paired with `apr_pct` composes into one flowing summary
sentence ("Set the Amex Gold card to 0% until 14 Mar 2027, then 24.9%.")
rather than two disjoint clauses, for the common real case of a promo
window that reverts to a standard rate. `lookup_card_terms`
(`POST /card-terms/{account_id}/lookup`, the representative-rate prefill)
was considered and deliberately NOT added as a read tool: it is not
side-effect-free (a stale-cache miss triggers a real Tavily call AND writes
the shared `card_product_rates_col` product cache), the same cost-control
reasoning the owner already gave for retiring the old per-insight "research
this now" pull (2026-09-01, see `_refresh_savings_insights_for_user`'s own
doctrine comment below) — Penny being able to trigger it on any card
mention could multiply Tavily calls the same way that retired endpoint
would have.

Stage 5: eight further tools. `propose_record_trend_intent`/
`propose_undo_trend_intent` replay `app.routers.checkpoints.post_intent`/
`app.routers.spend_verdict.delete_intent_answer` (`POST /trends/intent`/
`DELETE /spend/intent/{category}`, the Spend page's one-off/new-normal
prompt and its 5-second undo). The new read tool, `preview_trend_intent
(category, answer)`, mirrors `POST /spend/intent-preview`
(`app.services.spend_impact.compute_intent_preview`, `IntentConsentSheet`'s
own pricing call) — that route only ever prices filing as the new normal
(its title is always "File {category} as your new normal?"), so
`answer='one_off'` short-circuits to a static note without touching the
engine at all, rather than forcing a notability check the real UI never
performs for that choice. The four insight actions
(`propose_mark_insight_opened`/`propose_save_insight_context`/
`propose_dismiss_insight`/`propose_pin_insight`) share one new resolver,
`_resolve_insight_for_propose`: `insight_ref` resolves by `insight_id`
first, then a case-insensitive match against the insight's own `title`,
scoped to non-retired docs (`retired_at` unset) — the SAME universe
`GET /savings-insights` itself lists. `propose_save_insight_context`
validates `answers`' keys against that insight's OWN category's
`CATEGORY_WORKFLOWS` field ids (imported from `savings_insights.py`, never
reimplemented), rejecting an unknown field id rather than storing it.
`propose_pin_insight` is the one tool in this stage whose real router
function (`toggle_pin_insight`) is a TOGGLE, not a set — the executor reads
current `pinned` state first and only calls the toggle when it actually
needs to change, never reimplementing the write itself. `propose_label_
merchant`/`propose_remove_merchant_label` replay `app.routers.
savings_insights.label_bill`/`delete_bill_label`; a NEW resolver,
`_resolve_merchant_key_for_propose`, matches `merchant` against the SAME two
sources a real "unknown bill" prompt draws from — `GET /savings-insights/
unknown-bills`'s own live candidates and the user's already-labelled
merchants (`savings_labels_col`, so re-labelling an existing entry also
resolves) — never a raw string the model invented, per this module's
anti-injection doctrine, even though `label_bill` itself has no existence
check on `merchant_key` at all. Two executors this stage
(`_execute_save_insight_context`, `_execute_label_merchant`) call a router
function that takes a `BackgroundTasks` the real ASGI cycle would normally
run after the response — both instantiate one directly and `await bg()`
immediately after dispatch, so the insight's advice genuinely regenerates,
not just a silently-dropped queued task. Full inventory update in
`docs/penny/action-inventory.md`.

**B16, 2026-09-08 (B12 stage 3).** Eleven propose tools for accounts, the
ledger, mirror rules, and connections: offline (manually-tracked) account
create/update/delete, ledger-entry add/update/delete on an offline account,
transaction-mirror rule create/update/delete, disconnecting a whole bank
connection (TrueLayer or Finexer), and syncing all connected accounts now.
Every validator mirrors `app.routers.manual_accounts`' own inline checks
line-for-line (that router, like `planned.py`/`checkpoints.py` before it,
has no extracted `_validate_*` functions to import — see each
`_exec_propose_*` builder's own "Mirrors ..." comment in
`app.services.penny_tools` for which router lines it mirrors).
`_resolve_offline_account_for_propose` is a NEW resolver, deliberately not
a reuse of `_resolve_account_for_propose` (that one's `get_accounts` list
mixes in connected accounts too — the wrong universe for a tool whose
target must always be an offline one, exactly as `manual_accounts.py`'s
own endpoints enforce). `_resolve_source_account_for_propose` is the
mirror-image resolver for a rule's optional source scope, filtered to
connected accounts only, then handed to `app.routers.manual_accounts.
_resolve_source_scope` itself for the canonical stored-id form and 404
behaviour, reused rather than reimplemented.
`_resolve_ledger_entry_for_propose` resolves a hand-added entry by id or by
description-plus-date (an ISO date embedded in the caller's own reference
text narrows an otherwise-ambiguous shared description), reading through
`app.routers.manual_accounts.list_manual_transactions` so a rule-posted
"mirror" entry (its `id` prefixed `mirror:`) is structurally excluded, the
same protection that router's own PATCH/DELETE endpoints already have (no
endpoint accepts a `mirror:` id).
`_resolve_bank_connection_for_propose` deliberately does NOT reuse
`_resolve_account_for_propose` either: that resolver's account list mixes
in Yapily accounts whose own `connection_id` field is actually a Yapily
*consent* id, not a `connections_col`/`finexer_consents_col` row id —
resolving a bank name through it could silently produce a connection id
`disconnect_connection` can never find. The new resolver instead matches a
connection id directly against `connections_col`/`finexer_consents_col`,
or a bank name against `accounts_col`'s own `provider` field grouped by
`connection_id`, and never touches Yapily at all.
`propose_delete_offline_account` and `propose_disconnect_bank` are the
first two propose tools to carry a new `destructive: true` flag on their
stored and returned proposal (every other kind, past and present, defaults
to `false`) — `_create_proposal` (`app.services.penny_tools`) gained a
`destructive: bool = False` keyword for this. No frontend styling hook
consumes it yet: `PennyConversation.tsx`'s proposal card was checked
(2026-09-08) and has no `destructive`-keyed rendering today, so this is
carried on the data only, ready for a future visual treatment without a
second migration of every past proposal shape. Full inventory update in
`docs/penny/action-inventory.md`, including a correction to this item's own
predicted tool count: the propose-tool catalog grows by eleven here, not
nine — the "35 tools" figure in this item's own brief undercounted against
its own fully-specified build list of eleven tools; the catalog is 26 + 11
= 37 after this stage, and every count in `docs/penny/action-inventory.md`
below is reconciled against the real 37, not the brief's arithmetic.

**B15, 2026-09-08 (B12 stage 2).** Eight propose tools for the preferences
that change money maths: pay period, income, pension, Child Benefit, debt
target and tracking start, cover-plan exclusions, hide balances. Unlike
every propose tool above, `app.routers.preferences.update_preferences`
(`PATCH /preferences`'s own function) barely validates its own body — most
fields are `$set` straight from the client dict with no shape check at all
(only `income_value`/`pension_annual` are coerced to a number, only
`cover_plan_excluded_accounts` is de-duped). "Mirrors the router's
validation" here therefore means mirroring the UI's OWN rules instead
(Settings' "Financial profile" section, `PayPeriodSettingsSheet.tsx`), each
validator in `app.services.penny_tools` commented with the control it
mirrors — `propose_set_pay_period` in particular only accepts the four
`config.type` values the pay period picker's own `MODES` array offers
(`calendar_month`, `monthly_pay_date`, `biweekly`, `four_weekly`,
`last_weekday_of_month`), not the two more the type union and the pay-period
engine also understand (`last_friday`, a legacy default no live control
sets any more; `weekly`, only ever produced by income-schedule
auto-detection) — never inventing a reachable-only-by-Penny state. All
eight share ONE execute-side function, `app.routers.can_i.
_execute_update_preferences`: every proposal's stored `params` is already
exactly the `{key: value}` PATCH body `update_preferences` expects, so
replaying it through that SAME router function (never a second write path)
picks up its response-cache wipe and, for pay period, its best-effort
cashflow recompute, for free — identical side effects to a Settings edit.
`propose_set_income`'s `bracket` argument exists only to recognise the user
naming an income band in conversation; since `income_bracket` is DERIVED
from `income_value` everywhere it's read (`build_tax_fact_pack`), a bracket
alone can never itself change the tax position, so passing one without
`amount_annual` returns `needs_input` asking for an approximate figure
rather than inventing one, the same anti-fabrication instinct
`propose_set_card_apr`'s verbatim-provenance rule embodies for APR.
`propose_set_cover_plan_exclusions` reuses `_resolve_account_for_propose`
(the SAME resolver `propose_add_planned`'s `account_id` uses) once per
`account_refs` entry, REPLACING the whole exclusion list on every call (an
empty list clears it), an unknown or ambiguous name refuses the whole
proposal rather than silently dropping just that one account. Full
inventory update in `docs/penny/action-inventory.md`.

**B14, 2026-09-08 (B12 stage 1).** Ten edit/delete twins for the covered
creates above, still entirely propose-only through the same
`_create_proposal`/`penny_proposals_col` machinery and the same consent
gate — nothing about the CORE PRINCIPLE or the gate changed, these are
just more `kind`s in the same proposal-row shape. Every resolver (
`_resolve_planned_for_propose`/`_resolve_allocation_for_propose`/
`_resolve_commitment_for_propose`/`_resolve_checkpoint_for_propose`)
follows the SAME id-then-name, ambiguous-returns-matches pattern as every
resolver before it, reading the user's own list (GET /planned,
GET /allocations, GET /commitments, `checkpoints.list_active`)
rather than trusting a raw id the model supplies. `propose_skip_occurrence`
/`propose_edit_occurrence`/`propose_clear_override` reuse
`_resolve_recurring_key` (the same resolver `propose_dismiss_recurring`
already uses) for `key_or_name`, since a recurring-occurrence key and a
recurring-series key are the same value in this engine. Where a router
extracts its own `_validate_*` functions (allocations.py, commitments.py)
those are imported directly; where it validates inline (planned.py,
checkpoints.py, the cashflow-override endpoints in analytics.py) the
propose-side mirrors the same checks line-for-line, each call site noting
which router lines it mirrors. Full inventory update in
`docs/penny/action-inventory.md`.

**Doctrine amendment, 2026-08-30 (same day as the v1 launch above).** The
owner watched Penny answer "Can I change this category" with manual
instructions and said, verbatim: "this is another agent action that we need
to add." This consciously amends the retired "Penny never recategorises"
line further down this doc (see "Coverage checklist" below) for
**user-initiated recategorisation only**, via the same propose/confirm
pattern as every other write tool — `propose_recategorise_transaction`
resolves one transaction (by id from `search_transactions`/
`get_account_activity`, or a merchant+date+amount triple), validates
`new_category` against the same picker source the app's own recategorise
sheet uses (`GET /categories`, spend-kind only — never a movement/income
category, ENGINE.md's Destination Rule), and asks the user which `scope`
they want before proposing if the conversation hasn't already said, mirroring
the sheet's own "Just this once" vs "Always file X as Y?" choice.
`scope="always"` states a real blast-radius count in its consequence line
from `app.services.categorisation.count_rule_matches` — a read-only preview
sharing its matching definition with `apply_single_rule` (the function that
actually applies the rule), extracted the same day specifically so the two
can never disagree (ENGINE.md: rules are engine-proposed with blast radius
shown, never auto-applied).

The **miscategorised-guardrail queue stays explicitly EXCLUDED** from this
amendment — transfer-pair suggestions, dismiss-miscategorised, and
resolve-movement all still require the app's own evidence-side-by-side
review sheet, never Penny; no propose tool exists for that domain and none
is added here. `add_rule` (the `scope="always"` execute path) is Pro-gated
in the real app (`Depends(require_tier(Tier.PRO))`); since a direct
router-function call bypasses that FastAPI dependency silently, the tier
check is re-implemented explicitly at both propose time
(`app.services.penny_tools`) and execute time (`app.routers.can_i`).

**Doctrine amendment #2, 2026-08-30 (verbatim owner quote).** "we probably
want to add an agent skill to add Apr to credit cards too" — card terms
(`app.routers.card_terms`) were deliberately EXCLUDED from Penny Agent Mode
v1 at launch, on the grounds that an LLM mishearing or inventing a rate has
no independent check the way an account/series/trait resolution does (those
all resolve against something that already EXISTS; a rate is a number the
model could simply state confidently and wrongly). The owner overrode that
exclusion the same day, and the mitigation replacing the blanket ban is a
**VERBATIM-PROVENANCE RULE**: the numeric rate in any card-terms proposal
MUST appear literally as a number in the user's own latest message, or an
earlier user turn in the conversation history handed to the loop. If the
user has not typed the number, `propose_set_card_apr` returns a
needs-clarification result (`{"needs_input": true, "ask": "What APR is
<card>? Type the number and I'll set it."}`) instead of building a
proposal — no exceptions, and the number is checked for an EXACT match
(after stripping any `%`/`percent` suffix), so "roughly 25" only provenances
the literal value 25, never a more-precise decimal (24.9) the model might
otherwise infer from it. This keeps "the user's answer is the truth"
(`card_terms.py`'s own header doctrine) literally true even inside the
agent loop: Penny can transcribe a stated rate, never infer or paraphrase
one. Implemented server-side in `_provenance_apr_present`
(`app.services.penny_tools`) against `user_texts` that
`app.services.penny_agent`'s own dispatch loop computes from its `messages`
history (never from the model's tool-call JSON, so the model cannot spoof
it) — never left to the system prompt alone, per the amendment's own
requirement.

**Scope v1: standard APR only.** Promo/BT segments (0% purchases or balance
transfer windows, valid-until dates) stay sheet-only for now — the tool's
own description tells the model to route a promo-shaped request ("what about
my 0% period") to the card's own terms sheet in the app instead of mangling
it into an APR figure, so the model routes those requests honestly rather
than guessing at a shape this tool was never built to carry.
`propose_set_card_apr`'s resolver (`_resolve_credit_card_for_propose`)
scopes candidates to credit-card accounts only (the same "Credit" kind
`get_accounts` already reports), and every ambiguous match carries balance
and last-4-digits (`_card_candidate_summary`/`_last4`, the latter only ever
the trailing 4 characters of the stored `account_number` field, matching
`get_accounts`' own "never returns credentials, account numbers or sort
codes" doctrine) so a human can tell apart two identically-named cards —
the owner holds two accounts both literally named "MASTERCARD" at NatWest.
The execute side (`app.routers.can_i._execute_set_card_apr`) is a genuine
read-modify-write: `card_terms.py`'s own `save_card_terms` REPLACES the
whole terms document on every save (by design, so a legacy-shaped doc
migrates on next save), so the executor reads the existing doc first via
that router's own `_serialize_terms` and carries every field but `apr_pct`
forward unchanged, so a recorded 0% promo window or BT offer is never
clobbered by an APR-only proposal.

Plus one new READ tool, added alongside these because the envelope
conversation needs it to resolve "which payment fills it": `get_fill_candidates(account_id_or_name)`
wraps the existing `GET /allocations/fill-candidates` logic (the same picker
data `AllocationSheet` uses), id-or-name resolved the same way
`get_account_activity` resolves an account. 18 read tools total now (17 +
this one); catalog line above updated to match.

Plus one more READ tool, owner-approved 2026-08-30 for a generic maths
need (his own words: "we will need some sort of arithmetic tool in penny
... this needs to be a generic arithmetic tool, other people might have
different use cases"): `calculate(expression)`, see its table row above
for the whitelist and bounds. Doctrine change alongside it (system prompt,
`app/services/penny_agent.py`): Penny never computes multi-step
arithmetic herself, even once she already has every figure in hand from
other tools; she calls `calculate` and shows its working in her reply
rather than stating a total she derived silently. 19 read tools total now
(18 + this one); catalog line above updated to match.

**ANTI-INJECTION RULE**, followed by every builder above (see each
`_exec_propose_*` function's own doctrine comment in
`app/services/penny_tools.py`): every account/series/trait parameter the
model supplies must resolve to an entity that EXISTS and is OWNED by the
calling user, via the SAME lookups the read tools already use
(`get_accounts`'s account list, `get_recurring_payments`'s series,
`get_mirror`'s traits) — a builder never accepts a raw id the model
invented, only an id-or-name it resolves live. Ambiguity (a name matching
more than one candidate) always returns `{"ambiguous": True, "matches":
[...]}` instead of a proposal, the same shape `get_account_activity`
already uses, so the model asks a clarifying question rather than guessing.
This is entity-existence-and-ownership hardening only — **deeper injection
hardening (verifying a parameter traces back to something the user actually
said earlier in the conversation, not merely something that exists and is
theirs) is a flagged follow-up, not built here.**

Loop wiring (`app.services.penny_agent`): flow fix, 2026-08-30, same day as
the original build — the propose-tool schemas (eight as of "Doctrine
amendment #2" above, which added `propose_set_card_apr` on top of the
same-day recategorisation amendment's seven) are now ALWAYS appended to the
tools offered to the model, consented or not. The first version gated
the schema itself on `preferences_col`'s `penny_agent_consent`, which turned
out to make the whole point of a dispatch-level gate unreachable: an
unconsented user asking Penny to do something got a model that never knew a
propose tool existed, so it just declined out-of-scope instead of ever
triggering the one-time consent moment. The gate now lives ONLY at dispatch
time — the model is free to attempt any propose tool whenever a request
calls for it (the system prompt says nothing about consent or availability,
so the refusal never reads as a model-authored decline), and the loop
refuses to actually call `execute_tool` unless `penny_agent_consent` is set,
returning `{"consent_required": True}` instead — the attempted intent is NOT
persisted, no proposal is built. This is what the frontend's one-time
consent card is FOR: show it, and once granted, auto-resend the same
question. When a propose tool DOES return a proposal (consented path), the
loop stops immediately (no further model call, the tool result already
carries a final, deterministic summary/consequence) and `run_penny_agent`
returns `{"proposal": {...}}`. `app.routers.can_i`'s `/can-i` response gains
a `proposal`/`consent_required` branch, both additive on the wire (it was
parallel to a `scenario` branch, removed by G246).

## G455 (2026-11-11): tips behind TIPS_ENABLED

With `TIPS_ENABLED` off (the default, and production) Penny has no tip tools: `get_insights`, `propose_mark_insight_opened`, `propose_save_insight_context`, `propose_dismiss_insight` and `propose_pin_insight` are dropped from the tool list offered to the model (`penny_tools.visible_tool_schemas`), from the propose-tool catalogue in the system prompt, and from the MCP connector's `tools/list` and `tools/call`. `execute_tool` also refuses them by name, so a stale call returns an error rather than reading or changing a tip. The merchant-label tools (`propose_label_merchant`, `propose_remove_merchant_label`) are bill labelling, not tips, and stay. Turning the flag on restores all five with no data change.

## G241 (2026-10-08): Penny could not do basic arithmetic

Kevin reported Penny failing simple arithmetic. The audit
(`docs/penny/G241-arithmetic-audit.md`) found the calculator already existed;
the dominant cause was system-prompt rule 5, which sent any question that
was not visibly about the user's own money (a bare "what is 1,250 minus
380", a split, a percentage) to the `OUT_OF_SCOPE` sentinel and so to the
generic refusal, before `calculate` was ever considered. Fixes, all in the
existing architecture (no second calculator, still no `eval`, still
read-only):

- **Rule 5 narrowed, rule 1 tightened** (`app/services/penny_agent.py`):
  basic arithmetic is never out of scope; any arithmetic, even one
  subtraction over figures a tool just returned, goes through `calculate`;
  a date projection quotes `projected_text`, which is already hedged ("At the
  same rate, roughly March 2027. That is an estimate, not a promise"). The
  off-topic sentinel, the "facts, never advice" rule and the advice-shaped
  rule are unchanged (a control row pins that weather and "which ISA
  provider" are still declined).
- **`calculate` extended** (`app/services/safe_calc.py`,
  `_exec_calculate` in `penny_tools.py`): named `inputs` so the model passes
  fetched figures by name instead of retyping digits, `£`/thousands-comma/
  Unicode-minus normalisation, `sum`/`avg`/`shortfall`/`periods_to_reach`/
  `per_week`/`pct_change`/`share`, `result_formatted` for a `unit`, the
  working in `inputs_used`, and a hedged date projection. Names resolve only
  from `inputs`; a name that is a function name, an attribute, a subscript or
  anything else not on the whitelist is rejected exactly as before.
- **Two small read-tool fixes** that arithmetic depended on:
  `get_category_spend.last_n_months.window.days` (a weekly average needs the
  real day count: 90 days is 12.86 weeks, not 12), and `search_transactions`
  now returns `matched_count` / `matched_spent` / `matched_received` /
  `truncated` summed in Mongo over EVERY match (it used to return at most 20
  rows with `count: len(rows)`, so any "total at X" was a sum of a truncated
  list). `get_goals` gained a server-derived `remaining`, so "how much more do
  I need" is a lookup.
- **Token cost.** The tool catalogue is part of the cached prefix. Measured
  on the live eval, the prefix grew from 18,087 to 18,411 prompt tokens per
  round (+324 tokens, +1.8%), almost all of it cached (17,993 cached): the
  `calculate` schema now has an `inputs` object and three more parameters
  (though it is shorter in characters), plus the two prompt-rule edits. That
  is a one-off cache write per prefix change and about +1% cost on a warm
  cached round. Measured per-question cost and the eval are in the audit.
- **Eval.** `backend/tests/penny_arithmetic_corpus.py` is the shared corpus;
  `tests/test_penny_calculator_corpus.py` is the deterministic half (100%
  bar) and routes each row through the B38 fake-model harness;
  `scripts/penny_live_eval.py` is the manual live half. The full question
  matrix (85 rows, every screen key and every read tool) is
  `docs/penny/question-matrix.md`.

Coverage checklist entry: a new question shape needs (1) a tool or a
prompt rule, (2) a row in `docs/penny/question-matrix.md`, and (3) if it is
arithmetic, a row in `penny_arithmetic_corpus.py` with a deterministic
`reference`. Known follow-ups are listed at the end of the audit.

## G245 (2026-10-09): compound-growth what-ifs

Kevin's UAT question "what would happen if I contribute £300 a month at an
interest of 6.5%" was misrouted to the life simulator, which modelled the
contribution as a cost and dropped the rate. G245 extends `calculate`
(no parallel tool) with `safe_calc.future_value`. Convention, stated to the
user in the tool result: monthly compounding at the annual rate divided by
12, each contribution paid at the END of its month, a starting balance
compounding from month one, constant rate, no fees, tax or inflation. Bounds:
0 to 600 months, rate 0 to 100%, amounts up to 1e9, result under 1e12.
Kevin's check: £300 a month at 6.5% for 12 months with no starting balance is
£3,709.21 (£3,600 paid in, £109.21 growth).

Routing and answer shape (system-prompt rule 13): a growth or interest what-if
goes to `calculate` with `growth`, the answer is INLINE in chat (no card, no
"Run it"), the horizon is the one the user names, else 12 months with an offer
of 5, 10 or 20 years that is not computed unless asked, and the answer is
hedged ("at a constant 6.5%, not guaranteed; returns vary and capital is at
risk for investments"). "If I save £200 a month, how much will my savings be
in 6 months" fetches the balance first (`get_accounts` or `get_goals`) and
adds it. Capability boundary, Kevin's words: Penny may give factual
information and calculations, but never "invest in this" or "do this";
nothing here recommends a product, provider or action.

## G246 (2026-10-09): the life simulator was removed

Kevin: the "what if" simulator no longer makes sense; Penny answers what-if
questions inline. There was never a scenario TOOL in this catalogue: the
simulator ran as a deterministic gate in `/can-i` BEFORE the loop
(`looks_like_scenario`, then a slot-confirm card with "Run it" that opened
`/scenario`). All of it is deleted: `app/routers/scenario.py`,
`app/services/scenario.py`, `POST /scenario/parse` and `/scenario/run`, the
`/scenario` page, the "Here's what I understood" card, the `scenario` fields on
the `/can-i` response, the `g100-scenario-canvas` preview, and the `explain`
topic `month_end_cash` (it described only the simulator's figure). The debt
planner's `scenario_b` is a different concept and stays.

What replaces it, all in the loop and all inline, no card: arithmetic and cash
what-ifs ("if I move £825 from Monzo", "if I spend £40 today", "what if my rent
goes up by £100") fetch live figures with `get_accounts`, `get_safe_to_spend`
or `get_upcoming_bills` and run `calculate` over them (system-prompt rule 13);
growth and interest what-ifs use `calculate` with `growth` (G245, above). These
questions are pinned in `backend/tests/penny_arithmetic_corpus.py`. A
contribution is money put aside, never a cost. Full inventory and the
keep/delete decision per use: `docs/penny/G246-scenario-removal.md`.

## G251 (2026-10-10): tables from data, not typed markdown

Kevin asked Penny to "tabulate" his OpenRouter transactions and got a pipe
table as one wrapped paragraph. Two causes: the REPLY parser joined every
line with a space (so a typed table was flattened), and the client drew replies
as plain text. Fixes, structured path first:

- **`as_table: true`** on `search_transactions` and `get_category_spend`. The
  prompt (rule 16) tells the model to set it when the user asks to tabulate,
  list or compare rows, and never to type a table. The executor builds a typed
  block, the loop (`run_penny_agent`) validates it, takes it OUT of the tool
  result, and attaches it to the reply as `table`. The model only gets a
  `table: {shown, rows, columns, instruction}` marker plus the tool's totals,
  so it cannot retype or invent a row, and the rows cost no tokens. A table is
  built only when the call came through Penny's loop (private `_table_ok`
  flag; `routers/mcp.py` strips underscore keys), so the MCP connector never
  returns one.
- **Block shape** (`app/services/penny_table.py`): `{title, columns:[{key,
  label, kind: text|money|date|number|rate, align}], rows:[{key: cell}], note?}`;
  max 12 columns, 50 rows, 24 KB; cells typed (money is `{amount, currency}`,
  signed, so money out is negative; date is `YYYY-MM-DD`); HTML-looking or
  control-character strings are rejected, undeclared row keys rejected.
  Builders strip angle brackets from data first.
- **`search_transactions` rows** (cap 50 with `as_table`, 20 otherwise): date,
  description, category, amount in the transaction's own currency, then
  optional columns that exist only when a row really carries the value: In GBP
  (`amount_gbp`, `gbp_amount`, `home_amount`), FX rate (`fx_rate`,
  `exchange_rate`), Fee (`fee`, `fee_amount`). Synced bank rows today carry
  none of those three, so a real transaction shows Amount and its currency
  only; the columns appear when a provider starts storing them. Missing
  columns are omitted, never printed as "None shown".
- **`get_category_spend` rows**: with a category, one row per calendar month
  over the window (`months`, default 6 with `as_table`), empty months as zero,
  server-summed; without one, the top 12 categories this pay period.
- **Storage**: an assistant turn in `penny_conversations` keeps the reply text
  plus the same validated `table` (user-visible values only, never a tool
  payload); the restore path renders it.
- **Fallback**: if the model still types a pipe table, the REPLY parser now
  keeps line breaks for block markdown (tables, lists) and the client renders
  it through a whitelist (`components/PennyMarkdown.tsx`: table, thead, tbody,
  tr, th, td, p, ul, ol, li, strong, em, code, plus br and in-app links; raw
  HTML skipped, images dropped, external links shown as plain text). remark-gfm
  is not a dependency, so a small GFM table parser lives in `lib/pennyTable.ts`.
- Golden rows `spend-10-tabulate-transactions` and `spend-11-tabulate-by-month`
  pin the tool and `as_table: true`; `check:g251-penny-table` covers rendering.

## G252 (2026-10-10): charts from data, not drawings

Kevin asked for "show my eating out by month as a bar chart", "pie of where my
money went" and "chart my balance". Same structured path as G251 tables:

- **`as_chart: bar|line|stacked_bar|donut`** on `search_transactions` and
  `get_category_spend` (prompt rule 17). The model picks only the TYPE; the
  executor builds the points from its own rows, the loop validates the spec
  (`app/services/penny_chart.py`), takes it OUT of the tool result and attaches it
  as `chart`. The model gets `chart: {shown, type, series, points, summary,
  instruction}` and never the points. Built only through Penny's loop (private
  `_chart_ok`, stripped from MCP calls), so the connector never returns a chart.
- **Spec**: `{type, title<=80, x:{label, kind: date|category|text}, y:{label,
  unit: money|number|rate, currency?}, series:[{name, points:[{x, y}]}], note<=200?,
  summary}`. Caps: 4 series, 36 points per series (bar/line/stacked), 8 slices for
  a donut with the tail grouped into "Other" and the note "Smaller categories
  grouped as Other". Money is `{amount, currency}`, one currency per chart;
  donut and stacked values must be non-negative; HTML or control characters and
  unknown fields are rejected. `summary` is built server-side from the validated
  data (any supplied text is discarded), e.g. "Eating Out by month: highest in
  Aug 2026 at £312, lowest in Sep 2026 at £94.50."
- **`chart_from_rows(table, type, x_key, y_keys, ...)`** turns any G251 table block
  into a spec, so any tool that can return rows can return a chart. Over-long
  series keep the latest 36 points and say so in the note.
- **Wired**: `get_category_spend` (with a category: one bar per month, series named
  after the category so it wears the category colour; without one: the top
  categories this pay period, best as a donut) and `search_transactions` (totals per
  day, week or month, whichever fits 36 points, commonest currency only; debit-only
  results chart "Spent", mixed ones chart the net and say "not a balance"; a donut
  groups by category; up to 200 rows read for a chart).
- **Fallback rule**: a pie or area is a donut or line; an unsupported type (scatter,
  radar) gives the G251 table with a one-line note; data that cannot be that type
  becomes the nearest (a donut over months is a bar, one series stacked is a bar, one
  point as a line is a bar) with a note.
- **Named accounts**: `search_transactions` takes `account`, resolved against the
  user's own accounts (name, tidied name, provider) whole-word and case-insensitively,
  never a substring; a unique exact name wins, otherwise more than one candidate is
  `ambiguous` and none is `unresolved`. Either returns `account_recognised: false`
  with the user's account names (capped at 10) and no rows, and Penny must say
  "Sorted keeps no balance history and I could not match an account called X". A
  resolved account filters by `account_id` and titles the chart "<Account> money in
  and out" with the note "Net of money in and out, not a balance." Never chart a
  named account via `q` or `merchants`.
- **Stacked bars**: `get_category_spend` takes `categories` (2 to 4 names, capped at
  4 series) with `as_chart: stacked_bar`, one series per category by month; one
  resolvable category falls back to a bar.
- **Balance history**: no tool returns it. The app keeps no balance snapshots
  (`get_account_activity` returns the current balance and period activity only), so
  "chart my balance" is a line of money in and out via `search_transactions`, labelled
  as net and not a balance. Follow-up: a balance-history tool needs stored daily
  snapshots first.
- **Storage**: assistant turns keep the validated `chart` next to the text; restored
  chats redraw it. Client: `components/PennyChart.tsx` (recharts, as on Spend).
- Golden rows `spend-12-chart-by-month`, `spend-13-pie-of-categories` and
  `spend-14-chart-account-balance`; `check:g252-penny-chart` covers rendering.

## G265 (2026-10-11): periods are labelled by the tool, never by the model

Defect: asked to aggregate spending over the last 6 months, Penny said "across the
last 6 months" above a table of this pay period's figures. `get_category_spend` ignored
`months` when no single category was given.

- **All categories over a window**: `months` set and `category` omitted aggregates
  EVERY category over the rolling window (today minus N calendar months to today, London
  date, `penny_period.window_period`). It reads through the Spend page's own loader and
  bucketing (`spend_verdict._load_period_txns` + `bucket_transactions`): custom category
  first, income and movement kinds excluded, home currency only, refunds netted, "Other"
  reported apart as `uncategorised_total`. Per category: `total`, `payments`,
  `monthly_average` (total / N). Without `months` it stays the current pay period.
- **`period`** on the result: `{label, start, end, months, kind}`. Labels are built from
  real dates: "6 months, 11 Apr to 11 Oct", "this pay period, 25 Sep to 29 Oct" (the verdict
  tool also says "last pay period, ..."). Table and chart titles are built from the label
  (`Spending by category, 6 months, 11 Apr to 11 Oct`), never from model text. A single
  category over N months carries the window as `period` and keeps the pay period on
  `this_period.period`.
- **Table**: Category, Total, Payments, Monthly average. **Chart** with months and no
  category: a stacked bar per calendar month over the top four categories plus Other
  (`MAX_SERIES` is now 5, still four named categories); bar and line requests become that
  stacked bar with a note, a pie shares the window by category.
- **The guard** (`penny_period.guard_reply`, called in the loop on the final HEADLINE and
  REPLY): a period phrase the model wrote ("the last 6 months", "over 3 months", "this pay
  period", "this month") that matches no period a tool returned is replaced with the
  latest tool label, logged as `penny_period_guard_rewrite` and counted in
  `penny_period.GUARD_REWRITES`. No tool period, or no phrase, leaves the text alone.
  Only unambiguous mismatches are rewritten: with several different period phrases a
  mismatched one is rewritten only to a label of the same kind (window or pay period)
  that no other phrase already uses, otherwise the text is left alone and
  `penny_period_guard_skip` is logged. Deal, term and repayment spans ("0% deal runs over
  12 months") and "N months ago" are not period claims; "the last year" counts as 12
  months; "N-month average" is rewritten only when it is the sole phrase.
  The guard is fail-safe (any error returns the original text, logged as
  `penny_period_guard_error`, wrapped again at the loop call sites); "last month" and
  "this month" are calendar months and never relabelled; non-spend spans are also
  recognised from the words after the span ("would repay", "costs"); two different
  mismatched phrases are never both turned into one label.
  Prompt rule 18 asks the model to state `period.label` exactly.
- **Audit of the other windows**: `search_transactions` totals share the row query so
  date_from/date_to are honoured, and the result now carries the range as `period`;
  `get_account_activity` honours days/date_from/date_to and now labels its window;
  `get_spend_verdict` honours period_offset and is labelled; `get_savings_position` takes
  no window (a fixed 90 day smoothed monthly basis); `check_affordability`'s timeframe is
  forward-looking and flagged when assumed.
- Golden rows `spend-17-aggregate-six-months` and `spend-18-by-category-this-period`;
  tests in `tests/test_penny_multi_month.py`.

## Coverage checklist

The screen-by-screen question inventory driving this catalog lives in
`docs/penny/question-inventory/` (four docs: home-and-penny, spend,
planning-grow-debt, insights-accounts-mirror). Use it as the checklist for
"does a tool exist to answer this" before adding a new one.

~~No write tools in any phase without a separate owner decision: Penny never
moves money, never recategorises, never dismisses. A future v2 may add
propose-only tools that render confirm cards.~~ Superseded 2026-08-30 (see
"Write tools (propose-only)" above) — that separate owner decision has now
been made; kept here as history rather than deleted, per this doc's own
convention.

---

## What stays deterministic

Short-circuits before the loop, unchanged and in this order: greeting,
length gate and the `OPENROUTER_API_KEY` guard (scenario detection into a
slot-confirm card was a fourth gate until G246 removed it). Everything else — every affordability question, every tax
question, every spend/planning/debt/insights question, every page-explainer
ask — now goes through the loop. The honesty guards shipped 2026-08-26 (the
cannot-answer-subject rule, explicit zero-interest facts in debt grounding,
the verdict-quoted-verbatim rule) are the tool-result contract: tools return
complete facts so the model has nothing to invent.

---

## Loop guardrails (unchanged)

- Max 4 model calls per message (first plus 3 tool rounds); at cap, answer from facts in hand.
- One `increment_ai_chat_usage` per user message, regardless of tool rounds.
- Widened to a roughly 60s total budget (40s soft, 20s grace), 2026-08-31 (owner-reported bug: "If we move 825£ from my Monzo account, how much will be left" got the generic refusal). The original 12s/15s figures assumed ~2-4s per OpenRouter round trip; live measurement the same day found `anthropic/claude-haiku-4-5` via OpenRouter routinely taking 10-25s per round trip (confirmed provider/model-side, not network: a control call to a small Llama model over the identical path returned in under a second), so the old budget could not survive even one tool round. Neither suspected gate (the scenario detector, the model's own scope framing) was at fault, see `app.services.penny_agent`'s own dated comment on the constants for the full evidence trail. On timeout or any failure, the deterministic refusal is still returned.
- Every tool trace logged (tools called, arguments, duration, rounds) so a bad answer is debuggable from journalctl.
- System prompt v2 carries house style plus: advice-shaped-question doctrine (facts, not prescription), UK tax-mechanics general knowledge (chat.py's own doctrine folded in), up to 3 sentences when a breakdown genuinely needs it, and conversation-history-is-authoritative for follow-ups.
- History stays the existing 6-turn text cap; tool results are always fetched fresh, never carried between messages.
- Model: `anthropic/claude-sonnet-5.5` (G534, 2026-12-09; was `anthropic/claude-haiku-4-5`), with `max_tokens` 500 and the 35s request / 40s soft / 20s grace budgets unchanged: G524 measured Sonnet 5.5 at p50 4.3s and p95 10.6s per whole message, well inside them. A typical answer becomes 2 or 3 calls instead of 1.

---

## Phasing (historical record — Phase 1/2/3 below are superseded)

1. ~~Phase 1, loop as fallback.~~ Shipped, then immediately superseded the
   same day: the entertainment-spend bug proved a confidently-wrong route
   never reaches the fallback branch at all, so scoping the loop to the
   refusal path structurally cannot fix that class of bug.
2. ~~Phase 2, invert per domain.~~ ~~Phase 3, delete the ladder.~~ Collapsed
   into one cutover: the ladder was deleted outright rather than migrated
   domain by domain, since every domain's own routing code was equally
   capable of the same confident-miss failure mode.

### What was deleted

`_resolve_deterministic_route` and its whole call chain: `CATEGORY_SYNONYMS`,
the SPEND/DEBT/PLANNING tier regexes and `_route_domain`, per-screen
vocabulary fallback, the tax question tiers, the ISA-capability/saving-vs-
investing/categorisation-explainer/page-explainer matchers, the category-
spend-history and current-period-category-spend handlers, the payday-status
template, `_try_followup_inheritance` and its four per-route inherited-
follow-up handlers, and the four `_handle_*_domain` LLM-prompt-building
functions (spend/planning/debt/insights). `backend/app/routers/can_i.py`
shrank from 5,409 lines to ~525.

### What survives

- The greeting/length/API-key gates, byte-identical (the scenario gate was removed by G246).
- The deterministic refusal fallback (now reached when the loop itself
  returns `None`, not after a ladder miss).
- `GET /can-i/suggestions` (the chip-seeding endpoint) — untouched, it never
  routed through the ladder.
- Every fixed reply STRING the ladder used to gate to (ISA capability,
  saving-vs-investing, categorisation, the 8 page explainers) — moved
  verbatim into `get_page_explainer`'s topic table in `penny_tools.py`, no
  copy lost.
- The deterministic affordability ARITHMETIC (the golf-session-bug fix, the
  £-delta/multi-month-fit headline logic, nearest-yes-amount) — extracted
  into `app/services/affordability.py` as `check_affordability`'s engine,
  now called with a model-supplied `amount`/`timeframe` instead of full-
  question regex extraction.
- The "move" jargon translation from the spend domain handler — moved into
  `get_spend_verdict`'s own tool executor, so `reading` never reaches the
  model in the confusing form in the first place.
- The user's OWN tax figures (income, pension, adjusted net income,
  personal allowance remaining, Child Benefit) that the deleted tax-question
  tier used to inject via `chat.answer_tax_question` — an independent audit
  (2026-08-26) caught that the rebuild's tax doctrine covered only GENERAL
  mechanics, so a personal question like "how much personal allowance do I
  have left" lost its real answer. Restored as `get_tax_position`, backed by
  `chat.build_tax_fact_pack` (extracted out of `answer_tax_question` so both
  callers share one derivation).
- The ask-when nudge for a large, dateless one-off spend (owner-reported UX
  bug: "Would I be able to afford a trip for 2000£" must ask when the trip
  is, not silently judge it against the current pay period) — the same
  audit caught that the deleted ladder's deterministic reply-suffix
  guarantee had no loop-native equivalent. Restored as a TOOL RESULT signal
  instead: `check_affordability` sets `ask_when: true` when it judged a
  large, timeframe-less amount against the current period (same 0.5-of-
  envelope threshold the deleted predicate used), and a system-prompt rule
  instructs the model to act on it. The one piece not carried over: the
  deleted predicate also required a one-off-shaped SUBJECT word ("trip",
  "holiday", ...) present in the question text; `check_affordability` never
  sees the raw question, so the signal here is threshold-only.

### Known drops (owner decision pending)

- **Commitment hand-off offer.** The deleted ladder's amount+horizon
  "Set this up: £X/period" chip (offering to turn a future-dated
  affordability answer into a tracked commitment) has no equivalent in the
  loop-first flow — `check_affordability` returns facts, not an `offer`
  payload, and `can_i.py`'s new response shape has no field for one. The
  audit confirmed the frontend guards this safely (the feature simply never
  renders, no broken state), so this is a deliberate, flagged gap rather
  than a silent regression, awaiting an owner decision on whether a future
  propose-only tool should restore it.

---

## Honest failure modes (unchanged)

- **Wrong-but-real tool called.** The answer is grounded in a true, possibly irrelevant fact, the trace shows it and the prompt gets tuned.
- **A figure stated without a tool call behind it.** The prompt requires a tool call behind any figure. This is instruction-enforced, not mechanically enforced.
- **Retrieval variance.** Which facts get consulted becomes model-chosen, the facts themselves never vary.

---

## Acceptance corpus

`backend/tests/test_can_i.py`'s original 2,900+ line acceptance corpus,
which pinned the deterministic ladder's behaviour question by question,
retired along with the ladder it pinned — there is no ladder left to
protect a question-by-question route against. The surviving suite (three
test files, 85 tests total — 23 in `test_can_i.py`, 30 in
`test_penny_agent.py`, 32 in the new `test_penny_tools.py`) covers: the
gates that still run before the loop (greeting, length; scenario was removed by G246), the
`/can-i` wire shape and usage-quota discipline, the deterministic refusal
fallback, `GET /can-i/suggestions`, the loop's own mechanics (rounds, tool
dispatch, the wall-clock ceiling, the OUT_OF_SCOPE sentinel),
`check_affordability`'s verdict pass-through and restored `ask_when` nudge,
`get_category_spend`'s server-side aggregation and home-currency filter,
`get_tax_position`'s personal figures, an integration test replaying the
exact motivating bug ("How can I improve my entertainment spending") to
prove it now reaches the loop rather than a synonym match, a
personal-allowance integration test proving the loop reaches
`get_tax_position` rather than answering from general knowledge alone, and
(2026-08-27) `test_penny_tools.py`'s coverage of the four new tools'
documented shapes, `explain`'s coverage across at least 5 term / 4 number /
3 action keys plus the unknown-topic valid-key list, the enrichment fields
on the debt/bills/insights/accounts/goals/spend-verdict tools, and
(post-audit, 2026-08-27) `get_today_brief`'s `persist=False` proof — a real
end-to-end `compute_today_items` run against spy collections asserting
zero write calls while the one-time surprise is still visible, plus a
`persist=True` guard test — and `get_account_activity`'s ambiguous-name
handling (duplicate names, a unique name, and an id always resolving).
Money-basics retirement (2026-08-27): the rotating "Money basics" Home card
was retired as a UI surface entirely (owner decision — education arrives
when asked, not on a 16-day rotation); its 16 curated explainers
(`app/content/money_basics.py`'s `MONEY_BASICS`) now ground `explain`'s new
category (e) instead, imported rather than copy-pasted so content can't
drift between the two. `test_penny_tools.py` covers at least 3 basics keys
returning real text, an unknown key still returning `available_topics`, and
a regression guard asserting no em-dash/en-dash survives in any
`MONEY_BASICS` title/body/takeaway.

Recategorisation amendment (2026-08-30): `backend/tests/test_penny_proposals.py`
(not yet listed above — that file and Penny Agent Mode v1 both postdate this
section) gained the `propose_recategorise_transaction` coverage: resolution
by id and by a merchant+date+amount triple, ambiguity, an out-of-reach
source-collection error (a transaction outside `transactions_col`), an
invalid category returning nearest-match suggestions, a movement-category
rejection, missing/invalid `scope`, both proposal shapes verbatim
(`just_once`'s "Changes only this transaction." and `always`'s real
blast-radius count from fixture history, `exclude_id`-adjusted so the
primary transaction is never double-counted), the Pro-tier gate at both
propose and execute time, the execute dispatch to each scope's real code
path (including "always"'s PATCH-then-`add_rule` two-step), and a standing
guard asserting no guardrail-queue-shaped tool name (`transfer_pair`,
`miscategorised`, `resolve_movement`) ever appears in `PROPOSE_TOOL_NAMES`.

Card-APR amendment #2 (2026-08-30): `test_penny_proposals.py` gained
`propose_set_card_apr` coverage: verbatim-provenance passing when the rate
is in the current message, passing when it's only in an earlier user turn,
refusing (`needs_input`, no proposal doc written) when the model's figure
never appears in the user's own words at all, and refusing a vaguer stated
figure ("roughly 25") against a more-precise invented one (24.9) even
though a different exact number (25) IS present; fuzzy card resolution
including the two-cards-both-named-MASTERCARD ambiguity with balance and
last-4 in each match; APR bounds (negative, over 100) rejected; and the
execute dispatch replaying through `card_terms.py`'s own `save_card_terms`
with an existing card's promo segments verified to survive an APR-only
proposal untouched.

---

## Operating rule while the loop runs everything

New facts and engines flow freely as new TOOLS. New ROUTING rungs in
`can_i.py` are no longer a thing to add at all — there is no ladder left to
extend. If a question needs a new capability, it needs a new tool (or a
system-prompt doctrine addition), never a new deterministic gate in the
router.

---

## Not-MCP decision

Recorded 2026-08-26: no MCP server for Penny. MCP is standardised tool
cataloguing for third-party clients; Penny is first-party, so the catalog
goes in the OpenRouter request payload and the loop lives in our backend. An
MCP wrapper becomes worthwhile only if external assistants should ever talk
to Sorted, and the tool layer here is shaped so that wrapper would be thin.

**Update, 2026-09-08 (F3):** that wrapper now exists. A real MCP read
connector lives at `/mcp` (`app/routers/mcp.py`), for a user's own external
AI assistant (Claude, ChatGPT, ...) to read their Sorted data. This does not
reverse the decision above: Penny's own loop still calls `execute_tool`
directly with the OpenRouter-shaped catalog, unchanged. `/mcp` is a second,
outward-facing caller of that same dispatch, not a replacement for the
first. v1 rules, all owner decisions from 2026-09-08:

- Only the read tools in `TOOL_SCHEMAS` are reachable, minus
  `search_transactions` (excluded outright). `PROPOSE_TOOL_SCHEMAS` is never
  reachable from `/mcp` and never will be without a separate, explicit
  decision, since v1 has no write path and no consent flow for one.
- No raw transaction rows cross the connector at all, under any scope.
  `app/services/mcp_mask.py` strips every per-transaction row (a dict with
  a description/merchant name, an amount AND a date, the shape of an
  actual bank transaction) from every tool's output, plus
  `get_account_activity`'s `first_transaction`/`last_transaction` and
  `get_spend_verdict`'s `unresolved.largest` specifically, plus banking
  identifiers (account numbers, sort codes, IBANs, consent ids, tokens) by
  key name anywhere in the tree. Assistants get aggregates, verdicts and
  figures, same as this doc's "tools return facts a person would actually
  understand" doctrine, just for a different reader.
- Scopes are `accounts:read`, `plans:read`, `insights:read`. `transactions:read`
  does not exist yet; v1 has nothing for it to gate.
- Included in Standard and Plus (5,000 calls/month; B53 replaced Connect and Max,
  B67 reshape); not included in Statements or Lite. The tier's monthly allowance, a
  per-principal burst limit (60/minute) and a per-principal daily soft cap
  (500/day, keyed by OAuth client_id or uid rather than IP so Claude's and
  ChatGPT's shared egress ranges never share a bucket, F7, see DEPLOY.md's
  "Rate limits" paragraph) are all enforced in `app/routers/mcp.py`; every
  `tools/call` writes one audit doc (`mcp_calls_col`) the caller can read
  back via `GET /mcp/audit`.

**Update, 2026-09-08 (F2):** the OAuth 2.1 authorisation server landed
(`app/routers/oauth.py`), so `resolve_mcp_principal` now issues real
per-token scopes instead of the F3 stopgap of granting a session bearer all
three. Dynamic client registration (RFC 7591), PKCE (S256, mandatory —
every connector is a public client, no secret is ever issued), a consent
page at `/oauth/consent` that reuses Google/Apple sign-in, and revocable
opaque access/refresh tokens (1h / 30d with rotation). A `sorted_at_...`
bearer resolves to that token's own client and scopes; a plain session
bearer worked as it did under F3 until F37 (2026-12-01) removed that path:
only OAuth access tokens reach `/mcp` now, and anything else gets a bare 401. Nothing about the tool catalogue, `TOOL_SCOPES`, or the masking rules
above changed.

**Update, 2026-09-08 (A17):** all of the above is now gated behind
`MCP_CONNECTOR_ENABLED` (backend) / `NEXT_PUBLIC_MCP_CONNECTOR` (frontend),
both default off. With the flag off, `/mcp` and `/auth/oauth/*` are not
registered in `app/main.py` at all (no routes, no OpenAPI entries), and
`app/core/auth.py`'s `/mcp` discovery header and `sorted_at_` bearer
pass-through are inert, so production ships with the connector entirely
absent, matching the Finexer compliance answers ("planned", not live). It
is only on for this VPS's UAT for now; see `DEPLOY.md`'s "MCP connector
flag" section for the exact env vars and the launch-day checklist (turn
both on, regenerate the legal PDFs with the flag on).

**Update, 2026-09-14 (F18, hardening the quote-verbatim contract for
external harnesses).** The "quote it verbatim" doctrine two paragraphs up
("The change") is enforced inside this app by `app.services.penny_agent`'s
`_SYSTEM_PROMPT`: no exceptions, every £ figure verbatim, never
recomputed, and every server-decided verdict/state word reproduced
exactly. A 2026-09-14 audit of the harness found that contract lived ONLY
in that prompt. `app/routers/mcp.py` hands the SAME `TOOL_SCHEMAS` to an
external harness (Claude.ai, ChatGPT, ...) over `/mcp`, and an external
harness has none of Penny's own system prompt, only what the MCP
`tools/list`/`initialize` responses actually advertise. So a connected
assistant could sum two real Sorted figures, or report its own "tight"
where the backend said "comfortable", and the wrong answer would read as
Sorted's own.

Fixed by moving the load-bearing parts of the contract onto the wire, in
two places:
- `MCP_SERVER_INSTRUCTIONS` (`app/routers/mcp.py`), sent once as
  `InitializeResult.instructions`, the MCP-spec field for exactly this
  ("a hint... SHOULD NOT be relied upon to strongly influence the model's
  behavior"). One copy of the parts that apply to every tool: quote every
  £ figure verbatim rather than recomputing/deriving/summing/rounding one,
  use `calculate` for multi-step maths, reproduce a server-decided
  verdict/state word exactly rather than substituting your own, and treat
  every future-dated figure as an estimate, never a promise.
- Every one of the 19 tool descriptions in `TOOL_SCHEMAS`
  (`app/services/penny_tools.py`) now carries its OWN short verbatim-
  quoting line, since a client is free to ignore the `instructions` hint,
  and a tool's own description is what the model actually reads at the
  point it uses a result. The four tools whose result carries a genuine
  server-decided verdict/state word (`get_safe_to_spend`'s `state`,
  `get_spend_verdict`'s `reading`, `check_affordability`'s `verdict`,
  `get_mirror`'s aim on-track status) each say so explicitly, in addition
  to the verbatim line. This is a doctrine restatement, not a new rule:
  Penny's own loop already behaved this way, the fix is that the SAME
  words are now visible to whichever model is calling the tool, first-
  party or not.

Deliberately left prompt-only, not ported to the schema: `_SYSTEM_PROMPT`'s
UI-shaped rules (the HEADLINE:/REPLY: two-line output format, the
OUT_OF_SCOPE sentinel, "never repeat what the current screen shows",
British English/no em-dash copy style, the advice-vs-facts/FCA framing,
the 63-key `explain` follow-up routing heuristics). None of those govern
HOW a tool's own output may be used, which is this item's scope; they
govern how Penny's specific chat surface renders a reply, which has no
meaning to an external harness rendering its own UI.

### VIEW — structured screen context on /can-i only (B39, 2026-09-14)

`POST /can-i` accepts an optional `view` field alongside `screen`/`context`:
a small structured snapshot of what the CURRENT screen is actually
rendering (route, scope/period identity, a verdict word/sentence when the
screen has one, up to 6 labelled figures, an `asOf` timestamp), computed on
the frontend by the SAME code that renders the figures (see
`frontend/components/SafeToSpendCard.tsx`, `app/components/SpendPage.tsx`,
`app/planning/PlanningPage.tsx`'s own `setPennyScreenView` calls in
`components/PennySheetProvider.tsx`) so the two can never disagree, and
carried for the whole conversation from that screen (not one-shot — see
`PennyConversation.tsx`'s `ask()`). Replaces the old one-shot free-text
`PennyAskContext.summary`, which only one screen (`/spend/shape`) ever set
and which only ever grounded the first question of a thread.

Sanitised server-side in `app/routers/can_i.py`'s `_sanitize_view` (the
actual trust boundary — client input, never trusted as-is): fixed
allow-list of fields, capped figure count/string lengths, and any figure
whose label or value matches a sort-code/account-number/IBAN-shaped pattern
is dropped outright, never redacted-and-kept. Folded into the model's user
message by `app.services.penny_agent._build_user_content` /
`_format_view_block` as plain labelled text, not a JSON dump.

**Precedence and staleness rule** (system prompt rule 6, extended): a VIEW
figure is the exact value the user is looking at right now, and wins over a
fresher number the model's own tool call might return for the same
quantity — the user asked about what's on screen, not about whatever a
recomputation happens to say a few seconds later. The model may still call
a tool to explain what's DRIVING a VIEW figure (the reasoning), but must
never surface a second, different number for the same labelled quantity,
and must never mention that a tool disagreed. This is deliberately a
prompt-level rule, not a server-side numeric override: `_sanitize_view`
only validates shape/size/privacy, it never compares a VIEW figure against
a tool result itself.

Not wired into the MCP connector's tool schemas (`penny_tools.py`,
`TOOL_SCHEMAS`) — MCP is a headless surface with no "current screen" at
all, so `view` only ever reaches the model via `/can-i`'s own
`run_penny_agent` call, same scoping as `screen`/`context` above it.


## G472 (2026-11-15): one card rate or offer at a time

`propose_set_card_terms` replaces the whole promo list whenever `promos` is passed, which is fragile
for "add one offer". Four small tools, all in `app/services/penny_card_offers.py`, each change ONE thing:
`propose_set_card_rates` (purchase and/or cash rate), `propose_add_card_offer`, `propose_update_card_offer`
(by offer id, only the given fields) and `propose_remove_card_offer` (by offer id).

- **Which card.** `card_ref` is a card's id, name, bank or last 4 digits ("5500 ending 1111", "ending 1111").
  More than one match returns `ambiguous` with each candidate's last 4 and balance; Penny asks, never guesses.
- **Offer ids.** `get_accounts` returns each card's `card_terms.promos` with `id`, `offer_type`, `apr_pct`,
  `balance`, `until`, `revert_apr_pct` and `as_of`, plus `cash_apr_pct`. An update or remove names an id from
  there; an id that is not on that card (unknown, or another card's) is refused at proposal time and again at
  confirm time (409). Ids are kept on update and on every untouched offer.
- **Read-modify-write at confirm.** The proposal stores only the change (`op`, `offer_id`, the given fields).
  The executor (`can_i._execute_*_card_offer`) re-reads the stored list when the user confirms, applies the
  change, validates with the routes' own `_normalise_promos` (4 offer cap, duplicate and id rules, date and
  rate ranges) and writes through `_update_scoped_terms`, the scoped update under `save_card_rates` (only `propose_set_card_rates` calls `save_card_rates` itself; offer changes skip its re-check of untouched ended offers), so `bt_offers`,
  the statement override and the payment fields are never touched. An offer that has already ended blocks a
  change until it is removed.
- **Never invent a rate.** Every rate and balance passed to these tools must appear as a number in the
  user's own words (the `_user_texts` the agent loop injects server side, as for `propose_set_card_apr`;
  commas are handled, so "£1,455" matches 1455, ".5" is 0.5, and dates such as "1 June 2028" are removed first so their parts never count; the check is per conversation, not per card or per field). Otherwise the tool returns `needs_input` and Penny asks.
  System prompt rule 23 also forbids stating a rate, offer balance or end date that `get_accounts` did not
  return for that card and the user did not type. There is no separate reply-text guard for rates:
  the existing reply guards are scoped to their own tools' turns.
- **Whole-list saves keep the new fields.** `propose_set_card_terms`' promo item schema now also takes `id`,
  `offer_type`, `balance`, `revert_apr_pct` and `as_of`, so a whole-list save no longer drops them.
- Consent, the proposal record and the confirm step are the usual ones. Demo accounts may write their own
  synthetic card terms, as for the existing card tools.
