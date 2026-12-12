"""All MongoDB collection handles as module-level singletons."""
from motor.motor_asyncio import AsyncIOMotorClient
from app.core.config import MONGO_DB, MONGO_URI
from app.db.guard import make_guarded_client_class
from app.db.scoped import AccountScopedCollection, DedupedTransactionsCollection, CashflowCacheCollection, DerivedCacheCollection

# Cap the pool per process. The web and worker run as separate Railway
# services, each opening its own client; on Atlas M0 (500-connection cap)
# two processes at maxPoolSize=20 stay well inside the limit with headroom
# for a future replica. serverSelectionTimeoutMS fails fast if Atlas is
# unreachable instead of hanging a request for the default 30s.
# H96: drop_database on this client runs app.db.guard first.
_mongo = make_guarded_client_class()(MONGO_URI, maxPoolSize=20, serverSelectionTimeoutMS=8000)
# H90: database NAME is MONGO_DB (defaults to "wealth", the same name this
# used to hardcode) so backend/tests/conftest.py can point the whole
# backend suite at a disposable "wealth_test" database in the SAME
# deployment, before this module is ever imported, without needing a
# second Mongo deployment or a Mongo double.
db     = _mongo[MONGO_DB]

# TrueLayer
connections_col         = db["connections"]
accounts_col            = AccountScopedCollection(db, "accounts", field="_id")  # F40: hides ended-consent accounts inside /mcp only
transactions_col        = DedupedTransactionsCollection(db, "transactions", field="account_id")  # F40 + A204: hides rows marked duplicate_of from every read

# User data
preferences_col         = db["preferences"]
user_profiles_col       = db["user_profiles"]
chat_sessions_col       = db["chat_sessions"]
episodic_memory_col     = db["episodic_memory"]
user_categories_col     = db["user_categories"]
user_rules_col          = db["user_rules"]
scoped_correction_operations_col = db["scoped_correction_operations"]
merchant_categories_col = db["merchant_categories"]
budgets_col             = db["budgets"]
challenges_col          = db["challenges"]
account_rates_col       = db["account_rates"]
push_subscriptions_col  = db["push_subscriptions"]
apns_tokens_col         = db["apns_tokens"]
fcm_tokens_col          = db["fcm_tokens"]
notification_state_col  = db["notification_state"]

# Cross-account transfer-pair suggestions — learned description-pair
# confirmations (see analytics.py POST /transactions/confirm-transfer-pair
# and categorisation.py Pass 2's learned-pair matching). Keyed on
# canonical_merchant_key, not the raw description, so a confirmed pair
# survives month-to-month statement drift.
confirmed_transfer_pairs_col = db["confirmed_transfer_pairs"]
transfer_review_store_col = db["transfer_review_store"]
filed_transfer_store_col = db["filed_transfer_store"]
# G442: the model's verdict on each own-account transfer pair it judged, plus
# the user's undo overrides. Written only by the worker (services/own_transfer_judge.py).
own_transfer_judgements_col = db["own_transfer_judgements"]

# Bank statements
statement_accounts_col      = db["statement_accounts"]
statement_transactions_col  = db["statement_transactions"]
# One doc per successful statement upload (app.core.subscription
# check_statement_upload_allowed / record_statement_upload) — counts
# against the Statements tier's statement_uploads_per_month cap.
statement_uploads_col       = db["statement_uploads"]

# Yapily
yapily_consents_col     = db["yapily_consents"]
yapily_accounts_col     = AccountScopedCollection(db, "yapily_accounts", field="_id")  # F40
yapily_transactions_col = AccountScopedCollection(db, "yapily_transactions", field="account_id")  # F40

# Savings insights
savings_insights_col = DerivedCacheCollection(db, "savings_insights")  # F40: bypassed inside /mcp while an account is ended
savings_labels_col      = db["savings_insight_labels"]

# Debt repayment plans
debt_plans_col = DerivedCacheCollection(db, "debt_plans")  # F40: bypassed inside /mcp while an account is ended
# G492: one durable, worker-computed repayment-progress snapshot per user.
# Unlike response_cache, readers never compute this result on a miss.
card_plan_progress_col = DerivedCacheCollection(db, "card_plan_progress")  # F40: bypassed inside /mcp while an account is ended

# Card terms (per-user confirmed APR/promo facts) + shared product-rate cache
card_terms_col          = db["card_terms"]
card_product_rates_col  = db["card_product_rates"]

# Safety-net / savings goals
savings_goals_col       = db["savings_goals"]
manual_accounts_col     = db["manual_accounts"]
manual_transactions_col    = db["manual_transactions"]
manual_account_rules_col   = db["manual_account_rules"]
manual_account_mirrors_col = db["manual_account_mirrors"]

# Investments
investment_accounts_col = db["investment_accounts"]
investment_holdings_col = db["investment_holdings"]
# G270: shared per-instrument price table (_id = ISIN, else TICKER:<t>, else NAME:<n>).
# Holds NO user data: never write a user id here.
instrument_prices_col   = db["instrument_prices"]
# B48: shared, non-personal savings-tip research (_id = category|provider|band|UK|vN).
# Holds NO user data: never write a user id, amount or transaction here.
tip_research_col        = db["tip_research"]
# G316: the shared vendor directory (_id = merchant_key). Holds ONLY facts about
# the world: a plain description, type tags, domain, sources, status. Never a
# category, never a user id, never a transaction or amount (Firewall Rule).
vendors_col             = db["vendors"]
# G316: one row per (user, merchant): the category THAT user's categories map the
# vendor description to, with the reason. _id = "<uid>::<merchant_key>".
user_vendor_categories_col = db["user_vendor_categories"]
# G316: in-flight lookup claims and the per-day lookup counter, TTL'd on
# `expires_at`. Holds merchant keys and counts only, no user id.
vendor_claims_col       = db["vendor_claims"]
investment_valuations_col = db["investment_valuations"]  # G271: one daily value snapshot per account, user_id-keyed
investment_notes_col    = db["investment_contract_notes"]  # per-trade contract notes, additive between statements

