# Scenario regression suite (H140)

One JSON file per scenario in this directory. Each is a synthetic situation,
shaped like a real user's data but never copied from it, seeded into the
disposable `wealth_test_*` database and run through the real functions (no
fakes for the builders): `analytics.get_cashflow` (which runs
`_build_cashflow_response` plus the live-balance overlay and period facts),
`analytics.compute_safe_to_spend`, `analytics.at_risk_count` and
`companion.compute_today_items`. Only the clock is patched: `timeutil` and the `datetime`/`date` names in every app module are frozen to the scenario day (09:00 London) for the run. The same computed
snapshot is then replayed by the frontend (`npm run check:scenarios`), so the
client walks must agree with the server for every account.

Run: `backend/.venv/bin/python -m pytest -q tests/test_scenarios.py` (from
`backend/`) and `npm run -s check:scenarios` (from `frontend/`).

## The hand-computation rule

Every figure under `expected` is derived BY HAND, step by step, in
`expected.notes`, from the fixture's own figures (balances, bill amounts,
dates and the documented rules). Never paste a number from a program run: a
scenario that merely records what the code printed protects nothing. If the
program disagrees with the hand computation, one of them is wrong; find out
which before touching either.

## Fixture format

```
{
  "name": "...",
  "today": "2026-10-29",                       // patched as the user's today (09:00 London)
  "pay_period_config": {"type": "last_friday"},
  "confirmed_income_streams": [],              // preferences.income_streams shape
  "accounts": [                                // accounts_col docs (user_id added)
    {"_id": "acc-x", "name": "...", "provider": "...", "type": "BANK",
     "subtype": "TRANSACTION", "balance": 350.0, "currency": "GBP",
     "status": "connected", "include_in_safe_to_spend": true}
  ],
  "manual_accounts": [],                       // manual_accounts_col docs
  "cashflow_cache": {                          // cashflow_cache_col doc minus _id
    "recurring_spend": [...], "recurring_income": [...],
    "bnpl_commitments": [], "avg_daily_spend": 0
  },                                           // patterns_version is stamped by the harness
  "transactions": [                            // transactions_col docs; date is ISO
    {"account_id": "acc-x", "date": "2026-10-01", "amount": 1000.0,
     "transaction_type": "debit", "description": "...", "category": "Mortgage"}
  ],
  "commitments": [], "allocations": [], "card_terms": [],
  "expected": {
    "left_to_spend": 300.0,
    "accounts": {"<id>": {"spend_from": n, "after_payments": n, "low_point": n,
                          "verdict": "covered" | "short"}},
    "cover_plan": {"moves_total": 0, "moves": [{"from": "<id>", "to": "<id>", "amount": n}]},
    "payday_plan": {"total": n} | null,
    "at_risk_count": 0,
    "notes": "hand computation, step by step"
  }
}
```

`expected.frontend_known_gaps` (optional): `{"<assertion key>": "<reason>"}` for a
divergence that is a tracked defect. The frontend gate prints the reason on every
run and skips that check for that scenario only; delete the entry when the defect
is fixed. Assertion keys are of the form `<check name>: <account id>` (for example
`walk agrees with server positions: acc-bc`), as passed to `assertKey(...)` in
`frontend/scripts/scenarios.test.mjs`. A gap whose assertion now passes FAILS the
run (stale gap). No scenario currently carries one (the G363 client income gap was closed by G372).

`spend_from` is the figure Home shows (`spend_from_headroom`): the account's own Available, signed (G481, Kevin
2026-11-20, which replaced G479's low point and G436's closing figure): cash now less whatever its bills before
payday exceed its money in before payday, `cash - max(0, bills - money in)`. Money in only offsets bills and never
adds, and no timing or day-by-day order is involved, only the two totals. Bills are its predicted payments before
payday (an own transfer out of it counts as a bill); money in is income seen twice or more or confirmed, dated after
today, and an own transfer into it (both legs, whether or not the source can fund it). Then its goals and set-asides
come off, then any move set aside out of it, then any suggested move in from another current account. There is no
pool and no allocation. A shortfall is never floored away. Left to spend is the sum of the counted current accounts'
figures, less goals and set-asides on no counted account and the buffer (`expected.lines`: `accounts_total`,
`plans_total`, `buffer`, hand-derived in the notes). A fixture may set `spend_from_total` when it names every
eligible current account. `verdict` is "short" exactly when `after_payments < 0` or `low_point < 0`, otherwise
"covered": every per-account walk puts every credit before every debit, so an account's `low_point` is its Available
before plans and an account is short exactly when that is below zero.

