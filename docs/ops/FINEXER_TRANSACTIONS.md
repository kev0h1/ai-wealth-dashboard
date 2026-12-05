# Finexer transactions: missing pot history and balance-only movements (A175)

Status as of 2026-10-29. Code and public documentation only. Nothing here was
read from production: Railway logs and Atlas are Kevin's to check.

## What was reported

The same Monzo pot (Saving Challenge 2026, balance £1,656.98) shows its daily
transfers in on UAT, which uses TrueLayer, and shows "No transactions" in
production, which uses Finexer. Kevin also saw balances on other production
accounts drop with no matching transactions.

## Findings and sources

Monzo Open Banking documentation, https://docs.monzo.com/open-banking, read
2026-10-29:

- Pots are returned as accounts, with their transactions on the pot itself, for
  UK accounts only when the AISP sends the header
  `X-Open-Banking-Pots-As-Accounts: true`, and for all requests from
  23 November 2026.
- Otherwise pots come from the separate `/aisp/pots` endpoint, which carries
  name, balance, goal and lock status but no transactions.

This is consistent with production: Finexer lists the pot with its balance and
returns no history. UAT via TrueLayer shows the pot's daily history, so
TrueLayer reads pots as accounts by whichever means; how it does so is not
sourced.

Finexer's own API documentation sits behind the dashboard login, so it was not
read. Anything about their refresh cadence, on-demand refresh, pending support
or consent scopes is unconfirmed.

## Hypothesis

Finexer most likely reads Monzo's Pots endpoint today. If so, pot transaction
history should arrive by itself from 23 November 2026, or earlier if Finexer
starts sending the header. This is a hypothesis until Finexer confirms it.

## Our sync behaviour

`backend/app/services/finexer_sync.py`, per account:

1. Upserts the account document (name, type, subtype, balance, updated_at).
2. Walks `GET /bank_accounts/{id}/transactions` following `paging.next`, with no
   date filter, so it always reads the full history the provider will give.