# Grocery receipts / price intelligence
shopping_baskets_col    = db["shopping_baskets"]

# Subscriptions
subscriptions_col       = db["subscriptions"]
subscription_usage_col  = db["subscription_usage"]

# Penny message-cap top-ups (see app.core.subscription.penny_allowance) — a
# purchased (or admin-granted, for testing) top-up of extra Penny messages
# for one calendar month, additive on top of the user's tier limit for that
# month only. Doc shape: {user_id, year_month ("YYYY-MM"), messages (int),
# source: "purchase" | "admin", purchased_at}. No purchase path exists yet;
# today the only writer is POST /subscription/admin/topup (bot-only).
penny_topups_col        = db["penny_topups"]

# F9: MCP connector call-pack top-ups, same mechanics as penny_topups_col
# above but for MCP tool calls (see app.core.subscription.mcp_allowance /
# settle_mcp_packs). Doc shape: {user_id, pack_id, calls (int), remaining
# (int), price_gbp, purchased_at, expires_at (90d from purchase),
# year_month ("YYYY-MM"), source: "purchase" | "admin", settled_months}.
# No purchase path exists yet; today the only writer is POST
# /subscription/admin/topup (bot-only, kind="mcp").
mcp_call_packs_col      = db["mcp_call_packs"]

# B5: Stripe billing. billing_customers_col maps our own user_id (email) to
# a Stripe customer id, {user_id, stripe_customer_id, created_at} — created
# lazily the first time a user starts a checkout (app.services.billing's
# _get_or_create_customer), one doc per user. billing_events_col is the
# webhook idempotency ledger, {event_id (Stripe's own, unique), type,
# received_at, processed_at (None until handled), result} — POST
# /webhooks/stripe checks this before doing anything so a Stripe retry of
# an already-processed event is a no-op, not a double-grant. No purchase
# path is live yet (no Stripe account exists, see CLAUDE.md's Backlog B5
# note) — both collections stay empty until BILLING_ENABLED is true
# somewhere.
billing_customers_col  = db["billing_customers"]
billing_events_col     = db["billing_events"]

# C24: Google Play Billing. play_purchases_col is one document per Play
# purchase token (unique), {purchase_token, user_id, kind ("subscription" |
# "pack"), product_id, order_id, state, granted_at, acknowledged_at,
# consumed_at, voided_at, linked_purchase_token, created_at, updated_at}: the
# dedupe ledger and the lookup that resolves a Voided Purchases or RTDN
# message back to a user without trusting its contents. play_account_ids_col
# maps a user to the salted-hash obfuscatedAccountId sent to Google at
# purchase time, {user_id, account_id, created_at}, both unique, minted lazily.
play_purchases_col     = db["play_purchases"]
play_account_ids_col   = db["play_account_ids"]
# C21: Apple in-app purchase. Maps a user to the random UUID passed as the
# StoreKit purchase option appAccountToken and echoed back in every
# transaction and server notification, so a receipt resolves to a user without
# an email or Apple ID ever being stored. {user_id (unique), app_account_token
# (unique), created_at}, minted lazily once per user
# (app.services.apple_billing.get_or_create_account_token).
apple_account_tokens_col = db["apple_account_tokens"]

# Cashflow cache (computed after sync, read at page load)
cashflow_cache_col      = CashflowCacheCollection(db, "cashflow_cache")  # F40: ended accounts filtered out inside /mcp only

# Money shape cache (per-pay-period Fixed/Moved/Free/Left breakdown,
# computed after sync, read at page load — see app/services/money_shape.py)
money_shape_cache_col = DerivedCacheCollection(db, "money_shape_cache")  # F40: bypassed inside /mcp while an account is ended

# G493 overspending engine: stored per-user result (`_id` = uid, computed at sync,
# app/services/overspending.py) and the user's asked "one-off" answers (one doc
# per user and period end, `_id` = "{uid}:{period_end}").
overspending_cache_col = DerivedCacheCollection(db, "overspending_cache")  # F40: bypassed inside /mcp while an account is ended
overspending_ack_col    = db["overspending_ack"]

# Upcoming payment overrides (user-edits to forecast dates/amounts)
upcoming_overrides_col  = db["upcoming_overrides"]

# User-defined AI recurrence rules for upcoming items
upcoming_rules_col = db["upcoming_rules"]

# Webhook event log (TrueLayer webhooks → queue → processed)
webhook_events_col      = db["webhook_events"]

# User-level permanently removed TrueLayer account IDs (survives reconnects)
excluded_accounts_col   = db["excluded_accounts"]

# Distributed locks (startup migrations etc.)
locks_col               = db["locks"]

# Per-task cron run summaries (E2), one doc per task name (`_id`), overwritten
# on every run — a lightweight "what happened last time" store for
# GET /admin/sync-stats (app/routers/admin_usage.py) rather than a full run
# history. See app/workers/sync_worker.py's task_reconcile_truelayer.
worker_runs_col         = db["worker_runs"]