## Snapshots (`out/<slug>.json`)

The harness writes each scenario's computed snapshot (cashflow lists, account
eligibility, accounts, plans) to `out/<slug>.json` and asserts it equals the
committed file. The frontend gate reads these files. When a code change moves
a figure on purpose, regenerate with `SCENARIO_WRITE=1` and review the diff:
a changed figure must be explained by the change, never accepted blindly.

## What is real and what is not

The harness opens its own client on the disposable `wealth_test_*` database,
rebinds every collection handle for the run and restores it afterwards. Nothing
the builders read is faked. The clock is frozen, including the 90-day wall-clock reads, so snapshots do not
drift with the real date. The `state` word is still left out of the snapshot. Not driven: `spend_impact` (it needs a
verdict context), Penny and any LLM call.

## Invariants asserted for every scenario

- Left to spend is exactly the counted accounts' own figures added up plus its explicit lines (`_check_headline_is_the_sum`), and no retired G414 allocation field exists;
- an account verdict is "short" if and only if `after_payments < 0` or `low_point < 0`;
- each cover-plan card's headline total equals the sum of its moves;
- the payday plan's total equals the sum of its destination moves when present;
- every bill in the period appears in exactly one account walk;
- (frontend) the client walk, positions and availability agree with the server.

## Coverage

G481 (Kevin 2026-11-20): the `g481-*` scenarios pin the one rule, Available = cash now - max(0, bills before payday - money in before payday). Kevin's production shape with invented names: 5.05 now, 77.91 out on 23 Nov, +649.59 predicted later gives 5.05 and is not Short (`g481-kevins-shape-money-in-offsets-the-bill-and-is-not-short`), and the same with no income gives -72.86, Short (`g481-kevins-shape-without-the-income-is-short`); the money landing first or last gives the same 34.89 (`g481-money-first-or-last-the-figure-is-the-same`); one account short with nothing to cover it (-64) and one short with room elsewhere, where the suggested move covers it once (G410, 924); a payment due today; and a bill and money dated payday (next period, so 34.89). `g481-a-transfer-counts-on-both-legs-even-when-its-source-cannot-fund-it`: Harbour 100 is due to send 300 to Meadow (50, pays 120): the transfer is a bill on Harbour and money in on Meadow, so Harbour is short 200, Meadow is 50 and the total is -150. The older scenarios whose figure moved are re-derived in their own notes (G402, G421, G442, G443, hsbc-incoming-transfer-then-mortgage-mid-window, natwest-three-answers, payday-itself x2, reconnected-account-two-salary-sightings, standing-orders-funded-mid-period).

Step 1 (H140): eve of payday, where everything dated on payday belongs to the next period (G359, G360), the same standing orders funded by a steady salary mid-period (G359, G360 funded-inflow rule),
monthly bills on the 1st with month-end pay (G354), a reconnected account with
two salary sightings and its one-sighting variant, with the salary mid-period (G359), the card
bill hold and its release (the hold was retired by G413, Kevin 2026-11-04: those scenarios now pin no hold, and
`two-amex-cards-*` pin two cards paid by direct debits with distinct references, a match rule that replaces the learned
series, and a matching payment that marks the defined bill paid).

Step 2 (H142), numbers are the board's scenario numbers:

- 2a `payday-itself-salary-landed-and-posted` (G362): the salary is in the balance and posted today, so the
  occurrence is closed and every real bill in the new period is deducted once (Left to spend 2,865). Known
  backend gap `payday_plan present`: with the occurrence closed the plan has no salary candidate, so the
  G172 landed-salary gate never runs and the plan stays up with a salary of 0.
- 2b `payday-itself-salary-landed-not-posted` (G362, money engine map D7): the salary is in the balance but no
  credit has posted, so the occurrence stays open and is credited twice. The overstated figures are pinned
  exactly (Left to spend 4,280 against a correct 2,865, Barclays after payments 5,005 against 2,005) and listed
  as backend known gaps.