3. A non-200 sets `fetch_failed` and logs a warning ("Finexer transactions
   failed for ..."). A 200 with an empty `data` list used to log nothing.
4. `_upsert_finexer_walk` skips only rows without an id and routes `pending`
   rows to the pending collection. Nothing else is dropped, so a pot with no
   history is the provider returning no rows, not our sync discarding them.

## Diagnostics added by A175

Reading logs after release (A190): the Finexer INFO lines (card sign line, field counts, first-sync shape lines) now print in Railway for the `app.services.finexer_*`, `app.routers.webhooks` and `app.services.account_refresh` loggers; grep one sync for those logger names.

Written on the account document after each walk:

- `transactions_synced_at`: UTC time of the last successful walk.
- `transactions_last_count`: rows the bank returned in that walk, pending
  included.
- `transactions_fetch_failed_at`: set only when the walk failed. A failure
  leaves the two success fields as they were.

A successful walk that returns zero rows for an account with a non-zero balance
also logs one info line naming the account class (for example `savings`),
never the holder.

Where they show:

- `GET /accounts` returns `transactions_synced_at` (ISO) and
  `transactions_last_count` (integer or null) on connected account rows.
- The account sheet, for a connected account with `transactions_last_count`
  equal to 0 and no transactions, says "No transactions have arrived from this
  bank connection yet. The balance still updates." with a second line such as
  "Bank data updated 2 hours ago" (or "Bank data updated 29 Oct" once a week
  old). Older rows without the fields keep the plain "No transactions".
- TrueLayer is left alone: its sync is incremental with a date window, so a
  zero-row pull is normal there and would not mean the same thing.

## Savings pots and Left to spend

An account whose subtype contains "saving" is in the savings pool and is never
spendable (`analytics._account_pool_kind`). The flag does still matter for a
savings account: `_account_pool_kind` returns None when
`include_in_safe_to_spend` is false, so the account then drops out of the
savings pool and out of transfer and source detection, which set-aside and goal
source detection rely on. That is exactly why the build never changes the flag
for pots. The account sheet shows "Savings are not counted in Left to spend."
in place of the switch, unless the flag is already false, in which case the
switch stays so it can be turned back on.

## Checks for Kevin in production

1. Does the Monzo current account show the daily pot transfers out? If so,
   challenge tracking (G357) can follow those outgoing transfers from there.
2. Railway logs for `Finexer transactions failed for` lines, and, after this
   ships, the info line `Finexer returned no transactions for a savings
   account`.
3. For the other accounts whose balance dropped: do the matching transactions
   appear later (lag) or never (dropped)? The "Bank data updated" time on a
   fresh sync tells you how old the walk was.

## Questions to send Finexer

1. Yes or no: do you send `X-Open-Banking-Pots-As-Accounts: true` to Monzo
   today?
2. Yes or no: will pot transactions be returned from 23 November 2026 without
   any change on our side?
3. Yes or no: is transaction data served from a cache? If yes, what is the
   refresh interval?
4. Yes or no: can a client request a refresh for a consent?
5. Yes or no: are pending transactions returned?
6. Yes or no: is an extra consent scope needed for pots?

## A176 assumptions to confirm against the Finexer dashboard reference

The API reference is behind the dashboard login, and the discovery GET on
`/bank_accounts/{id}/sync` with the key available on the UAT host returned 401,
so none of these has been seen in a live response. Everything in A176 is built
from Kevin's reading of the reference on 2026-10-31. Confirm each in one pass:

1. Sync object field names (`status`, `synced_from`, `synced_to`,
   `auto_sync_interval`) and the status values `idle` and `running`.
2. Auto sync setter: sent as POST `/bank_accounts/{id}/sync` with the form field
   `auto_sync_interval`. The real verb and body are unknown. The code reads the
   response: an echoed `auto_sync_interval` records `bank_auto_sync_hours` (never
   on a bare 2xx), and a sync object (`status` idle or running) means the POST
   also triggered a sync, so the manual trigger is skipped for that account.
   **A185 (2 Nov 2026):** the setter no longer runs only on a consent's first
   sync. Every sync pass, including the 4-hourly reconcile cron (the only way
   accounts connected before A176 ever get it), sends it once for any account
   with neither `bank_auto_sync_hours` nor `bank_auto_sync_refused_at`, subject
   to the stored 60-minute rule (a skip inside the hour logs at debug only). The
   cron still never POSTs the manual trigger. If Finexer refuses the setter, the
   first production pass logs one WARNING per process from
   `app.services.finexer_sync`: "Finexer refused the auto_sync_interval request
   (HTTP <status>); the verb or body is an unconfirmed assumption. Continuing
   without it.", and each refused account gets `bank_auto_sync_refused_at` (so it
   is not retried). That line, or a run of accounts with the stamp and no
   `bank_auto_sync_hours`, settles this assumption as wrong and needs Finexer's
   answer. Accounts that gain `bank_auto_sync_hours` after the pass settle it as
   right.
   A response that does not echo the interval is stamped with
   `bank_auto_sync_requested_at` and not retried for 24 hours. A user tap on a
   later sync sends the manual trigger first and leaves the setter to the next
   cron pass after the hour; setter-first stays on the initial sync. `backend/scripts/finexer_backfill_auto_sync.py` selects the same
   accounts and can be run first (dry run, then `--apply --limit 1`).
3. Whether the setter POST counts towards the one-call-per-account-per-60-minutes
   limit. The code assumes it may.
4. A 429 on a POST means the hourly limit. The next request time comes from
   `Retry-After`, or 60 minutes when absent.
5. GET `/bank_accounts/{id}/sync` has no documented hourly limit. It is read once
   per account after every sync, in every path, so `bank_synced_to` follows the
   bank's own freshness.
6. `status=pending` on the transactions endpoint returns only pending rows. Rows
   with an explicit booked status are dropped, and more than 200 pending rows for
   one account is treated as the filter being ignored.
7. The transactions event filter parameter name (`event`) and the account id path
   in the `bank_account.synced` payload (`data.object.id`). Off by default.
8. Whether Finexer's own automatic syncs count against the PSD2 four-a-day
   unattended limit (the default interval is 6 hours).