# E7: capped trend store for /ops/health (app/services/health/samples.py): one
# sample per collector per 5 minutes, no user data. Created by
# samples.ensure_collection, never auto-created uncapped.
health_samples_col      = db["health_samples"]
# E8: alert throttle state (one document per alert key, plus the hourly cap
# counter) and the exception class names seen by this deployment. Operational
# only: keys, counts and timestamps, no user id, no payloads.
alert_state_col         = db["alert_state"]
error_types_seen_col    = db["error_types_seen"]
# E10: owner-editable runtime settings (one doc per key, _id == key) and its
# append-only audit log. Operational values only, never secrets, no user id.
settings_col            = db["settings"]
settings_audit_col      = db["settings_audit"]
# E12: append-only audit of the owner's actions on /ops/people (invite, revoke,
# restore, erase). {at, actor (owner email), action, target, detail}. An erase
# entry stores a masked target, and an erase also masks that person's earlier
# entries, so no full email of an erased person survives here. No user_id field.
ops_audit_col           = db["ops_audit"]

# Finexer
finexer_consents_col   = db["finexer_consents"]
finexer_customers_col  = db["finexer_customers"]

# A106: markers for a Finexer consent revoke that failed remotely (either a
# raised exception, e.g. a timeout/outage, or a non-success HTTP status,
# e.g. 500/503/429) at the moment app.services.retention.disconnect_connection
# tried `POST /consents/{id}/revoke`, written BEFORE the local consent doc is
# deleted so the retry sweep (app.services.retention.retry_orphaned_revocations)
# has something to work from. One marker per consent id (`_id == consent_id`,
# upserted, never one per attempt), keyed additionally by `user_hash` (sha256
# of the uid, the same scheme as app.core.session_revocation._key) rather
# than a plain `user_id` field, because app.services.retention.erase_user
# deletes every `*_col` document matched by `{"user_id": uid}` or
# `{"_id": uid}` — a marker with a `user_id` field would be deleted by the
# very account-deletion flow this collection exists to survive.
orphaned_revocations_col = db["orphaned_revocations"]

# H19: cached result of GET /providers (the full paginated AIS-provider
# list Finexer supports) — one doc, `_id: "providers"`, holding
# `{providers: [...], fetched_at, count}`. This is effectively static
# reference data, so app.services.finexer_sync.list_providers() re-walks
# every page only when this doc is missing or older than
# FINEXER_PROVIDERS_TTL_HOURS, instead of on every consent sync.
finexer_providers_col  = db["finexer_providers"]

# A148: one small image per Finexer provider, fetched once from the provider's
# logo_url (finexer.blob.core.windows.net only) and served same-origin by
# app.routers.logos so the strict img-src CSP does not block it.
# `_id` = provider id; `{content_type, data, fetched_at, source_url}`.
provider_logos_col     = db["provider_logos"]

# Bank-side PENDING transactions (provisional, not yet settled) — a SIBLING
# collection to `transactions_col`, deliberately never merged into it, so
# every existing consumer of `transactions_col` (recurring detection,
# categorisation learning, spend history, category totals) excludes these
# rows by construction. The ONLY consumer is the occurrence-matching choke
# point in app/routers/analytics.py::_build_cashflow_response. See
# app/services/pending_transactions.py for the full doctrine (ingestion,
# supersession-on-settle, sweep).
pending_transactions_col = AccountScopedCollection(db, "pending_transactions", field="account_id")  # F40

# Behavioural portrait cache (The Mirror)
behaviour_portrait_col = DerivedCacheCollection(db, "behaviour_portraits")  # F40: bypassed inside /mcp while an account is ended

# Month-close needle history
needle_history_col      = db["needle_history"]

# Cycle (pay-period) story cache
cycle_story_col         = db["cycle_stories"]

# Companion spine — today-engine items + dismissals
companion_items_col     = db["companion_items"]

# Planned one-off expenses (user-declared future payments)
planned_expenses_col    = db["planned_expenses"]

# The Door — consent-gated checkpoints (BEHAVIOURS.md Layer 4)
checkpoints_col         = db["checkpoints"]
category_intent_col     = db["category_intents"]

# Commitments — named future big expenses funded a slice per pay period
commitments_col         = db["commitments"]

# Allocations — simple per-pay-period envelopes (owner decision, 2026-08-29:
# "it's merely an allocation ... just create an allocation, it deducts from
# what's available and have specific transactions fill it"). See
# app/routers/allocations.py for the full model.
allocations_col          = db["allocations"]

# ENGINE.md "The One Stream Rule" — every teaching signal (correction, naming,
# kind confirm, intent, ask answer, bill confirm/dismiss) lands here as one
# uniform event, user-scoped (Firewall Rule: nothing global). Indexed
# (user_id, created_at) — see app/main.py startup index creation.
teaching_events_col     = db["teaching_events"]

# Recurring-detector LLM scrutiny verdicts (app/services/recurring_judge.py)
# — per-user cache of "is this trusted-category series a genuine recurring
# bill or a set of one-off events sharing statement text" judgements, keyed
# f"{uid}::{series_key}". A vetoed series is excluded from projection but
# tracked separately from the user's own `dismissed_recurring` preference.
recurring_judge_col     = db["recurring_judge_verdicts"]

# G537: payment check decisions (one doc per bill occurrence, plus per-day call
# counters and learned aliases), all keyed under the user id.
payment_checks_col      = db["payment_checks"]

# G540: one shadow `payment_link` record per transaction (see
# app/services/payment_link.py), written at sync from the stamps and categories
# that already exist. Nothing reads it yet. `_id` is "{user_id}::{txn_id}", every
# document carries `user_id`.
payment_links_col       = db["payment_links"]
# G542: one summary per user (`_id` and `user_id` are the user id) written by
# payment_link.refresh at sync, read by /ops/health. Counts only.
payment_link_summaries_col = db["payment_link_summaries"]