- 5 `hsbc-incoming-transfer-then-mortgage-payday-eve` and `...-mid-window` (G360): the incoming payday transfer then
  the mortgage. On the eve both belong to the next period (after payments equals low point, 10); mid-window the
  transfer is credited because Barclays is funded, so the mortgage is covered (after payments 360, low point 10).
- 7 `goals-reserved-at-their-source-japan-and-4p-challenge` (G350, G351, G352): a goal funded from the salary account
  (stored source, kept there by the payday plan) and a scheduled daily goal (4p a day step) drawn from another
  current account (stored source). Slices reserved at their source in the positions and the payday plan's source
  needs, no goal pot is a plan destination. Headroom and the payday plan read the schedule through
  `_goal_source_slices` (G375), so the daily goal is 354.48 on every surface.
- G465 `g465-daily-goal-counts-only-payments-from-its-start`: a daily rising goal (12.12, +4p a day) starting mid-period with matching payments before and after the start; only the later ones count, the reserve is planned less paid (136.84), and Left to spend deducts it.
- G495 `g495-potless-goal-reserved-at-its-source-no-cover-move`: a goal with a stored source account but no funding pot is reserved at that source (cover finder, payday plan and Upcoming agree), so the finder never suggests moving money the goal has earmarked.
- G498 `g498-plan-short-account-is-not-a-payment-source`: a payment-short account and a plan-short account on the same run; the plan-short account (highest spare, so the old payment pass picked it) is never a source, and no account is both a destination and a source, giving two moves instead of a pass-through.
- G496 `g496-no-source-last-resort-names-goals-on-the-short-account`: when no account can cover a payment or plan gap, the short account carries a read-only `last_resort` naming the goals and set-asides it pays for (largest first, frees capped at the gap); no move or reserve changes.
- 8 `set-aside-in-a-pot-reserved-at-its-source`: an allocation filling a savings pot, its source learned from a
  same-day paired transfer; the unfilled 150 is reserved at the source in Left to spend, headroom and positions,
  the pot is never spendable.
- 9 Hide balances: a client preference (`PreferencesContext`, `wd_hide_balances`) with no server figure, so it is
  asserted in the frontend gate only. Scenarios with `expected.hide_balances: true` (scenario 7) have the gate
  render the Upcoming hero, the By account card and every account sheet from the snapshot, hidden and shown: hidden
  leaves no pound figure in text or aria labels, shown has them (payment lines are payment amounts and stay visible
  by the B55 policy).
- 10 `monzo-pot-with-no-transactions` (A175): a savings pot with a balance, last transaction count 0 and a sync stamp.
  Savings pool only, never spendable, the account sheet shows the empty-state copy with the bank data time line,
  and the switch is replaced by the static Savings are not counted line (frontend gate, rendered from the snapshot's
  account rows; backend asserts the serialised diagnostics and the pool).

- G500 `g500-dismissed-card-statement-payment` and `g500-edited-card-statement-payment-amount`: saved `upcoming_overrides` (fixture key `upcoming_overrides`, docs `{key, date, skip, new_date, new_amount}`, scope one) apply to the dated card statement payment, matched on its name key and original due date. Dismissed leaves 1,350; edited to 500 leaves 850.

Add a scenario whenever a money bug is fixed.

## Extra fixture keys (H142)

- 11 `g421-salary-account-payday-standing-orders-on-payday` and `g421-salary-account-standing-orders-day-before-salary`
  (G421): a salary account whose payday standing orders (1,600) exceed its balance (600). Dated on the payday itself
  they are next period's and nothing is short; dated the day before the salary they are a genuine shortfall that is
  never hidden, and the cover plan uses at most two sources (largest headroom first), leaving 900 short after cover.
  The detector side (`_payday_anchor`, `tests/test_g421_payday_standing_orders.py`) is what dates a two-point
  payday series on the payday instead of the 25th.
- `commitments` (goals) and `allocations` (set-asides) need an explicit `_id` (a generated id would change every
  run; the harness refuses a snapshot that contains one). Date fields (`created_at`, `effective_from`,
  `created_period_start`, `created_period_end`) are ISO strings, converted on seeding.