9. The backfill script (`backend/scripts/finexer_backfill_auto_sync.py`): dry run,
   then `--apply --limit 1`, and check the response before the rest.
10. Whether the sync object is wrapped in a `data` envelope. The parser accepts
    both shapes.
11. That pending rows share the booked id shape (the same `id` field), so a
    pending row and its settled twin can be told apart by id and the replace step
    supersedes it cleanly.
12. Whether "Bank data from {time}" should appear beyond the empty state of the
    account sheet. It shows there only today; the account row header was left
    alone as a design decision for Kevin.
13. The 12-hour stale alert threshold on /ops/health, and whether paused or
    free-tier (Statements) consents should be excluded from it. Today every
    authorised consent counts.

## Coverage map and balance-only accounts (A186)

`backend/app/services/finexer_coverage.py` holds a static map of provider code to
the account kinds Finexer shares (current, savings, card). It was captured on
2026-11-02 from the Supported banking institutions page on finexer.com and is
advisory only: it decides whether we send bank sync requests and what the account
sheet says when nothing arrives, and it never drops rows. Any transaction that
does come back for a balance-only account is stored as normal.

An account is balance-only when its provider is in the map and does not share the
account's kind, or when a Monzo, Revolut or Starling account has no sort code and
no account number (a pot, vault or space). Unknown providers and unrecognised
account classes are never balance-only.

During a sync, balance-only accounts skip the auto sync setter and every manual
bank sync request (nothing is stamped for sync), still have their balance fetched
and transactions walked, and get `balance_only` and `balance_only_reason` on the
account doc, cleared to false on the next pass if the map changes. `GET /accounts`
returns both fields, the account sheet shows the reason followed by "The balance
still updates.", and `/ops/health` leaves these accounts out of the stale alert
and `consents_without_bank_data`.

Pot subtype rule (A188): Finexer was observed sending most Monzo pots as class current (one account, 2026-11-02; not a guarantee), and the
payday plan gives every non-savings destination bills plus typical spend plus the
buffer, so each pot was asked for the buffer. `is_pot_account` (the same rule as
the pot branch of `is_balance_only`) now drives the sync: a pot whose class maps
to current or savings is stored as type bank, subtype SAVINGS. That one stored
subtype makes `is_savings_account` (the plan), the Left to spend pool classifier
and the cover-plan ranking agree that a pot is savings. Cards, loans and debt,
and accounts Finexer tags as business, are never overridden. The subtype is
written on every sync, so existing pots correct themselves on their next pass,
with no backfill. `include_in_safe_to_spend` is not touched for pots. A class-current pot's balance now leaves the spendable pool (it no longer counts in Left to spend, matching class-savings pots), and transfers into it refine to Savings.

To check whether Finexer already exposes account type support: on a forced
provider refresh the API logs one INFO line, `Finexer GET /providers item keys:
[...]`, listing the key names (never values) of the first provider item. If a
field for supported account types appears, prefer it over the static map.

## A187 timezone assumption for Finexer timestamps

Evidence (production, 2 Nov 2026): every account refreshed at 06:25 to 06:26 UTC carried `bank_synced_to` exactly one hour after `bank_sync_requested_at`. Finexer appears to send `synced_from` and `synced_to` without a zone offset, on a Europe/London clock.

Assumption, held in one helper (`parse_finexer_timestamp` in `services/finexer_sync.py`): a naive Finexer timestamp is London local time and is converted to UTC (BST in summer, GMT in winter); a trailing Z or an explicit offset is honoured as given. It is used for `synced_from`, `synced_to`, consent `expiry_date` and consent `renewed_at`. Our own stamps (`authed_at`, `bank_sync_requested_at`, `reconfirmed_at`) stay UTC. Transaction dates and event `created` still use `_parse_iso_utc` (no evidence for them).

Log lines to read on the first production pass after release (each appears once per process, so look after a restart):
- `Finexer synced_to timestamp shape: <z|offset|naive> len=<n>` at INFO, shape only, never the value. `naive len=19` confirms the offset-less form.
- `Finexer synced_to parsed more than 5 minutes after our request stamp (shape: ...); stored anyway` at WARNING. If it appears after the fix, the London interpretation is wrong for that account; the data is still stored.