# G157: auditable record of a credit deterministically or judge-confirmed
# as belonging to a confirmed income stream's payer, after a payroll
# reference change (or similar) meant it did not group into the stream's
# own detected series (app/services/income_payer.py). Scoped by user_id;
# carries the STABLE stream id (see `stable_stream_id`), never the raw
# stream key/reference — see G158 review's suppression-log finding.
income_payer_attachments_col = db["income_payer_attachments"]

# Penny Agent Mode v1 — propose-only write tools (owner decision, 2026-08-30,
# see PENNY_TOOLS.md's "Write tools (propose-only)" section). Penny never
# executes an action herself: a write tool in app/services/penny_tools.py
# builds a validated PROPOSAL here, and POST /penny/proposals/{id}/execute
# (app/routers/can_i.py) is the ONLY thing that ever replays it, through the
# same router functions the app's own confirm sheets call. Doc shape: {_id
# (uuid str), user_id, kind, params, summary, consequence, created_at,
# expires_at (created_at + 15min — TTL index in app/main.py's
# _create_indexes), executed_at, result, cancelled_at}. All four of
# executed_at/result/cancelled_at start None; a proposal is "live" while all
# three stay None, "executed" once executed_at/result are set (execute is
# idempotent — a second call replays `result` rather than re-dispatching),
# "cancelled" once cancelled_at is set (blocks execute), or naturally expired
# once `expires_at` has passed with nothing else set.
penny_proposals_col     = db["penny_proposals"]

# G248: Penny chat history, the user's last 10 conversations (30 turns each),
# text, plus (G254) on an assistant turn a `last_result` of transaction ids (ids
# only, no payloads, never sent to the client) so "these" resolves. See app/services/penny_conversations.py.
penny_conversations_col = db["penny_conversations"]

# Per-user data-version counter (see app/services/data_version.py) —
# `{_id: uid, version, updated_at}`. Bumped by every write path that changes
# something a cached response depends on; app/services/response_cache.py
# compares a cached entry's stamped version against this so invalidation is
# EXACT across processes (API + worker), not TTL-based. Indexed on `_id`
# only (Mongo's automatic primary-key index) — no extra index needed.
user_data_version_col   = db["user_data_version"]

# Linked sign-in identities — lets an authenticated user attach a second
# provider identity (e.g. Apple's Hide My Email relay address, which is
# stable per-app but distinct from their real email) to their existing
# account, so that provider's sign-in resolves to the SAME account instead
# of silently creating a second one. Keyed `_id: f"{provider}:{subject}"`
# (subject = the provider's stable per-user identifier, e.g. Apple's `sub`
# claim) so linking is idempotent per (provider, subject). Doc shape:
# {_id, provider, subject, user_id (canonical allow-list account email this
# identity resolves to), email_at_link (the email claim seen at link time,
# lowercased — may be a relay address), relay (bool, Apple's
# is_private_email at link time), linked_at}. See app/routers/auth.py's
# apple_native() (resolves through this map before the email allow list)
# and the /auth/identities endpoints.
linked_identities_col   = db["linked_identities"]

# D5/A174: the sign-up allow list, the ONLY one (no env email list
# any more); managed from /ops/go-live (app/routers/admin_allowlist.py) and
# read by app.core.allowlist.resolve_allowed_signup. The owner is always
# allowed through PRIMARY_EMAIL, not through this collection. Doc shape:
# {key (Gmail dot-insensitive key, see
# app.core.config._gmail_key — unique, the lookup key), email (as entered,
# lower-cased), invited_by (inviter's email), created_at, status:
# "invited" | "revoked", note (optional str)}. Revoking sets status
# "revoked" rather than deleting the doc — no user data is ever deleted,
# and a re-invite of a revoked address flips it back to "invited" instead
# of creating a duplicate.
allowed_signups_col    = db["allowed_signups"]

# A28: named, scoped, individually revocable service credentials — the
# replacement for the single static BOT_SECRET. See
# app.core.bot_credentials's module docstring for the full design. One doc
# per credential, keyed by the SHA-256 hash of its opaque `sorted_bot_`-
# prefixed token (never stored raw, same doctrine as oauth_tokens_col).
# {_id: token_hash, name (human label, e.g. "usage-dashboard"), scopes:
# [str, ...] (a subset of app.core.bot_credentials.SCOPES), created_at,
# created_by (the owner email that minted it, for accountability — never
# a bot), revoked_at (None until revoked), expires_at (A32: enforced at
# validation exactly like revoked_at, defaults to created_at + 90 days,
# see app.core.bot_credentials.BOT_CREDENTIAL_DEFAULT_TTL_DAYS; credentials
# minted before A32 are backfilled by app.main's
# _migrate_bot_credential_expiry rather than left permanently unset),
# last_used_at, last_used_path}. Minted/revoked/listed only via
# backend/scripts_bot_credential.py, never through an HTTP route.
bot_credentials_col    = db["bot_credentials"]

# A28: append-only audit trail of every bot-credential use — who (the
# credential's `name`, never the secret), when, which route, whether the
# scope check passed. {bot_name, method, path, ok, ts (TTL index field,
# app/main.py's _create_indexes, BOT_CREDENTIAL_AUDIT_TTL_DAYS)}. Only
# ever written for a token that DID resolve to a credential (see
# bot_credential_unknown_col below for the case that doesn't).
bot_credential_uses_col = db["bot_credential_uses"]

