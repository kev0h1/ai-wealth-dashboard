# One payment link per transaction: design and migration plan

G530 follow-on, 10 December 2026. Read-only review of `origin/main` at `693554cf6` plus the `feature-G537` branch. Builds on Codex's `docs/engine/categorisation-review-2026-12.md` (b6e84df04): that paper proposed three fixes; this proposes the structure that makes them, and the next ten like them, unnecessary. Paths are relative to `backend/app/`.

## 1. Diagnosis

### 1.1 Every place that decides what a transaction is or pays

| # | Decision | Where | Decides by |
| --- | --- | --- | --- |
| 1 | First category at ingest | `services/finexer_sync.py:1496`; `rule_categorise_directed` `services/categorisation.py:282` | first regex in `MERCHANT_PATTERNS` (`:140`), credit-only list first (`:127`); unmatched credit defaults to Income |
| 2 | Duplicate row | `services/txn_dedupe.py:98` (`same_transaction`), ingest alias `finexer_sync.py:1716`, A207 count rule `:1333`, A208 recheck `:1380` | running balance, then bank id, then reference token; count rule only when a row has no balance |
| 3 | Structural re-categorisation | `apply_rules_bulk` `categorisation.py:1420`: Pass 0 FT (`:1436`), Pass 1 (`:1453`), 2.5 (`:1528`), 2.6 (`:1571`), 3 (`:1646`), 3.4 (`:1691`), 3.45 (`:1741`), 3.5 (`:1754`), 4 (`:1784`), reconcile (`:1872`) | nine passes, each writing `category` |
| 4 | Own-account pair | `own_account_transfers._same_amount_pairs` `:1074`, `reconcile_own_account_transfers` `:1504`, `own_transfer_judge.py`, `transfer_pruning.py` | counterparty, learned pair, same London day, model verdict; writes `own_transfer_match` and rewrites `category` |
| 5 | Card repayment, debit side | `card_repayment.card_repayment_issuer` `:119`, `debit_only_repayment` `:411`, `card_repayment_evidence` `:472` | PAN fragment, tail, issuer plus filler, DD code; four stamps (`own_transfer_match.card_repayment`, `card_repayment_rule`, `card_repayment_evidence`, `card_repayment_taught`) |
| 6 | Card repayment, Spend side | `spending.find_card_repayment_ids` `:531` | Debt debits only; the four stamps, else closest card credit within 2p and five days, else text matches a card |
| 7 | Flow (spend, refund, income, moved) | `spending.classify_flow` `:138` over `categories.BUILTIN_CATEGORY_KINDS` `:106` | category kind, then own move, then card repayment flag |
| 8 | Recurring series identity | `own_account_transfers.series_key` `:277` (stamp key, PAN tail key, base key) over `categorisation.series_key` `:612`; income uses `income_payer.payer_key` `:113` | merchant name or 35 chars of date-stripped text |
| 9 | Recurring acceptance | `analytics._detect_recurring` `:910`, `_amount_clusters` `:478`, `_split_by_dominant_amount` `:528`, trusted tier `:1036`, `DEFAULT_RECURRING_CATEGORIES` `:605`, `recurring_judge` veto | two occurrences if the category is trusted, else three and regular |
| 10 | Bill occurrence closed by a debit | `_match_observed` `analytics.py:4685`, `_match_orphan_observed` `:4705`, `_match_pending_observed` `:4753`, `_match_income_landed` `:4780` | series key, same account, 15 percent or GBP 2, six-day lookback |
| 11 | Statement bill paid | `card_statements.estimate_statement` `:257`: match rule `:80`, G536 ambiguity branch `:318` to `:370`, pair sum `:470`, lone credit `:500` | rule text, series key forms, unique pairs, one post-close credit |
| 12 | Planned one-off settled | `planned.settle_planned_expenses` `:78`, `_card_repayment_destination` `:37` | 10 percent or GBP 2, creation-day floor, card by stamp or counterparty; non-card plans skip Transfer |
| 13 | Which card a bill pays | `card_attribution.attribute_card_bills`, `replace_learned_by_oneoffs`; G508 rules 1 to 4 at `analytics.py:5236` to `:5310`; `card_repayment_plans.replace_planned_card_bills` | payee name resolves to one card; amount feasibility |
| 14 | Paid but no row stored | `looks_paid.apply_looks_paid` `:228` | unexplained balance drop, 72 hours |
| 15 | Paid but wording changed | G537 `services/payment_check.py` (branch) | tiers 1 and 2 deterministic, tier 3 Haiku over up to five candidates |
| 16 | Income | ingest default, `classify_ft` `:557`, `select_income_evidence` `income_evidence.py:87`, `NOT_INCOME_CREDIT_CATEGORIES` | the Income category, minus Transfer and Loan proceeds |
| 17 | Card balance | `finexer_sync.resolve_card_balance` `:1845` | limit minus available, interim debit, documented-provider interim, else first actual item |