## Bank code, status and bank transaction id (A194)

Seen on a raw Finexer transaction for an HSBC Advance account on 2026-11-08: top-level `id`, `object`, `timestamp`, `amount` (signed), `currency` (lowercase), `type`, `reference`, `description`, `category`, `category_group`, `balance`, `merchant`, `status` (booked) and a `metadata` object holding `bank_code`, `mutability` and `id`. The Barclays payload carried no `metadata` at all, so every field below is optional and absent means absent. No `party_name`, `party_sort_code` or `party_number` appeared on the HSBC row.

Stored on the transaction row by `finexer_sync._txn_fields`, on insert and on every re-sync (the upsert `$set`s them whenever the payload carries them, so an older row is filled in, and a payload without them writes nothing and never blanks an existing value):

- `bank_code`: `metadata.bank_code`, upper-cased, for example `DD`.
- `bank_txn_id`: `metadata.id`, the bank's own identifier. Read from `metadata` only, never the top-level `id`, which is Finexer's.
- `status`: the top-level `status` (`booked` or `pending`), lower-cased. Pending rows go to the pending collection as before (see `pending_transactions.py`); only settled rows are written to `transactions`, so the stored status is in practice `booked`. Storing it changes no pending behaviour.

`bank_code` and `status` are returned by the transactions list endpoints (`bank_code`, `status` on the `Transaction` model) for the transaction sheet. `bank_txn_id` is stored only. The per-provider field-count log line gains `with_bank_code=N` (counts only, never values).

Code meanings (UK Open Banking `ProprietaryBankTransactionCode` as passed through by the bank; the set is the bank's own, not Finexer's):

| Code | Meaning |
| --- | --- |
| DD | Direct debit |
| CR | Credit (money in) |
| BP | Bill payment |
| FP | Faster payment |
| STO | Standing order |
| FT | Funds transfer |

Other banks may differ: a bank may use other codes (for example `CHG` for a charge, `INT` for interest, `ATM`, `POS` or `DEB` for card spend), different spellings, or send none. Treat an unknown or absent code as "no information" and fall back to the existing behaviour; never treat a code as proof on its own. Phase 2 of A194 uses the code to lead classification (DD is never an own transfer; BP, FP, STO and FT make a row an own-transfer candidate only, with the G438 and G440 name, pair and timing rules still deciding).

## Re-issued transaction ids and duplicate clean-up (A204)

Finexer can re-fetch an account's history under new transaction ids (a re-pull
around 25-26 Nov 2026 doubled 30 Oct to 24 Nov). The rule lives in
`backend/app/services/txn_dedupe.py` and is shared by ingest and the clean-up.

- Same local account only. Match 1: `bank_txn_id` equal, at any date, across
  consents and re-pulls. Match 2 (fallback): same calendar day, same amount,
  same `transaction_type` and a shared long payment reference (16+ letters or
  digits with at least two of each kind, from the description or Finexer
  `reference`; the copy must be a later fetch than the kept row and each kept
  row is claimed by one copy only). A
  row with no such reference is never fallback-matched, and two rows with
  different `bank_txn_id`s are always distinct. Pending rows are never matched.
- The oldest row (earliest `first_seen`) is kept with its categories and edits.
  At ingest a match inserts nothing and adds the new id to the kept row's
  `finexer_aliases`. The clean-up marks the newer row `duplicate_of: <kept _id>`
  (with `duplicate_reason`, `duplicate_marked_at`). Nothing is ever deleted.
- Read side: `transactions_col` (`app/db/scoped.py`, `DedupedTransactionsCollection`)
  adds `duplicate_of $exists false` to every `find`, `find_one`, `count_documents`,
  `distinct` and `aggregate`, so every reader (spend verdict, income rows, money
  shape, overspending, Upcoming, Left to spend, MCP) skips marked rows. Writes are
  untouched. `include_duplicates()` opts a read back in (ops inspect, the script).