- `expected.pinned_wrong` (backend, required with known_gaps): the list of assertion keys pinned to a known-wrong value. It must name exactly the keys in `known_gaps`: a gap deleted without removing its pin, or a pin with no gap, fails the run, so deleting a gap can never silently turn the wrong figure into the plain expectation.
- `expected.known_gaps` (backend): `{"<assertion key>": {"correct": <value>, "reason": "..."}}`. The fixture's own
  expected value pins the CURRENT wrong behaviour exactly; `correct` is the hand-computed right value. Every run
  prints each gap (to stderr and as a `ScenarioKnownGap` warning, so `-p no:warnings` cannot hide it, and the frontend gate prints them too); the run FAILS when the
  actual figure equals `correct` (stale gap: delete it and set the expectation to the correct figure), when the
  pinned behaviour changes, or when a gap key matches no assertion. Keys: `left_to_spend`, `spendable_balance`,
  `<account id> spend_from | after_payments | low_point | headroom | plans_reserved | after_payments_and_plans | verdict`,
  `<account id> row <field>`, `cover moves_total`, `cover moves`, `payday_plan present | total | salary amount | dests | keeps | reasons`.
- `expected.spendable_balance`, `plans_reserved` (goals, from `/cashflow`), `allocations_reserved`, per account
  `headroom`, `plans_reserved`, `after_payments_and_plans`.
- `expected.payday_plan`: `total`, `salary_amount`, `dests` ({account: move}), `keeps` ({name: amount kept at the
  salary account}), `reasons` ({account: [[name, kind, amount]]}).
- `expected.not_spendable`: account ids that are in no pool (backend) and show no availability and no Spend from
  (frontend).
- `expected.account_rows`: per account `pool`, `cover_source_eligible` and the serialised transaction diagnostics.
- `expected.hide_balances`: run the masking check in the frontend gate (scenario 9).
- Invariants added for every scenario: a goal or set-aside pot is never a payday-plan destination, and the pooled
  spendable balance is exactly the counted current accounts.

## Order independence (H143)

The suite must pass whatever ran before it. The G374 review found it failing after `test_payday_plan_fixes.py` or
`test_g362_landed_income.py`: those tests patch `db_collections` and then call code that imports modules lazily, and a
module first imported at that moment binds the fake as its own `*_col` handle for the rest of the session. The fix is
at the source (the polluting test files pre-import those modules), and two guards contain a repeat:

- `_rebind_collections` fails fast, naming the module, if any app module holds a non-Motor `*_col` handle.
- `tests/test_scenarios_order.py` asserts the same at its position in the run.

No reversing or randomising plugin is installed (`pytest-randomly` and `pytest-reverse` are absent, and none is
added), and `scripts/session.sh` runs a single `pytest tests`, so the ordered run is a script, not a finish step:

```
backend/.venv/bin/python scripts/check_scenarios_order.py
```

It runs `test_g362_landed_income.py`, `test_payday_plan_fixes.py`, `test_scenarios.py` and `test_scenarios_order.py`
in that order against a disposable `wealth_test_*` database. Run it after touching any test that patches
`app.db.collections` or any collection handle.

G412: `card-bill-dated-statement`: a card with a statement closing day, a due day and a full Direct Debit. The closed statement (4 Sep to 3 Oct) is a 720 payment due on 28 Oct, before payday on 30 Oct, and the 200 spent after the close is not held, so Left to spend is 630 rather than the 430 the undated hold would give.

G412 review: `card-bill-dated-short-history` and `card-bill-dated-payer-unusable` pin that a dated full card whose bill cannot be estimated (history short of the statement start, or an unusable paying account) keeps the learned hold (1,150 Left to spend, hold 200) and a complete calculation status, never degraded.

G422: `g422-own-savings-standing-order-covered-from-another-account` (a salary account short for a 250 standing order into its own saver, 500 spare in another current account: one 210 cover move, amber, never a payment shortfall) and `g422-own-savings-standing-order-nothing-can-cover-it` (the same with nothing spare anywhere: no move, `savings_at_risk.no_cover`). Fixtures may assert `savings_at_risk` per account (`{"amount": n, "no_cover": bool}` or `null`). G438 (Kevin 2026-11-07): the savings at risk fact is gone from both G422 scenarios and from the two G426 ones; the order is an ordinary predicted payment, every cover figure is unchanged, and the G426 at risk counts rise (1 and 2) because a bill that bounces after the order is no longer discounted. The four G434 recognition scenarios were deleted with the recognition they pinned.