# A32: aggregated audit trail for a bot-prefixed bearer token that did NOT
# resolve to a live credential (unknown, malformed, revoked, or expired) —
# the signal `resolve_bot_credential`'s "same outward shape for all three"
# doctrine deliberately hides from the caller, but which an investigator
# needs. One doc per (UTC calendar day, source IP), upserted and
# incremented rather than one row per attempt, so a probe flood (this
# endpoint needs no credential to reach) writes O(days x distinct IPs)
# rows, not O(requests) — see app.core.bot_credentials.record_unknown_attempt
# for the full design, including why the presented token is never
# recorded, not even hashed or truncated. {_id: "<YYYY-MM-DD>:<source_ip>",
# day, source_ip, count, first_seen, last_seen, last_method, last_path,
# TTL index on last_seen (app/main.py's _create_indexes,
# BOT_CREDENTIAL_UNKNOWN_TTL_DAYS, same 90-day bound as mcp_calls_col's).
bot_credential_unknown_col = db["bot_credential_unknown_attempts"]

# Cross-process response cache (see app/services/response_cache.py) — the
# Mongo-backed half of the two-layer (in-process memory + Mongo) per-user
# cache. `{user_id, name, version, day, payload, computed_at}`, unique on
# (user_id, name) with a 6h TTL index on computed_at (app/main.py's
# _create_indexes). app/services/warmup.py's warm_user() writes here right
# after a sync so the next request opens warm even after an API process
# restart, which the old pure in-memory cache could never survive.
response_cache_col      = db["response_cache"]

# Per-user/pipeline OpenRouter usage metering (see app/core/llm.py's
# `openrouter_chat`/`record_llm_usage`/`monthly_usage`) — every model call
# in the app now goes through that shared client, which writes one doc per
# request here: {user_id, pipeline, model, prompt_tokens, cached_tokens,
# completion_tokens, cost_usd, latency_ms, ts, year_month, message_id
# (penny only — one user message can span several tool-calling rounds,
# each its own doc, all sharing the same message_id so cost/usage can be
# rolled up per MESSAGE rather than per round)}. Indexed (user_id,
# year_month) for the monthly-usage rollup the /subscription surface reads,
# and (ts) for time-boxed debugging queries.
llm_usage_col           = db["llm_usage"]

# A80: service-wide monthly OpenRouter call ceiling (see app/core/config.py's
# LLM_GLOBAL_MONTHLY_CALL_CEILING and app/core/llm.py's openrouter_chat,
# which is the only writer). One doc per calendar month, `_id` = "YYYY-MM":
# {count (calls attempted this month while the ceiling was enabled),
# warned_80 (bool, set once usage first crosses 80% of the ceiling so the
# warning log fires once per month)}. Deliberately carries no `user_id`
# field and no uid-shaped `_id`, so app.services.retention.erase_user's
# dir()-based `*_col` sweep (delete_many on user_id or _id) never matches
# it — this is service-wide usage, not any one user's data. Tiny (one doc
# per month), no TTL needed.
llm_global_usage_col    = db["llm_global_usage"]

# F3: audit log for the /mcp read connector (app/routers/mcp.py), one doc
# per `tools/call`, ok or not: {user_id, client ("session" until F2's OAuth
# server introduces real per-token clients), tool, ok, ts, year_month,
# latency_ms, dropped_keys (count of keys app/services/mcp_mask.py stripped
# from that call's result, never the values)}. Indexed (user_id, year_month)
# in app/main.py's _create_indexes, backing both the tier's monthly
# `mcp_tool_calls_per_month` allowance check and GET /mcp/audit.
mcp_calls_col           = db["mcp_calls"]

# F14: durable per-(user_id, year_month) call counter, one doc per pair:
# {user_id, year_month, count, updated_at}. Incremented via `$inc` on every
# metered `tools/call` in app.routers.mcp._write_audit, regardless of `ok`
# (a failed tool call still counts against the monthly allowance, same as
# mcp_calls_col's audit row does today). This is the SOURCE OF TRUTH for the
# monthly MCP allowance (app.core.subscription.mcp_allowance /
# settle_mcp_packs, via the shared `_mcp_call_count` helper) rather than
# mcp_calls_col row counts, so that the TTL index on mcp_calls_col (F14,
# app/main.py, MCP_AUDIT_TTL_DAYS) can reap old audit rows without ever
# resetting a user's usage mid-cycle. Seeded from existing mcp_calls_col rows
# once by app.main._seed_mcp_call_counters (idempotent via $setOnInsert), and
# never itself expires. Indexed unique on (user_id, year_month) in
# app/main.py's _create_indexes.
mcp_call_counters_col  = db["mcp_call_counters"]

# B20: admin-composed offer broadcasts (app/services/broadcast.py,
# app/routers/broadcast.py). One doc per composed offer: {_id (uuid4 hex),
# title, body, url, audience (the filter definition, e.g. {"type": "tier",
# "tier": "lite"}), status ("draft" -> "sending" -> "sent", a compare-and-
# swap on status is the top-level idempotency guard against a double
# submit), recipient_ids (the audience snapshot resolved and shown to the
# operator at preview time, frozen so what gets sent is exactly what was
# previewed), recipient_count, created_at, created_by, sent_at, dry_run,
# results ({delivered, skipped_optout, skipped_already_sent, push})}.
# TTL'd a year out (app/main.py's _create_indexes) — long enough to
# investigate a mistake, bounded so the collection doesn't grow forever.
broadcasts_col          = db["broadcasts"]

# B20: one doc per (broadcast, recipient) actually sent, `_id` = "
# {broadcast_id}:{user_id}" so a unique-key insert is the per-recipient
# idempotency guard (a retried/duplicated send loop can only ever claim
# each recipient once, even across process crashes). {broadcast_id,
# user_id, title, body, url, sent_at, dry_run, push (the
# send_push_to_user result), read_at (null until the recipient dismisses
# the matching in-app card via GET/POST /offers)}. Same TTL as
# broadcasts_col.
broadcast_receipts_col  = db["broadcast_receipts"]