- `/ops/inspect/recent_transactions` now returns `bank_txn_id`, `bank_code`,
  `first_seen`, `duplicate_of` and `connection_id` (the account's bank link), all
  masked to their last 4 characters by the H164 rules, includes marked rows, and
  filters `from_date` / `to_date` as datetimes (`to_date` covers its whole day).

### Running the clean-up (Kevin)

`backend/scripts/a204_mark_duplicate_transactions.py`. Dry run first, on UAT
then production, from `backend/` with that environment's `MONGO_URI`; `MONGO_DB`
must be set explicitly or the script refuses to run:

```
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py            # dry run
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --user-id <uid>   # one user
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --report /tmp/a204.json
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --apply
```

The dry run prints counts and masked id pairs only (no amounts or descriptions)
and writes nothing; `--report` saves the full pairs. Check the counts against
`/ops/inspect/recent_transactions` before `--apply`. A second run finds nothing
new. `--apply` marks rows and invalidates the user's cashflow caches. To undo a
mark, unset `duplicate_of` on that row.

## A207: duplicates decided by the bank's running balance first

A204's id and reference matches found only 1 of about 7 known pairs on
production (no row carries `bank_txn_id`). A207 puts the bank's own figure
first. Inside one local account, same calendar day, same amount, same
direction:

1. **running_balance** (Finexer's `balance` on the transaction, stored as
   `running_balance`): both present and equal means duplicate; both present and
   different means genuine, and the pair is never merged, whatever a
   `bank_txn_id` or reference says (a balance disagreement always wins; so do
   two different `bank_txn_id`s). Two real 20.00 payments an hour apart have
   different balances and never merge.
2. **null balance on either row**: the A204 `bank_txn_id` / reference matches
   still apply. Otherwise Finexer's own count decides: for each live
   (authorised) consent, newest first, we list the account's transactions
   (`GET /bank_accounts?consent=` and `GET /bank_accounts/{id}/transactions`
   only; the bank-sync routes and balance are never called, so no bank refresh
   is requested) and count the group. Genuine = the highest count. Stored copies
   beyond it are marked, never a row that has a balance, keeping the row from
   the newest live consent (a row's `consent_id`, else the ids that consent
   lists). Rows no live consent lists rank last.
3. **otherwise** both rows stay and the group is logged ("undecided"). No prompt.

At ingest: equal-balance and id/reference matches insert nothing and alias the
id (rule 1 and A204); after each full, unfiltered walk the walk's own listing is
Finexer's count for that consent, and rule 2 marks copies beyond it, only for
groups with a row first seen in that walk (older pairs wait for the script).
**One live consent per bank account:** if the account is owned by another
authorised consent that is newer (`created_at`, then id), the older consent skips
that account at ingest (superseded: it stops ingesting, its rows stay and are
only marked when a rule above matches them). A newer consent takes the account
over and records the older id in the account's `superseded_consent_ids`. New rows
carry `consent_id`.

Balance scope: the repo cannot confirm it. Consents are created with Finexer's
default scopes (`scopes` is deliberately not sent, see `finexer_sync.py` near
`create_consent`), and a raw HSBC transaction on 2026-11-08 carried `balance`
(A194 notes). Check in `/ops/inspect/recent_transactions` that `running_balance`
is populated on production rows; where it is null, rule 2 applies.

`/ops/inspect/recent_transactions` now also returns `running_balance` and the
row's `row_connection_id` (masked), next to `first_seen`.

### Running it (Kevin)

Same script as A204 (it now applies the rule order above). From `backend/`, with
production's `MONGO_URI` and `MONGO_DB`:

```
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --report /tmp/a207.json   # dry run
MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --apply
```

The dry run reads Finexer (plain listings, per live consent) for accounts with
undecided groups; `--no-finexer` skips that. It prints each pair with the rule
used (`running_balance`, `bank_txn_id`, `reference`, `finexer_count`), the
near-misses (same slot, balances differ, so genuine) and the undecided groups
left whole, all as masked ids; `--report` saves the full detail. Review, then
`--apply`. Idempotent, never deletes; undo by unsetting `duplicate_of`.