G426: `g426-own-savings-order-then-bill-bounces-one-combined-move` (the order first, then a bill that only bounces because of it: all of the 250 deficit is the savings part, one 260 move) and `g426-own-savings-order-with-payment-shortfall-one-combined-move` (two other bills short too: the payments alone are 150 short, the savings part is 300, one 460 move). The savings part is the walk deficit less the payment-only walk (the order left out).


G436 (Kevin 2026-11-07): `g436-healthy-account-keeps-its-own-figure-set-aside-with-no-source` is Kevin's production shape with invented figures (three current accounts, HSBC healthy with 116 after its payments, a 300 set-aside nothing pays for): each account shows its own 1,200, 375 and 116, and Left to spend is their sum less the 300 held on no account, 1,391 (G414 shared the 1,391 out in preference order and showed HSBC as 0). The G410, G421 (day before salary), G422 (no cover), G428, G434, goals, HSBC mid-window, payday-itself, NatWest, reconnected and standing-orders-funded scenarios were re-derived by hand: each carries a "G436" paragraph in its notes. Left to spend changed because money in counts on its date and transfers between counted accounts net to zero: g402 4,300 to 5,885 and payday-itself not posted 4,280 to 5,865 (the pinned G362 double credit now flows fully into the total), goals 2,845.52 to 4,915.52, reconnected (two sightings) 2,200 to 4,100, standing orders funded mid-period 300 to 2,470, NatWest 2,195.56 to 1,711.35 and reconnected (one sighting) 2,200 to 1,100 (money in that is not predicted counts nowhere); g421 day before salary, HSBC mid-window and payday-itself posted keep their pooled figures (800, 610, 2,865).

G475 (card repayment plans): `g475-card-plan-replaces-predicted-direct-debit`, `g475-card-plan-replaces-statement-estimate` and `g475-card-plan-payment-made-reduces-the-reserve` pin that a card with a plan is reserved once (the plan, planned minus paid this period) and that its learned direct debit and its statement estimate are not counted on top.
- G502 `g502-this-and-future-reanchors-month-end-series-shows-once`, `g502-dismissing-the-reanchored-row-hides-only-that-row`, `g502-old-override-saved-under-display-date-still-hides-the-row`: a predicted payment's identity is its raw predicted date (`occurrence_id`); "this and future" re-anchors the series (monthly keeps the new day of month), a series never shows twice, a dismissal removes only its own id, and overrides saved under an old display date still match the nearest occurrence within three days. Fixture `upcoming_overrides` docs may carry `scope`.
- G503 `g503-two-old-overrides-cannot-both-attach-to-one-row`, `g503-an-edit-landing-near-a-neighbour-never-hides-it`: an override saved under an old display date claims the occurrence it matches, so a second cannot attach to it; and no occurrence is ever dropped because another row was edited close to it (the edit route refuses such a save, a saved one keeps both rows).

## Persona grammar, invariants and reader goldens (G541)

`tests/persona_grammar.py` generates synthetic personas from a seeded grammar (nine personas, seven bank descriptor formats, nine event types, never copied rows); `tests/test_persona_invariants.py` runs each through the current engine with this harness and asserts six invariants (payment linked at most once, bill paid by one payment or still due, own moves net to zero, no genuine row merged, income excludes own moves and loan proceeds, card reserved once per period). Failures found on the current engine are pinned, not fixed (`KNOWN_FAILURES` or an xfail with the exact reason). Goldens for the six readers (Spend, Left to spend, statements, planned payments, predictions, looks paid) live in `tests/scenarios/personas/golden/`; regenerate with `PERSONA_WRITE=1` and review the diff. Default is nine cases (about 10 seconds); `PERSONA_SIZE=full` runs the 189-case sweep (about 2 minutes, invariants only). It touches no `*.json` in this directory, so the H140 harness and `check:scenarios` are unaffected.