# F45: material policy change notices. `policy_notices_col` holds one doc per
# notice the owner composed ({_id (uuid4 hex), documents (["privacy","terms"]),
# version, effective_date (ISO date), summary, created_at, created_by,
# published_at (null = draft, never shown in-app), emails_sent/emails_failed
# counters}). Holds no user data. `policy_notice_receipts_col` is one doc per
# (notice, user): `_id` = "{notice_id}:{user_id}" so a unique-key insert is the
# per-recipient idempotency guard; {notice_id, user_id, email_status
# ("pending"|"sent"|"failed"), email_sent_at, acknowledged_at}. Per-user, so it
# is in ERASURE_MANIFEST and swept by `user_id`.
policy_notices_col          = db["policy_notices"]
policy_notice_receipts_col  = db["policy_notice_receipts"]

# F2: OAuth 2.1 authorisation server (app/routers/oauth.py) for the /mcp
# connector — dynamic client registration, PKCE authorization codes, and
# opaque access/refresh tokens. See that module's own docstring for the
# full grant flow.
#
# oauth_clients_col: one doc per dynamically-registered connector.
# {_id: client_id, client_id, client_name, redirect_uris: [str, ...],
# token_endpoint_auth_method: "none" (public client, no secret — PKCE is
# the whole defence), grant_types, software_id (optional, RFC 7591),
# created_at}.
oauth_clients_col      = db["oauth_clients"]

# oauth_codes_col: one doc per issued PKCE authorization code, keyed by the
# SHA-256 hash of the (opaque, never-stored-raw) code — same doctrine as
# session tokens never being stored raw. {_id: code_hash, client_id, uid,
# redirect_uri, scopes: [str, ...], code_challenge (S256, base64url),
# created_at, expires_at (5 min — TTL index in app/main.py), used_at
# (None until redeemed; a second redemption attempt revokes every token
# minted from this code, see oauth.py's reuse-detection)}.
oauth_codes_col        = db["oauth_codes"]

# oauth_tokens_col: one doc per issued access OR refresh token, keyed by
# the SHA-256 hash of the opaque `sorted_at_`/`sorted_rt_`-prefixed token
# string (never stored raw). {_id: token_hash, kind: "access"|"refresh",
# client_id, client_name (denormalised at issuance so resolve_mcp_principal
# never has to join oauth_clients_col on every /mcp call), uid, scopes:
# [str, ...], created_at, expires_at (access 1h, refresh 30d — TTL index),
# last_used_at, revoked_at, pair_id (shared by the access/refresh token
# issued together in one grant — revoking either revokes both, "the
# family"), origin_code_hash (the authorization code this token's lineage
# started from, carried forward through refresh rotations, so a reused
# code revokes every descendant token too), rotated_from (the refresh
# token hash this one replaced, or None for a token minted straight from
# the code exchange)}.
oauth_tokens_col       = db["oauth_tokens"]

# B18: one daily Safe-to-Spend snapshot per user, so "what changed and why"
# about the headline figure is answerable after the fact instead of only in
# the instant a request is served. NOT `needle_history_col` — that
# collection already has a live, incompatible schema (one doc per CLOSED
# PAY PERIOD, keyed `f"{uid}:{period_end}"`, for the month-close reward
# narrative in app/services/needle.py) and non-zero real data; reusing it
# for a daily, mid-period, different-shape snapshot would collide with that
# feature's own readers (app/services/cycle_story.py,
# app/routers/companion.py, app/routers/cards.py,
# app/services/account_cascade.py's deletion sweep) instead of adding a
# clean new read for this one.
#
# Keyed `f"{user_id}:{date}"` (one upsert per user per calendar day — a
# worker retry or a second run the same day overwrites, never duplicates).
# {_id, user_id, date (YYYY-MM-DD), computed_at (UTC datetime — the TTL
# index field, app/main.py's _create_indexes, SAFE_TO_SPEND_HISTORY_TTL_DAYS
# = 90, mirroring mcp_calls_col's F14 bound: enough history for a "what
# changed since last week/last month" read, small enough per-user
# (≤90 docs, each a handful of floats and a short bill list) to need no
# separate size cap), next_payday, days_until_payday, safe_to_spend,
# safe_to_spend_cash, state, spendable_now, bills_total,
# income_before_payday, lowest_projected_balance, buffer,
# commitments_reserved, allocations_reserved, card_growth_total,
# bills: [{name, amount, days_away}, ...] (the
# window's bill-list IDENTITY, not full transaction detail, so a future
# diff can name which bill appeared/disappeared, not just that the total
# moved)}. Written by app.workers.sync_worker.task_safe_to_spend_snapshot,
# a daily cron job (see WorkerSettings.cron_jobs below), one doc per user
# who has a cashflow cache to compute from. Read path (a diff service +
# Penny/MCP tool + Home-card surfacing) is a follow-up — see B18's backlog
# note for what that still needs.
safe_to_spend_history_col = db["safe_to_spend_history"]

# A84: server-side session-revocation tombstones (app.core.session_revocation).
# One doc per user, `_id` the sha256 of their lower-cased email (see that
# module's `_key` docstring for why hashed rather than keyed raw), {_id,
# not_before (aware UTC — no session token issued before this instant is
# valid any more), expires_at (not_before + SESSION_MAX_AGE + 5min — TTL
# index in app/main.py's index setup, expireAfterSeconds=0, so a tombstone
# reaps itself once no token it could possibly catch is still unexpired)}.
# Written by `revoke_sessions` (DELETE /account, and
# app.services.retention.sweep_dormant_users before each erase_user), read
# by `app.core.auth.current_user` on every session-branch request.
session_tombstones_col = db["session_tombstones"]