### 1.2 How they overlap

One bank row carries up to seven identity fields (`category`, `custom_category`, `own_transfer_match`, `card_repayment_rule`, `card_repayment_evidence`, `card_repayment_taught`, `duplicate_of`) and is referenced from `planned_expenses.matched_txn_id`, card `payment_match` rules, `payment_checks`, `confirmed_transfer_pairs` and `own_transfer_judgements`. Rows 6, 10, 11, 12, 14 and 15 each re-match payments at read time with their own tolerance (2p and five days; 15 percent and six days; 10 percent; 1, 15 or 25 percent). One debit can satisfy a bill, a statement and a plan at once, and a bill can stay due while its payment sits under a different key.

### 1.3 General failure classes (Kevin's rows are samples)

1. Label used as a gate. `settle_planned_expenses` skips Transfer; `find_card_repayment_ids` needs Debt; Pass 1 needs Income; recurring acceptance trusts eleven category names; income is whatever is labelled Income. One early regex (`_AMEX_DDR` to Transfer at `:138`, ahead of the Debt rule) removes a payment from three later matchers; any bank wording the list files as Transfer gives the same double deduction.
2. Three identities for one series. A stamped row keys per card, an unstamped row per PAN tail, a pending row per base text. Any re-pull that leaves one copy unstamped splits the series (G536 patched the statement reader, not the cause). Any bank that prints the issuer alone merges every card of that issuer.
3. Many writers of `category`, no owner. Ingest, nine bulk passes, reconcile, judge, cache re-stamp, provider re-pull and the user; order of arrival decides, which is why one lender's debits read Bills, Transfer, Transfer, Bills.
4. Read-time matching with per-reader tolerances. A payment can be used twice or by nobody; a verdict changes between screens.
5. Text blending and splitting. Date-stripped keys blend different payments (a subscription with one-off games, five services under one key); stamps split identical payments (stamped against unstamped); two unrelated GBP 11 payments sharing a reference can be merged by `same_transaction` rule 3 when both lack a balance and bank id.
6. Credit defaults to Income at ingest and Pass 3; own moves with no visible counterpart, loan drawdowns and unrecognised refunds land there, and income detection, money shape, cashflow and savings surplus read the label.
7. Duplicates decided before the evidence arrives. A208 now rechecks, but the dedupe rules still disagree with the "same (date, amount, account)" signature in `_detect_recurring` (`:951`).
8. Provider shape trusted per issuer: `_INTERIM_OWED_PROVIDERS` believes five providers' interim balance; every other card takes a fallback.

## 2. The simple model

### 2.1 One record

Every stored transaction gets exactly one `payment_link`, written at sync by one module (`services/payment_link.py`) and read by every consumer. Shape:

```
payment_link: {
  kind: duplicate | own_move | card_repayment | loan_proceeds | refund |
        income | obligation | spend | unresolved,
  target: {account_id | card_account_id | obligation_id | duplicate_of | null},
  evidence: [short machine codes, e.g. "counterparty_sort_account", "pan_tail",
             "obligation_rule", "same_day_pair", "user_answer"],
  confidence: decided | likely | asked,
  source: bank | rule | learned | model | user,
  version: int, decided_at: datetime
}
```

`kind` is the whole answer to "what is this payment". `category` stays as the user's spend vocabulary: a label for charts and sentences, never a filter. `classify_flow` becomes a function of `kind` (own_move, card_repayment, loan_proceeds, duplicate are movement; income is income; refund is negative spend; obligation, spend and unresolved count as spend).

### 2.2 Obligations

A bill occurrence, a planned one-off, a statement bill and a card plan instalment are all one thing: an obligation `{id, kind, account_id, card_account_id?, amount, due, tolerance_class}` with a stable id. One allocator assigns payments to obligations once per sync: each payment to at most one obligation, each obligation to at most one payment, nearest due date first, with a single tolerance table (exact; within 1 percent; within 15 percent for a predicted bill; within 25 percent for a statement estimate). This replaces `_match_observed`, `_match_orphan_observed`, `_match_pending_observed`, `settle_planned_expenses`' matcher, `estimate_statement`'s rule hits, pair sums and lone-credit rule, and the G537 tiers 1 and 2. A G508 rule stays as the obligation generator: for one card and period exactly one obligation exists (plan, else statement, else attributed one-off, else prediction).