# A197: email sign-in. `email_signin_codes`: one document per email, `_id` an
# HMAC of the normalised email (never the address), holding only an HMAC of the
# current 6-digit code, expires_at (TTL), attempts and used. `email_signin_audit`:
# append-only {at, action, outcome, email_hash, ip}, never the code or the
# address, reaped by a TTL index. Neither carries a `user_id`.
email_signin_codes_col = db["email_signin_codes"]
email_signin_audit_col = db["email_signin_audit"]

# ── Erasure manifest (A101) ─────────────────────────────────────────────
# app.services.retention.erase_user used to walk every `*_col` attribute
# on this module via `dir()` at runtime to decide what to sweep when a
# user deletes their account. That is how A98's Kenya removal silently
# dropped mpesa_accounts_col/mpesa_transactions_col (and three mono_*
# bindings) out of account erasure without anyone deciding that was okay:
# removing a binding here removed it from the sweep too, with nothing to
# notice (A101; production held two orphaned mpesa_accounts documents as
# a result — see A99 for the data-side decision, which is Kevin's, not
# this manifest's).
#
# ERASURE_MANIFEST replaces the dir() enumeration with this explicit list.
# tests/test_collections_manifest.py asserts this set is EXACTLY the set
# of `*_col` attribute names bound above, in both directions: a live
# binding missing here means a new collection was added without deciding
# whether erase_user should sweep it; an entry here with no live binding
# means a collection was removed without deciding what happens to the user
# data already in it. Keep this list current whenever a `*_col` binding is
# added or removed above — the guard test fails loudly, naming the
# collection, if you don't.
ERASURE_MANIFEST = frozenset({
    "connections_col", "accounts_col", "transactions_col",
    "preferences_col", "user_profiles_col", "chat_sessions_col",
    "episodic_memory_col", "user_categories_col", "user_rules_col", "scoped_correction_operations_col",
    "merchant_categories_col", "budgets_col", "challenges_col",
    "account_rates_col", "push_subscriptions_col", "apns_tokens_col",
    "fcm_tokens_col", "notification_state_col", "confirmed_transfer_pairs_col",
    "transfer_review_store_col", "filed_transfer_store_col", "own_transfer_judgements_col",
    "statement_accounts_col", "statement_transactions_col", "statement_uploads_col",
    "yapily_consents_col", "yapily_accounts_col", "yapily_transactions_col",
    "savings_insights_col", "savings_labels_col", "debt_plans_col", "card_plan_progress_col",
    "card_terms_col", "card_product_rates_col", "savings_goals_col",
    "manual_accounts_col", "manual_transactions_col", "manual_account_rules_col",
    "manual_account_mirrors_col", "investment_accounts_col", "investment_holdings_col",
    "investment_notes_col", "shopping_baskets_col", "subscriptions_col",
    "subscription_usage_col", "penny_topups_col", "mcp_call_packs_col",
    "billing_customers_col", "billing_events_col", "apple_account_tokens_col", "play_purchases_col",
    "play_account_ids_col", "cashflow_cache_col",
    "money_shape_cache_col", "overspending_cache_col", "overspending_ack_col",
    "upcoming_overrides_col", "upcoming_rules_col",
    "webhook_events_col", "excluded_accounts_col", "locks_col",
    "worker_runs_col", "finexer_consents_col", "finexer_customers_col",
    "finexer_providers_col", "provider_logos_col", "pending_transactions_col", "behaviour_portrait_col",
    "needle_history_col", "cycle_story_col", "companion_items_col",
    "planned_expenses_col", "checkpoints_col", "category_intent_col",
    "commitments_col", "allocations_col", "teaching_events_col",
    "recurring_judge_col", "payment_checks_col", "payment_links_col", "payment_link_summaries_col", "penny_proposals_col", "penny_conversations_col", "user_data_version_col",
    "linked_identities_col", "allowed_signups_col", "bot_credentials_col",
    "bot_credential_uses_col", "bot_credential_unknown_col", "response_cache_col",
    "llm_usage_col", "llm_global_usage_col", "mcp_calls_col",
    "mcp_call_counters_col", "broadcasts_col", "broadcast_receipts_col",
    "policy_notices_col", "policy_notice_receipts_col",
    "oauth_clients_col", "oauth_codes_col", "oauth_tokens_col",
    "safe_to_spend_history_col", "session_tombstones_col",
    "income_payer_attachments_col",
    # G270: the shared instrument price table holds no user data at all (keyed
    # by ISIN/ticker, never a user id), so erase_user's `user_id`/`_id == uid`
    # sweep deliberately matches nothing in it. Listed so the manifest guard
    # sees the binding was decided on; erasing a user must never delete prices
    # other users' holdings read.
    "instrument_prices_col",
    # B48: shared savings-tip research keyed by category, provider, coarse price
    # band and region. Same shape of decision as instrument_prices_col: no
    # document carries a user id, amount or transaction (tip_research.
    # assert_no_user_data enforces it on every write), so erase_user's
    # `user_id`/`_id == uid` sweep deliberately matches nothing in it. Erasing a
    # user must never delete market research other users' tips read.
    "tip_research_col",
    # G316: the shared vendor directory and its claim/counter rows hold merchant
    # facts only (no user id on any document), so erase_user's sweep matches
    # nothing in them, same decision as tip_research_col. The per-user match
    # results carry `user_id`, so the sweep removes them with the account.
    "vendors_col", "vendor_claims_col", "user_vendor_categories_col",
    # G271: per-user daily valuation snapshots (user_id on every document), so
    # erase_user's `user_id` sweep removes them with the account.
    "investment_valuations_col",
    # A106: holds only a sha256 user hash and a consent id, keyed `_id ==
    # consent_id`, so erase_user's `user_id`/`_id == uid` sweep deliberately
    # never matches it: a marker must SURVIVE the erasure it was written
    # during, or the Finexer consent it exists to revoke is orphaned. It is
    # listed so the manifest guard sees the binding was decided on; markers
    # are removed by the retry sweep on success, not by erasure. A marker holds
    # a sha256 of the email and a Finexer consent id, kept under legitimate
    # interest to complete the revocation, and is deleted after 90 days from
    # failed_at at the latest (retention._ORPHAN_MAX_AGE), with an error log.
    "orphaned_revocations_col",
    # E7: operational metrics only (collector name, status, numbers), no user id
    # on any document, so erase_user's sweep deliberately matches nothing.
    "health_samples_col",
    # E8: alert keys and exception class names only, no user id on any document.
    "alert_state_col",
    "error_types_seen_col",
    # E10: operational setting values and who changed them (the owner's email
    # in `actor`, a row of the audit trail, kept for the account's lifetime of
    # the deployment, not user data), no `user_id` on any document.
    "settings_col", "settings_audit_col",
    # E12: the owner's action log. Keyed by the owner as `actor`, with no
    # `user_id` on any document, so erase_user's sweep matches nothing; the
    # erase action itself masks the erased person's own entries (see
    # app.routers.ops_people), which is the only per-person scrub it needs.
    "ops_audit_col",
    # A197: hashed email only, no `user_id`; codes live 10 minutes (TTL) and the
    # audit rows 90 days (TTL), so erase_user's sweep deliberately matches nothing.
    "email_signin_codes_col", "email_signin_audit_col",
})

# A99/A101: these five collections lost their `*_col` binding when A98
# removed the Kenya region (Mono, M-Pesa) — no code reads them any more,
# so no binding is reinstated — but they can still hold user-keyed
# documents (production held two `mpesa_accounts` documents as of A101's
# 2026-09-28 audit) and Kevin has not yet decided whether to drop that
# data outright or keep it (A99). Until he does, erase_user must keep
# deleting from them and account_has_data must keep counting them, via a
# raw `db[name]` handle rather than a `*_col` binding — a binding would
# imply live code reads the collection, which is false and would be
# actively misleading.
#
# Deliberately NOT part of ERASURE_MANIFEST or its guard test above: there
# is no `*_col` binding for the guard to compare these names against, and
# that absence is the point (A98's decision to remove the binding stands;
# only the erasure gap it opened is being closed here). If Kevin decides
# (A99) to drop these collections' data for good, delete the collections
# and this set together, in one change; if he decides to keep and revive
# them, give them back a real `*_col` binding and fold their names back
# into ERASURE_MANIFEST/_ACCOUNT_DATA_COLLECTIONS instead.
ERASE_ONLY_COLLECTIONS = frozenset({
    "mpesa_accounts", "mpesa_transactions",
    "mono_connections", "mono_accounts", "mono_transactions",
})

# A128: collections of RETIRED features that still exist in the database
# (the Expo mobile port, removed 2026-09-08, left expo_push_tokens with
# user_id-keyed rows; savings_plans is empty). Nothing under app/ binds or
# reads them. erase_user still sweeps them by name (user_id and uid-keyed
# _id) so account deletion removes a user's rows even before
# scripts/retire_expo_push_tokens.py has deleted the data, and the guard in
# tests/test_collections_manifest.py fails if a name here ever gains a live
# binding (it is then no longer retired: move it into ERASURE_MANIFEST).
# Once the script has run on every environment this set may be emptied.
RETIRED_COLLECTIONS = frozenset({"expo_push_tokens", "savings_plans"})


# H133: per-user data that erase_user's `user_id` / `_id == uid` sweep missed
# because the document keys the user by a `uid` field or by an `_id` prefix.
# Bare Mongo collection names (several bindings are named differently, e.g.
# cycle_story_col -> "cycle_stories"). Every name here must be a managed
# collection (tests/test_collections_manifest.py).
#
# UID_FIELD_COLLECTIONS: documents carry `uid == <user id>`.
UID_FIELD_COLLECTIONS = frozenset({
    "user_rules", "challenges", "upcoming_overrides", "upcoming_rules",
    "needle_history", "companion_items", "merchant_categories",
    "oauth_codes", "oauth_tokens",
})

# ID_PREFIX_COLLECTIONS: `_id` starts with one of these templates ({uid} is
# the user id) and MUST end with a terminator (":" or "::"). Matched with an
# anchored, escaped regex, never a bare uid regex. merchant_categories also holds GLOBAL rows keyed by a bare merchant
# key; they never start with "{uid}::" and must survive.
ID_PREFIX_COLLECTIONS: dict[str, list[str]] = {
    "needle_history": ["{uid}:"],
    "merchant_categories": ["{uid}::"],
    "cycle_stories": ["{uid}:"],
}

# ID_EXACT_COLLECTIONS: `_id` equals the template exactly. No terminator
# follows the uid, so a prefix match would also hit a longer uid
# ("dismissed:a@b.c" vs "dismissed:a@b.cd").
ID_EXACT_COLLECTIONS: dict[str, list[str]] = {
    "companion_items": ["dismissed:{uid}"],
}

# Collection whose array field lists user ids; erase_user pulls the id out of
# the array and never deletes the broadcast itself (it is shared).
BROADCAST_RECIPIENTS_COLLECTION = "broadcasts"


def managed_collection_names() -> set[str]:
    """Every bare Mongo collection name erase_user knows about: live bindings
    (by their real collection name, not the attribute name), erase-only and
    retired. Anything in the database outside this set is unmanaged."""
    names = set(ERASE_ONLY_COLLECTIONS) | set(RETIRED_COLLECTIONS)
    for attr in ERASURE_MANIFEST:
        names.add(globals()[attr].name)
    return names