### 2.3 Precedence, stated once

Top to bottom; the first that fires decides, and lower steps never run for that row.

0. Duplicate. Same account, day, amount and direction, and equal running balance, or equal bank id, or a shared reference token when neither row has balance or id. Differing balances are never duplicates. Re-run when a row gains a balance or id (A208).
1. User answer. Any form the product already collects: correction, resolve-movement, confirm pair, "Not this one", undo. Source `user` outranks everything and is never rewritten.
2. Structured counterparty. The bank supplied a sort code and account number that match another account on file: own_move, decided. Receiving account type labels the legs (Savings, Debt, Transfer) as today's Pass 2.6, label only.
3. Card repayment. The G381 decision order unchanged (PAN fragment, tail, issuer plus filler, DD code, same bank, account type route). Result is `card_repayment` with `card_account_id` when identified, or the issuer only when recognised but not identified. Two cards from one issuer with no tail: recognised, not identified, never nothing.
4. Learned pair or series. A confirmed or model-judged description pair matches on any date, one to one, nearest first.
5. Loan proceeds. Credit whose counterparty or narrative names a lender the user holds a loan account with, with the word loan, or a credit that is the exact opening balance of a loan account connected within seven days. Decided only with a linked loan; otherwise `unresolved`, asked (Codex's "Income to check").
6. Obligation allocation (2.2). Debits from the obligation's account, settled rows only.
7. Same-amount, same-day pair on two accounts on file with no evidence: `own_move`, confidence `asked`. The transfers review asks; Spend leaves it out as today; the money engine never treats it as own money until answered.
8. Default by direction: credit is `income` (likely), debit is `spend` or `refund` by its label kind.

### 2.4 What stays deterministic, where AI is allowed

Everything in 2.3 is deterministic. Models are allowed in exactly two places, both choosing among deterministic candidates, both cached by candidate-set hash, both in the worker:

- The own-transfer judge (G442), for step 7 pairs with no verdict.
- The payment check (G537 tier 3), for an obligation with no step 6 match and up to five candidates.

The recurring judge keeps its veto (it never creates a link). The vendor ladder labels spend only. `llm_name_check` (`categorisation.py:2137`) has no caller and goes.

## 3. Generality

### 3.1 Why each rule holds for any UK user and bank

- Duplicate (step 0) uses bank fields first and text last; two genuine payments sharing a reference are safe because a reference match needs the absence of both balance and id, and A208 reruns when either arrives. A missing running balance degrades to the id rule, never to text alone.
- Counterparty (step 2) is a bank fact, not a name; where the bank does not expose it nothing is claimed. Joint accounts work because the test is "an account on file".
- Card repayment (step 3) keys on the card account on file, not the narrative's brand. Two cards from one issuer are recognised but unidentified unless a tail prints; partial payments and overpayments are allocated by tolerance class.
- Obligation allocation (step 6) is account-scoped, so a salary split across two accounts, or two same-size payments to different payees, never cross.
- Refunds (step 8) stay signed against the label and are excluded from every allocator by direction.
- Pending to booked: a pending row carries `confidence: likely`; the booked row inherits the link through the A183 handover; a pending row is a candidate only when no settled one fits.

### 3.2 Hardcodes and Kevin-shaped heuristics found

| Where | What | Remove by |
| --- | --- | --- |
| `categorisation.py:234` `_LOAN_DRAWDOWN_FORM` | `BARCLAYS? LOAN` only | step 5: lender taken from the user's linked loan accounts, no product list |
| `categorisation.py:138,150,152` | `_AMEX_DDR` to Transfer; `\bmarcus\b` to Transfer; `nw world mastercar` to Debt | delete; step 3 covers repayments by card on file, and `WORDING_NEVER_OWN_MONEY` already makes the Marcus rule dead |
| `categorisation.py:107` `_G403_CARD_REPAYMENT` | Amex and B/CARD forms for an unheld card | keep only as "recognised, unidentified" evidence, generated from `CARD_ISSUERS` |
| `card_issuers.py` | five issuers (Kevin's) | make it data: seed a UK issuer list (Lloyds, Halifax, MBNA, Capital One, Tesco, Virgin, Santander, Nationwide and the rest) and add each user's card provider codes from their own card accounts |
| `finexer_sync.py:1843` `_INTERIM_OWED_PROVIDERS` | NatWest group and Barclaycard | per-account learned route: the balance item that reconciles to booked movements since the last read, recorded on the account |
| `analytics.py:605` `DEFAULT_RECURRING_CATEGORIES`, two-occurrence trusted tier | tuned on the 2026-08-27 standing-order cliff | retire with the trust grid (ENGINE.md): acceptance by cadence and amount over full history; a linked own move needs two occurrences because its evidence is a link, not a label |
| `card_statements.py:343` G536 | "a full 5-digit tail such as 32000" | gone once series identity is one key (step 3 result) |
| `analytics.py:1150` retry loop, `penny_chips.py:98` | PlayStation and Squarespace shaped | G509's dominant-amount split covers the first; the second is display only |
| G537 tests | Kevin's 10 Dec BA and 9 Dec Corporate rows | keep as two of many personas in section 4 |

## 4. Test strategy that is not Kevin-shaped

Extend the H140 suite (`tests/scenarios/`, 83 fixtures) with personas generated from a small grammar, never copied rows:

- Personas: one current account, no cards; two current accounts and one card; joint account plus two cards from one issuer; student loan drawdown and SLC repayments; self-employed with a business account; two cards and a plan on one; pot-heavy user; salary split across two accounts; EUR card beside GBP accounts.
- Descriptor formats: trailing channel codes and dates; "FROM A/C" with sort code and number; pot suffixes with no running balance; bank codes only; counterparty fields with no narrative; Amex PAN forms; a feed that prints the issuer alone.
- Events: re-pull under new ids; back-filled balance and id; pending then booked; bounced DD and retry; partial payment, overpayment, refund after close; two unrelated payments of GBP 11 sharing a reference on the same day.

Property invariants, asserted over every fixture and every combination the grammar produces:

1. A payment is linked at most once (one `payment_link`, one `target`).
2. An obligation is either paid by exactly one linked payment or still due; never both, never two.
3. Money moved between accounts on file nets to zero in Spend, Out, income and Left to spend.
4. No genuine transaction is ever merged: any two rows with differing running balances are distinct.
5. A credit is income only with `kind: income`; loan proceeds and own moves add nothing to period income, take-home, salary candidates or savings surplus.
6. Card purchases count once: for any card, Out equals purchases and repayments add zero.
7. Removing the `category` field from a fixture changes no money figure (category is a label).
8. Re-running sync on the same rows changes no link whose source is `user`.

Each consumer is proven by goldens: capture today's output (Spend Out, upcoming bills, statement status, planned status, income list, Left to spend) on the full fixture set, run the new reader in shadow and diff; every difference must be zero or an invariant violation in the old output, listed by fixture.

## 5. Migration in small steps

G363's shape: no behaviour change first, goldens, then one consumer at a time.

| Step | Scope | Risk | Retires |
| --- | --- | --- | --- |
| 1 | Write `payment_link` at sync in shadow from today's stamps and categories (`payment_link.py`), no reader. Report counts of kind per user, `unresolved` list, and disagreements between the stamps. | none | nothing yet |
| 2 | Persona grammar and invariants in H140 (section 4); goldens for the six consumers. | none | nothing |
| 3 | Dedupe as step 0: one rule set, re-run on field arrival, invariant 4 in the suite. | low | the `_detect_recurring` signature dedupe |
| 4 | One series identity: `series_key` reads `payment_link.target` for card repayments and own moves; base text only for spend. | medium (keys change; carry a saved-key alias as `IssuerFallbackSet` does today) | the PAN-tail key, `series_key_forms`, the G536 branch |
| 5 | Switch `classify_flow` to read the link. Spend, Out, money shape, cashflow, income evidence read `kind`. | medium | `find_card_repayment_ids`, `NOT_INCOME_CREDIT_CATEGORIES`, `_AMEX_DDR`, the Marcus and NW Mastercard rules |
| 6 | Obligation registry and one allocator at sync; readers only read. | high (touches Upcoming, Left to spend, statements, plans) | `_match_observed` family, `settle_planned_expenses` matcher, statement rule hits and pair sums, G537 tiers 1 and 2 |
| 7 | Retire the trusted-category tier; acceptance by evidence and cadence only. | medium | `DEFAULT_RECURRING_CATEGORIES`, the recurring_categories preference |
| 8 | Issuer table to data, learned card balance route, unresolved credit ask. | low | `_INTERIM_OWED_PROVIDERS`, `_LOAN_DRAWDOWN_FORM` |

Tickets: G538 (reconciliation, see section 7), G540 (shadow link, step 1), G541 (personas and goldens, step 2), A209 (dedupe consolidation, step 3). Steps 4 to 8 have no ticket and are not scheduled (decision 6). G542 records Kevin's decisions and adds the /ops/health shadow summary.

In-flight items: G529 (done) is subsumed by step 6. A208 (done) is already step 3 and stays. G536 (done) becomes unnecessary at step 4; nothing to undo now. G537 (in review) fits: tier 3, its cache, cap, "Not this one" and the `also` learning survive as the one AI place for obligations; tiers 1 and 2 fold into the step 6 allocator, so merge it now rather than block it.

## 6. Decisions

Status as of 12 December 2026. Kevin has decided 1, 2 and 6. Decisions 3, 4 and 5 are DEFERRED with migration steps 6 to 8 (see section 5): they are not open questions to answer now, they are parked until an engine item is named.

### 6.1 Decided by Kevin

**Decision 1: DECIDED, yes (Kevin, 2026-12-10).** `category` stops being a filter anywhere in the money engine. The payment link is the only gate for what a transaction is and what it pays. Category remains a label only: a word the engine uses to speak a verdict ("Padel is running above usual"), never an input to a figure. This makes step 5 possible.

**Decision 2: DECIDED, no change (Kevin, 2026-12-12).** An unexplained credit stays in Left to spend, because the figure is cash-led (G16), and the default Income label is accepted. If income figures prove noisy, a "Check this" income prompt may be added later through the G538 reconciliation layer.

**Decision 6: DECIDED (Kevin, 2026-12-12).** Steps 1 to 3 are done (G540 shadow link, G541 personas and goldens, A209 dedupe consolidation) and G538 is the safety net. Steps 4 to 8 are not scheduled. They run only as one named engine item if the shadow `payment_link` report shows a material disagreement rate with the live logic, never on a date. The report is the summary line on /ops/health (G542) and the owner report at `/ops/inspect/payment_link_report`.

**MVP verdict.** The MVP stands. Every production failure found so far has a shipped fix, the Left to spend hero fails closed, and a wrong match surfaces as "Check this" rather than a wrong figure. The remaining failure classes (3, 4, 6 and 8 in section 1.3) are structural debt, watched through the shadow report rather than fixed on a schedule. Making these changes now would be a large risk for a gain nobody has yet measured.

### 6.2 Deferred with steps 6 to 8

Each keeps the planner's recommendation as a note for whoever picks up the named engine item. None is decided and nothing may be built on it.

3. **DEFERRED.** Two cards from one issuer and a payment that names neither: reserve against both (over-reserve), or neither?
   - Recommendation (not decided): reserve both.
4. **DEFERRED.** Should the recurring trusted tier go (step 7), accepting that a brand-new monthly standing order waits for its third occurrence unless it is a linked own move?
   - Recommendation (not decided): drop the trusted tier.
5. **DEFERRED.** Should the user's own card list define the issuer table (any card account on file is an issuer), rather than a maintained list?
   - Recommendation (not decided): yes, any held card is an issuer.

## 7. Transfer, Debt, Savings, Income are facts, not categories

Following decision 1, these four are not categories. They are facts about a payment, and the payment link records them: an own move between the user's accounts, a card repayment, money going into savings, and income. The Spend labels "Transfer", "Debt", "Savings" and "Income" are derived from the link for display. No rule writes them and no user types them. A user who disagrees corrects the link (the Two Inputs Rule: naming and correcting), not a category field, and the label follows. The ordinary spend vocabulary (Groceries, Eating Out and the rest) stays as labels on spending, as before.

## 8. The "human eyes" reconciliation layer (G538)

Deterministic rules decide most payments, but some links only a human reading the rows would spot: a repayment whose narrative is mangled, a credit that is plainly a refund of a named debit, a pair the rules cannot join. G538 adds a reconciliation pass that reads the unresolved rows the way a person would, and proposes links.

The rule for what a proposal may do:

- **A match changes figures automatically ONLY when amount, date and account all verify** against the rows concerned. Verification is deterministic code, not the model's say-so.
- **A plausible match that does not fully verify becomes a "Check this" prompt.** It changes no figure until the user answers. The user's answer is then a correction in the usual sense and is learned.
- A model verdict alone never moves a figure, and nothing here sends more than the fields the own-transfer judge already sends.

Tracked as G538.
