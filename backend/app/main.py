"""FastAPI application factory."""
import asyncio
import logging
import time
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pymongo.errors import OperationFailure

import os

from app.core.config import (
    APP_URL, API_PUBLIC_URL, BOT_CREDENTIAL_UNKNOWN_TTL_DAYS, MCP_AUDIT_TTL_DAYS,
    MCP_CONNECTOR_ENABLED, MCP_ONLY, MCP_ORIGIN,
    SAFE_TO_SPEND_HISTORY_TTL_DAYS, TRUELAYER_CLIENT_ID, TRUELAYER_ENABLED, UAT_ADMIN_ENABLED,
)
from app.core.auth import auth_middleware
from app.core.security_headers import security_headers_middleware
from app.db.collections import (
    settings_audit_col,
    ops_audit_col,
    instrument_prices_col, investment_holdings_col, investment_valuations_col, tip_research_col,
    vendors_col, user_vendor_categories_col, vendor_claims_col,
    connections_col, accounts_col, transactions_col, preferences_col,
    chat_sessions_col, episodic_memory_col, user_categories_col,
    budgets_col,
    statement_transactions_col,
    savings_insights_col, savings_labels_col,
    subscriptions_col, subscription_usage_col, statement_uploads_col,
    finexer_consents_col, yapily_consents_col, yapily_accounts_col, yapily_transactions_col,
    cashflow_cache_col, webhook_events_col,
    checkpoints_col, category_intent_col, commitments_col,
    teaching_events_col, scoped_correction_operations_col, allocations_col, penny_proposals_col, penny_conversations_col,
    response_cache_col, mcp_calls_col, mcp_call_counters_col,
    oauth_clients_col, oauth_codes_col, oauth_tokens_col,
    allowed_signups_col,
    bot_credential_uses_col, bot_credential_unknown_col, bot_credentials_col,
    billing_customers_col, billing_events_col, apple_account_tokens_col,
    play_purchases_col, play_account_ids_col,
    broadcasts_col, broadcast_receipts_col, policy_notices_col, policy_notice_receipts_col,
    safe_to_spend_history_col,
    session_tombstones_col,
    email_signin_codes_col,
    email_signin_audit_col,
    orphaned_revocations_col,
)
from app.services.penny_conversations import PENNY_CONVERSATION_RETENTION_SECONDS
from app.services.categorisation import apply_rules_bulk, RAW_TRUELAYER_CATEGORIES
from app.services import data_version

from app.routers import (
    auth, truelayer, accounts as accounts_router,
    transactions as transactions_router, preferences, push, categories,
    analytics, chat, statements, investments, challenges,
    savings_insights, savings, admin, manual_accounts, profile, money_basics,
    fuel, baskets, subscription as subscription_router, transport, webhooks,
    goals, logos, finexer, income, behaviour, companion, cards, cycle, planned,
    checkpoints, card_terms, debt_plan as debt_plan_router, grow, can_i,
    commitments, spend_verdict, tax, allocations, money_shape,
    penny_chip, penny_conversations, ops, ops_people, ops_people_subscription, api_docs, admin_usage, admin_allowlist, billing as billing_router,
    mcp as mcp_router, oauth as oauth_router, broadcast as broadcast_router, policy_notices as policy_notices_router,
    diagnostics, uat_trial_reset, app_version as app_version_router, play_billing as play_billing_router, filed_transfers,
)

# E6: Sentry is a no-op without SENTRY_DSN; every event and breadcrumb is
# scrubbed in app.core.observability before it leaves the process.
from app.core.observability import init_sentry
from app.core.log_config import configure_diagnostic_logging

# A190: make the Finexer diagnostic INFO lines visible regardless of
# uvicorn's --log-level (which does not touch app loggers).
configure_diagnostic_logging()
init_sentry()

_slow_request_logger = logging.getLogger("app.perf")
_SLOW_REQUEST_MS = 400


def _routers(
    mcp_connector_enabled: bool,
    truelayer_enabled: bool = TRUELAYER_ENABLED,
    uat_admin_enabled: bool = UAT_ADMIN_ENABLED,
) -> list:
    """The app's full router table. A17: `mcp_router` (F3, the /mcp
    Streamable HTTP connector) and `oauth_router` (F2, its OAuth 2.1
    authorisation server) are only included when the connector is turned on,
    so production ships with them entirely absent (no routes, no OpenAPI
    entries, not merely unauthenticated) per the Finexer compliance answers
    ("planned", not live). A small factory rather than an inline literal so
    tests (tests/test_mcp_connector_flag.py) can build a throwaway app with
    either value of the flag without reloading this module.

    A67 applies the same doctrine to TrueLayer, which is now a UAT-only
    provider: `truelayer.router` (the /auth/truelayer/providers|link|
    callback endpoints) and `webhooks.truelayer_router`
    (POST /webhooks/truelayer/{secret}) are only included outside
    production. Finexer's own webhook lives on `webhooks.router`, which is
    mounted unconditionally, so turning TrueLayer off costs production
    nothing. `truelayer_enabled` defaults to the derived
    `app.core.config.TRUELAYER_ENABLED` but is a parameter for the same
    reason `mcp_connector_enabled` is: tests must be able to force it
    rather than inherit whatever APP_URL the process happens to have (see
    tests/test_truelayer_uat_only.py)."""
    routers = [
        auth.router,
        app_version_router.router,
        accounts_router.router, transactions_router.router, preferences.router,
        push.router, categories.router, analytics.router,
        chat.router, statements.router, investments.router,
        challenges.router, savings_insights.router, savings.router, admin.router,
        manual_accounts.router, profile.router, money_basics.router,
        fuel.router, baskets.router, subscription_router.router, transport.router,
        webhooks.router, goals.router, logos.router, finexer.router,
        income.router,
        behaviour.router,
        companion.router,
        cards.router,
        cycle.router,
        planned.router,
        checkpoints.router,
        card_terms.router,
        debt_plan_router.router,
        grow.router,
        can_i.router,
        commitments.router,
        spend_verdict.router,
        tax.router,
        allocations.router,
        money_shape.router,
        penny_chip.router,
        penny_conversations.router,
        ops.router,
        admin_usage.router,
        admin_allowlist.router,
        ops_people.router,
        api_docs.router,
        ops_people_subscription.router,
        billing_router.router,
        play_billing_router.router,
        broadcast_router.router,
        policy_notices_router.router,
        diagnostics.router,
        filed_transfers.router,
    ]
    if mcp_connector_enabled:
        routers += [mcp_router.router, oauth_router.router]
    if truelayer_enabled:
        routers += [truelayer.router, webhooks.truelayer_router]
    if uat_admin_enabled:
        routers += [uat_trial_reset.router]  # B47
    return routers


def build_app(
    mcp_connector_enabled: bool,
    mcp_only: bool = False,
    truelayer_enabled: bool = TRUELAYER_ENABLED,
    uat_admin_enabled: bool = UAT_ADMIN_ENABLED,
) -> FastAPI:
    """Construct a fresh FastAPI app with the full middleware/router stack,
    parameterized by the MCP connector flag (A17). The module-level `app`
    below is the one production instance, built from
    `app.core.config.MCP_CONNECTOR_ENABLED`; tests
    (tests/test_mcp_connector_flag.py) call this directly with an explicit
    True or False so route-table and middleware assertions never depend on
    whatever happens to be in the process environment when pytest runs
    (`MCP_CONNECTOR_ENABLED` is read from `backend/.env` on UAT, which the
    shared tree loads and a worktree does not, so a test that read the
    module-level constant instead would pass or fail depending on which
    tree it ran in). Callers that also need the middleware's
    `/mcp`-specific branches to match must additionally monkeypatch
    `app.core.auth.MCP_CONNECTOR_ENABLED`, since `auth_middleware` itself is
    one shared function object that reads that flag at call time, not
    something this factory can parameterize per app instance.

    `mcp_only` (F10) builds a connector-only instance: only the oauth and
    mcp routers are mounted (plus `/health`, always added below regardless
    of mode), for a second Railway service on a dedicated `mcp` hostname
    that shares Mongo/Redis with the main app service but never serves the
    app API itself. See DEPLOY.md's "MCP-only service mode". A connector
    with no connector would be pointless, so `mcp_only=True` with
    `mcp_connector_enabled=False` is coerced to enabled here too (the
    module-level instantiation below already gets a pre-coerced value from
    `app.core.config.MCP_CONNECTOR_ENABLED`, see that module's own comment;
    this local coercion is only for callers, like tests, that build an app
    directly with a mismatched pair of flags).
    """
    if mcp_only and not mcp_connector_enabled:
        logging.getLogger("app.startup").warning(
            "build_app(mcp_only=True) called with mcp_connector_enabled=False; "
            "mcp_only implies the connector, treating it as enabled for this instance."
        )
        mcp_connector_enabled = True
    # H164: API introspection (Swagger UI, ReDoc, the schema) is never
    # registered by FastAPI itself. app.routers.api_docs serves /docs, /redoc
    # and /openapi.json to the verified owner session only (404 for everyone
    # else), in every environment. ENABLE_API_DOCS no longer opens them to
    # anyone; it only still gates the dev-only TrueLayer test-callback route.
    built = FastAPI(title="Wealth Dashboard API", docs_url=None, redoc_url=None, openapi_url=None)

    # F8: MCP_ORIGIN is added alongside API_PUBLIC_URL so the connector's
    # dedicated hostname is covered too. Browsers never call /mcp directly
    # (MCP clients aren't the browser's fetch stack), so this is belt and
    # braces rather than load-bearing, but it keeps CORS consistent with
    # every other public origin this backend answers on.
    cors_origins = [APP_URL, API_PUBLIC_URL, MCP_ORIGIN]
    # Capacitor mobile WebView origins (Android WebView with androidScheme
    # "https" reports Origin: https://localhost; some WebViews use the
    # capacitor: scheme).
    cors_origins.append("https://localhost")
    cors_origins.append("capacitor://localhost")
    if os.getenv("DEV_MODE"):
        cors_origins.append("http://localhost:3000")
    # Dedupe while preserving order (APP_URL/API_PUBLIC_URL/MCP_ORIGIN could
    # collide with an explicit env override, or in a future config where
    # they match).
    cors_origins = list(dict.fromkeys(cors_origins))
    built.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        max_age=86400,
    )
    built.add_middleware(GZipMiddleware, minimum_size=1024)
    built.middleware("http")(auth_middleware)

    @built.middleware("http")
    async def _log_slow_requests(request, call_next):
        """Lightweight request timing: logs at WARNING only when a request
        takes longer than 400 ms, staying silent otherwise so it remains a
        no-op signal source rather than request-volume noise. Uses the
        stdlib logging module (no extra handler configured), so it's
        visible under uvicorn's own `--log-level warning` (the systemd
        unit's flag): WARNING is emitted via Python's logging "lastResort"
        handler to stderr regardless of uvicorn's own logger configuration,
        which systemd captures via the journal. Registered after
        auth_middleware so elapsed time reflects route/dependency
        execution, not the cheap token-decode auth check.
        """
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        if elapsed_ms > _SLOW_REQUEST_MS:
            _slow_request_logger.warning(
                "%s %s %s %.0fms",
                request.method, request.url.path, response.status_code, elapsed_ms,
            )
        return response

    # A27: registered LAST, i.e. OUTERMOST — Starlette/FastAPI's
    # `.middleware("http")`/`add_middleware` build an onion where the most
    # recently registered layer runs first on the way in and last on the
    # way out (verified empirically against this exact app: a middleware
    # registered before CORS/auth never saw auth_middleware's own 401s at
    # all, because auth_middleware short-circuits without calling
    # call_next — only a layer registered AFTER it wraps those responses
    # too). Registering this last is what makes it apply to literally
    # every response this process sends: a normal 200, a CORS preflight, a
    # 401 from auth_middleware, a 429 from the rate limiter, a 500. See
    # app.core.security_headers's own module docstring for why this API's
    # CSP can be the strictest possible shape (it never renders HTML for a
    # browser), unlike frontend/next.config.ts's.
    built.middleware("http")(security_headers_middleware)

    # E7: outermost of all, so the per-route latency ring buffer (bounded,
    # in-memory, no bodies or user ids) times every response including
    # auth and rate-limit short-circuits. Pure ASGI, never raises.
    from app.services.health.latency import LatencyMiddleware
    built.add_middleware(LatencyMiddleware)

    # mcp_only mounts ONLY the connector (mcp + oauth routers, which between
    # them also cover the /.well-known/oauth-* discovery paths, see
    # app/routers/oauth.py); the rest of `_routers()` (accounts, profile,
    # can-i, every other app-facing route) never gets built into this
    # instance at all, matching A17's "entirely absent, not merely
    # unauthenticated" doctrine one level further.
    routers = (
        [mcp_router.router, oauth_router.router]
        if mcp_only
        else _routers(mcp_connector_enabled, truelayer_enabled, uat_admin_enabled)
    )
    for router in routers:
        built.include_router(router)

    @built.get("/health")
    async def health():
        if mcp_only:
            return {"status": "ok", "mode": "mcp-only"}
        from app.core.config import FINEXER_API_KEY
        return {
            "status": "ok",
            # A67: "is TrueLayer usable on this deployment", not just "are
            # its credentials present". Production mounts no TrueLayer
            # routes at all (see `_routers`), so reporting `true` there
            # purely because the credentials are still sitting on Railway
            # would be a health check that contradicts the route table.
            "truelayer_configured": truelayer_enabled and bool(TRUELAYER_CLIENT_ID),
            "finexer_configured": bool(FINEXER_API_KEY),
        }

    return built


app = build_app(MCP_CONNECTOR_ENABLED, mcp_only=MCP_ONLY)


def _normalise_index_key(keys) -> list[tuple]:
    """`create_index` accepts either a bare field name (implicit ascending)
    or a list of (field, direction) pairs; `index_information()` always
    reports the list-of-pairs form. Normalise both to the same shape so a
    requested key pattern can be compared against an existing index's."""
    if isinstance(keys, str):
        return [(keys, 1)]
    return [tuple(k) for k in keys]


async def _ensure_subscriptions_provider_index() -> None:
    """C21 (docs/pricing/store-billing-c13.md section 2.1): subscriptions_col
    is one document per (user, provider), so Stripe and Apple can coexist.
    Swaps the old unique index on user_id alone for a unique compound index
    on (user_id, provider). Safe before the data migration has run: a
    document with no provider field indexes as provider null, and one such
    document per user is exactly what the old index already guaranteed.
    The compound index is created FIRST, so there is never a window with no
    uniqueness at all; the old index is dropped only once it exists, and a
    failure to drop is logged, never fatal (_ensure_index's own doctrine)."""
    log = logging.getLogger("app.startup")
    await _ensure_index(subscriptions_col, [("user_id", 1), ("provider", 1)], unique=True)
    await _ensure_index(subscriptions_col, [("provider_subscription_id", 1)])  # B65: trial eligibility by store subscription
    try:
        info = await subscriptions_col.index_information()
        old = info.get("user_id_1")
        if old and old.get("unique") and [k for k, _ in old.get("key", [])] == ["user_id"]:
            await subscriptions_col.drop_index("user_id_1")
            log.info("subscriptions: dropped legacy unique index user_id_1 (C21)")
    except Exception:
        log.exception("subscriptions: could not drop legacy index user_id_1; Apple documents will be rejected until it is dropped")


async def _ensure_index(col, keys, **kwargs) -> None:
    """Create one index without letting a schema hiccup take the whole API
    down at startup. A missing or stale index degrades performance or
    retention, it does not justify refusing to serve — every failure here
    is logged loudly (ERROR, with the collection and index name/keys, so
    it is actionable) and swallowed, never silently dropped and never
    fatal.

    One failure mode gets more than a log line: IndexOptionsConflict
    (Mongo error code 85, "an equivalent index already exists with a
    different name and options") means an index on this EXACT key
    pattern already exists under different options. That happened for
    real: an earlier version of the B20 broadcasts index block asked for
    two separate indexes on `broadcasts.created_at` under different
    names, which Mongo always rejects this way, and the first deploy of
    that collection crash-looped the API 8 times before the bad merge was
    rolled back, leaving a stale plain index behind on the (empty)
    collection. Reconciled automatically here: find the existing index(es)
    on this precise key pattern (never a broader sweep of the collection's
    OTHER indexes), drop them by name, and create the intended one in
    their place.
    """
    log = logging.getLogger("app.startup")
    name = kwargs.get("name")
    try:
        await col.create_index(keys, **kwargs)
        return
    except OperationFailure as e:
        if e.code != 85:  # not IndexOptionsConflict — nothing to reconcile
            log.error(
                "index creation failed for %s on %s (%r): %s",
                name or keys, col.name, keys, e,
            )
            return
    except Exception as e:
        log.error(
            "index creation failed for %s on %s (%r): %s",
            name or keys, col.name, keys, e, exc_info=True,
        )
        return

    # Only reached after an IndexOptionsConflict above.
    try:
        target_key = _normalise_index_key(keys)
        existing = await col.index_information()
        stale = [
            idx_name for idx_name, spec in existing.items()
            if idx_name != "_id_"
            and idx_name != name
            and _normalise_index_key(spec.get("key") or []) == target_key
        ]
        for idx_name in stale:
            await col.drop_index(idx_name)
        log.error(
            "index conflict on %s (%r): dropped stale index(es) %s, recreating as %s",
            col.name, keys, stale, name or keys,
        )
        await col.create_index(keys, **kwargs)
    except Exception as e:
        log.error(
            "index reconciliation failed for %s on %s (%r): %s",
            name or keys, col.name, keys, e, exc_info=True,
        )


@app.on_event("startup")
async def _check_category_icon_manifest():
    """H158: a missing or invalid category icon manifest aborts start-up
    loudly instead of failing GET /categories with a 500 on every request."""
    from app.services.category_icons import check_manifest
    check_manifest()


@app.on_event("startup")
async def _forbid_model_passes_in_api():
    """E18: the cashflow compute's model passes (recurring judge, AI
    recurring predictor, income payer judge) run only in the arq worker. In
    this process a compute uses cached verdicts and enqueues the worker."""
    from app.services.recurring_judge import forbid_model_calls
    forbid_model_calls()


@app.on_event("startup")
async def _create_indexes():
    # A193: the Finexer callback can look a consent up by our `state` alone
    # (a return with no fx_consent) on an unauthenticated route. Plain and not
    # unique: nothing guarantees uniqueness, and a partial index would not be
    # chosen for an equality query by the planner.
    await _ensure_index(finexer_consents_col, "state", name="finexer_consents_state")
    await _ensure_index(transactions_col, "account_id")
    await _ensure_index(transactions_col, "date")
    await _ensure_index(transactions_col, "user_id")
    # A204: bank_txn_id match and the alias skip, both per account.
    await _ensure_index(transactions_col, [("account_id", 1), ("bank_txn_id", 1)], sparse=True, name="txn_account_bank_txn_id")
    await _ensure_index(transactions_col, [("account_id", 1), ("finexer_aliases", 1)], sparse=True, name="txn_account_aliases")
    # Compound indexes for the paginated per-account list (filter + sort in one)
    # and the cross-account queries (user_id + date range).
    await _ensure_index(transactions_col, [("account_id", 1), ("user_id", 1), ("date", -1)])
    await _ensure_index(transactions_col, [("user_id", 1), ("date", -1)])
    # ENGINE.md "Identity" stage — the similar-endpoint's primary lookup path
    # (an exact equality match on merchant_key), so it's an index hit rather
    # than the regex-prefix scan kept only as a fallback for rows missing the
    # field.
    await _ensure_index(transactions_col, [("user_id", 1), ("merchant_key", 1), ("transaction_type", 1)])
    # G442: the own-transfer judge reads every verdict for one user at once.
    from app.db.collections import own_transfer_judgements_col, payment_links_col
    await _ensure_index(own_transfer_judgements_col, [("user_id", 1), ("kind", 1), ("verdict", 1)],
                        name="own_transfer_judgements_user_kind_verdict")
    # G540: shadow payment_link records, one per transaction, per user.
    await _ensure_index(payment_links_col, [("user_id", 1), ("txn_id", 1)], unique=True, name="payment_links_user_txn")
    await _ensure_index(payment_links_col, [("user_id", 1), ("kind", 1)], name="payment_links_user_kind")
    await _ensure_index(yapily_transactions_col, [("account_id", 1), ("user_id", 1), ("date", -1)])
    await _ensure_index(yapily_transactions_col, [("user_id", 1), ("date", -1)])
    await _ensure_index(statement_transactions_col, [("account_id", 1), ("user_id", 1), ("date", -1)])
    await _ensure_index(statement_transactions_col, [("user_id", 1), ("date", -1)])
    # G270: shared instrument prices. One doc per instrument, _id is the key.
    await _ensure_index(
        instrument_prices_col, "isin", name="instrument_isin_unique", unique=True,
        partialFilterExpression={"isin": {"$type": "string"}},
    )
    await _ensure_index(instrument_prices_col, "ticker", name="instrument_ticker")
    await _ensure_index(instrument_prices_col, "fetched_at", name="instrument_fetched_at")
    # B48: shared savings-tip research. _id is the key; fetched_at orders reads.
    await _ensure_index(tip_research_col, "fetched_at", name="tip_research_fetched_at")
    # G316: shared vendor directory (one row per shared merchant_key), the
    # per-user match results, and the TTL'd in-flight lookup claims.
    await _ensure_index(vendors_col, "merchant_key", unique=True, name="vendors_merchant_key_unique")
    await _ensure_index(vendors_col, "looked_up_at", name="vendors_looked_up_at")
    await _ensure_index(user_vendor_categories_col, [("user_id", 1), ("merchant_key", 1)],
                        unique=True, name="user_vendor_categories_user_key_unique")
    await _ensure_index(vendor_claims_col, "expires_at", expireAfterSeconds=0, name="vendor_claims_expires_at")
    await _ensure_index(investment_holdings_col, "instrument_key", name="holding_instrument_key")
    await _ensure_index(investment_holdings_col, "account_id", name="holding_account_id")
    # G271: daily valuation snapshots, read per account in date order
    await _ensure_index(investment_valuations_col, [("account_id", 1), ("date", 1)], name="valuation_account_date")
    await _ensure_index(investment_valuations_col, "user_id", name="valuation_user_id")
    # E10: runtime settings audit trail, read per key newest first.
    await _ensure_index(settings_audit_col, [("key", 1), ("at", -1)], name="settings_audit_key_at")
    # E12: People page audit trail, read newest first.
    await _ensure_index(ops_audit_col, [("at", -1)], name="ops_audit_at")
    await _ensure_index(accounts_col, "connection_id")
    await _ensure_index(accounts_col, "user_id")
    await _ensure_index(connections_col, "user_id")
    await _ensure_index(preferences_col, "user_id", unique=True)
    await _ensure_index(chat_sessions_col, "user_id")
    await _ensure_index(chat_sessions_col, [("created_at", 1)], expireAfterSeconds=604800)
    await _ensure_index(episodic_memory_col, "user_id", unique=True)
    await _ensure_index(user_categories_col, "user_id", unique=True)
    await _ensure_index(budgets_col, [("user_id", 1), ("region", 1)], unique=True)
    await _ensure_index(savings_insights_col, "expires_at", expireAfterSeconds=0, sparse=True)
    await _ensure_index(savings_insights_col, [("user_id", 1), ("category", 1)])
    await _ensure_index(savings_labels_col, [("user_id", 1), ("merchant_key", 1)], unique=True)
    await _ensure_subscriptions_provider_index()
    await _ensure_index(subscription_usage_col, [("user_id", 1), ("year_month", 1)], unique=True)
    # Statements-tier upload cap (app.core.subscription check_statement_upload_allowed).
    await _ensure_index(statement_uploads_col, [("user_id", 1), ("year_month", 1)])
    await _ensure_index(cashflow_cache_col, "computed_at")
    await _ensure_index(webhook_events_col, [("status", 1), ("received_at", 1)])
    # TTL: auto-delete webhook event logs after 30 days
    try:
        await webhook_events_col.drop_index("received_at_1")
    except Exception:
        pass
    await _ensure_index(webhook_events_col,
        "received_at", expireAfterSeconds=30 * 24 * 3600, name="webhook_ttl"
    )
    # A167: idempotency on the provider's event id (insert-if-absent). Partial,
    # so TrueLayer events and Finexer events without an id never collide.
    await _ensure_index(
        webhook_events_col, [("provider", 1), ("event_id", 1)], unique=True,
        name="webhook_event_id_unique",
        partialFilterExpression={"event_id": {"$type": "string"}},
    )
    from app.services.finexer_webhooks import log_signing_status
    log_signing_status()
    await _ensure_index(checkpoints_col, [("user_id", 1), ("status", 1), ("period_end", 1)])
    await _ensure_index(checkpoints_col, [("user_id", 1), ("ref", 1), ("period_end", 1)])
    await _ensure_index(category_intent_col,
        [("user_id", 1), ("category", 1), ("period_end", 1)], unique=True
    )
    await _ensure_index(commitments_col, [("user_id", 1), ("status", 1)])
    # G475: one ACTIVE repayment plan per card, enforced by the database as well
    # as the endpoint, so two quick saves cannot both land.
    await _ensure_index(
        commitments_col, [("user_id", 1), ("card_account_id", 1)],
        unique=True, name="one_active_card_plan_per_card",
        partialFilterExpression={"plan_kind": "card_repayment", "status": "active"},
    )
    await _ensure_index(allocations_col, [("user_id", 1), ("active", 1)])
    # Penny Agent Mode v1 — 15-minute proposal TTL (owner decision,
    # 2026-08-30, see PENNY_TOOLS.md). expires_at is set at creation time
    # (app.services.penny_tools._create_proposal); Mongo reaps the doc
    # itself once it's past that instant, no separate sweep job needed.
    await _ensure_index(penny_proposals_col, [("user_id", 1), ("_id", 1)])
    await _ensure_index(penny_proposals_col, "expires_at", expireAfterSeconds=0)
    # G248: Penny chat history. Newest-first list per user, and a TTL on the
    # last message time that matches PRIVACY.md's chat-session retention.
    await _ensure_index(penny_conversations_col, [("user_id", 1), ("updated_at", -1)])
    await _ensure_index(
        penny_conversations_col, "updated_at",
        expireAfterSeconds=PENNY_CONVERSATION_RETENTION_SECONDS,
    )
    # ENGINE.md "The One Stream Rule" — the uniform teaching-event feed.
    await _ensure_index(teaching_events_col, [("user_id", 1), ("created_at", -1)])
    # Append-only event log with no consumer/rollup yet — TTL bounds growth
    # (365d retention) rather than letting it accumulate forever.
    await _ensure_index(teaching_events_col, [("created_at", 1)], expireAfterSeconds=31536000)
    # G453 keeps retry and Undo receipts for a week. The payment categories
    # and any active future rule have their own durable records.
    await _ensure_index(scoped_correction_operations_col, "created_at", expireAfterSeconds=7 * 86400)
    # Response cache (app/services/response_cache.py) — one entry per
    # (user_id, name); TTL is the 6h safety bound described there.
    # user_data_version_col needs no explicit index: `_id` (uid) already has
    # Mongo's automatic primary-key index.
    await _ensure_index(response_cache_col, [("user_id", 1), ("name", 1)], unique=True)
    await _ensure_index(response_cache_col,
        "computed_at", expireAfterSeconds=6 * 3600, name="response_cache_ttl"
    )
    # F3 /mcp connector audit log (app/routers/mcp.py) — GET /mcp/audit's
    # per-user, per-month read.
    await _ensure_index(mcp_calls_col, [("user_id", 1), ("year_month", 1)])
    # F14: TTL — rows older than MCP_AUDIT_TTL_DAYS (default 90) are
    # reaped automatically. The monthly allowance does NOT depend on this
    # collection's row count any more (see mcp_call_counters_col above),
    # so expiry here only ever affects the audit log a user can browse,
    # never their usage total.
    await _ensure_index(mcp_calls_col,
        "ts", expireAfterSeconds=MCP_AUDIT_TTL_DAYS * 24 * 3600, name="mcp_audit_ttl"
    )
    # F14: GET /mcp/audit's cursor-paginated full-log page sorts by
    # `(ts desc, _id desc)` scoped to one user, with or without a
    # `year_month` filter (see get_mcp_audit's "month=all" shape) — the
    # (user_id, year_month) index above only helps the exact-month case and
    # cannot serve the sort, which would otherwise force an in-memory sort
    # or (for month=all) a full collection scan. This index lets Mongo
    # narrow to the user via the prefix and walk `ts` already in the
    # required order for every shape of the query.
    await _ensure_index(mcp_calls_col,
        [("user_id", 1), ("ts", -1)], name="mcp_audit_user_ts"
    )
    # F14: durable per-(user_id, year_month) call counter backing the
    # monthly MCP allowance (app.core.subscription._mcp_call_count),
    # immune to the mcp_calls_col TTL above.
    await _ensure_index(mcp_call_counters_col, [("user_id", 1), ("year_month", 1)], unique=True)
    # F2 OAuth 2.1 authorisation server (app/routers/oauth.py). Codes and
    # tokens each TTL themselves out via their own `expires_at` (revocation
    # is an application-level flag, not what reaps the doc — a revoked
    # token still disappears naturally once it would have expired anyway).
    await _ensure_index(oauth_codes_col, "expires_at", expireAfterSeconds=0)
    await _ensure_index(oauth_tokens_col, "expires_at", expireAfterSeconds=0)
    # F31 (F26-L1): registrations that never obtained a code or token expire
    # via `unused_expires_at`, which is unset the moment one is issued (docs
    # without the field, i.e. every client that has been used, never expire).
    # `registration_key` is the identical-registration identity; unique so
    # concurrent identical registrations collapse to one document.
    await _ensure_index(oauth_clients_col, "unused_expires_at", expireAfterSeconds=0)
    await _ensure_index(
        oauth_clients_col, "registration_key", unique=True,
        partialFilterExpression={"registration_key": {"$type": "string"}},
    )
    # GET /oauth/connections' per-user, per-client rollup.
    await _ensure_index(oauth_tokens_col, [("uid", 1), ("client_id", 1)])
    # Revocation cascades ("the family") and the code-reuse cascade walk
    # these two.
    await _ensure_index(oauth_tokens_col, "pair_id")
    await _ensure_index(oauth_tokens_col, "origin_code_hash")
    # A84: session-revocation tombstones self-reap once no token they could
    # still be catching is unexpired (app.core.session_revocation).
    await _ensure_index(session_tombstones_col, "expires_at", expireAfterSeconds=0)
    # A197: codes reap themselves at expiry; audit rows after 90 days.
    await _ensure_index(email_signin_codes_col, "expires_at", expireAfterSeconds=0, name="email_signin_codes_expires_at")
    await _ensure_index(email_signin_audit_col, "at", expireAfterSeconds=90 * 24 * 3600, name="email_signin_audit_at_ttl")
    # A106: orphaned-revocation markers — retry_orphaned_revocations walks
    # every live marker (no filter, so no query index is needed for that),
    # but a plain index on `failed_at` lets an ops query/alert sort by how
    # long a marker has been pending without a collection scan. Idempotency
    # is `_id == consent_id` itself (Mongo's automatic primary-key index),
    # not this index — one marker per consent, never one per attempt.
    await _ensure_index(orphaned_revocations_col, "failed_at")
    # D5 in-app sign-up allow list (app/core/allowlist.py) — `key` is the
    # Gmail-dot-insensitive lookup every sign-in queries by, unique so a
    # re-invite is always an update, never a duplicate doc.
    await _ensure_index(allowed_signups_col, "key", unique=True)
    # B5 Stripe billing — one customer doc per user, and the webhook
    # idempotency ledger keyed on Stripe's own event id.
    await _ensure_index(billing_customers_col, "user_id", unique=True)
    await _ensure_index(billing_customers_col, "stripe_customer_id", unique=True, sparse=True)
    await _ensure_index(billing_events_col, "event_id", unique=True)
    # C24 Google Play: one document per purchase token, one account id per user.
    await _ensure_index(play_purchases_col, "purchase_token", unique=True)
    await _ensure_index(play_purchases_col, "user_id")
    await _ensure_index(play_account_ids_col, "user_id", unique=True)
    await _ensure_index(play_account_ids_col, "account_id", unique=True)
    # C21 S1: one pack grant per store transaction, enforced by the database.
    from app.db.collections import mcp_call_packs_col, penny_topups_col
    for _pack_col in (penny_topups_col, mcp_call_packs_col):
        await _ensure_index(
            _pack_col, [("provider", 1), ("store_transaction_id", 1)], unique=True,
            partialFilterExpression={"store_transaction_id": {"$type": "string"}},
            name="store_transaction_unique",
        )
    await _ensure_index(apple_account_tokens_col, "user_id", unique=True)
    await _ensure_index(apple_account_tokens_col, "app_account_token", unique=True)
    # B20 admin broadcasts. One index on `created_at`, not two: a TTL
    # index is still an ordinary ascending btree index on that field, so
    # it already serves the /ops history list's `.sort("created_at", -1)`
    # as well as the 365-day retention bound (long enough to investigate
    # a mistake, not kept forever, see app/db/collections.py). A second,
    # unnamed plain index on the SAME key used to sit here too — Mongo
    # rejects that as IndexOptionsConflict (two indexes can't share a key
    # pattern under different names/options), which took the API down at
    # the first deploy of this collection (see B20 incident notes). Do
    # not add a second index on this key again.
    await _ensure_index(broadcasts_col,
        "created_at", expireAfterSeconds=365 * 24 * 3600, name="broadcast_ttl"
    )
    # Per-recipient receipts: GET /offers reads unread ones for one user,
    # and app.services.broadcast.send_broadcast relies on `_id`'s own
    # automatic uniqueness ("{broadcast_id}:{user_id}") for its
    # per-recipient idempotency guard, so no extra unique index is needed
    # for that. Same TTL bound as broadcasts_col above.
    await _ensure_index(broadcast_receipts_col, [("user_id", 1), ("read_at", 1)])
    await _ensure_index(policy_notice_receipts_col, [("user_id", 1), ("notice_id", 1)])
    await _ensure_index(policy_notices_col, [("published_at", -1)])
    await _ensure_index(broadcast_receipts_col,
        "sent_at", expireAfterSeconds=365 * 24 * 3600, name="broadcast_receipts_ttl"
    )
    # B18: daily Safe-to-Spend history snapshot — one doc per (user, day),
    # so "what changed and why" about the headline figure is answerable
    # after the fact. TTL mirrors mcp_calls_col's F14 bound (see
    # SAFE_TO_SPEND_HISTORY_TTL_DAYS's own comment in app/core/config.py).
    await _ensure_index(safe_to_spend_history_col,
        [("user_id", 1), ("date", 1)], unique=True, name="safe_to_spend_history_user_date"
    )
    await _ensure_index(safe_to_spend_history_col,
        "computed_at", expireAfterSeconds=SAFE_TO_SPEND_HISTORY_TTL_DAYS * 24 * 3600,
        name="safe_to_spend_history_ttl",
    )
    # A28: bot-credential use audit (app.core.bot_credentials.record_use).
    # 180 days (double mcp_calls_col's F14 bound) — this is a security
    # audit trail for a small number of privileged, low-volume routes, not
    # a per-user data collection, so a longer retention is cheap and more
    # useful for after-the-fact review.
    await _ensure_index(bot_credential_uses_col,
        [("bot_name", 1), ("ts", -1)], name="bot_credential_uses_name_ts"
    )
    await _ensure_index(bot_credential_uses_col,
        "ts", expireAfterSeconds=180 * 24 * 3600, name="bot_credential_uses_ttl",
    )
    # A32: unresolved bot-token attempts (app.core.bot_credentials.
    # record_unknown_attempt) — one aggregated row per (day, source IP), so
    # this index is really just the TTL bound; there's no per-name lookup
    # index to add since there's no name, only a source IP. Same 90-day
    # bound as the MCP connector's own audit log (MCP_AUDIT_TTL_DAYS),
    # unlike bot_credential_uses_col's 180-day bound above, because this
    # collection carries no resolved-credential accountability trail worth
    # a longer window, only a probing signal.
    await _ensure_index(bot_credential_unknown_col,
        "last_seen", expireAfterSeconds=BOT_CREDENTIAL_UNKNOWN_TTL_DAYS * 24 * 3600,
        name="bot_credential_unknown_ttl",
    )


async def _acquire_migration_lock() -> bool:
    """One worker runs startup migrations; others skip. Lock self-expires."""
    from datetime import datetime, timedelta
    from app.db.collections import locks_col
    now = datetime.utcnow()
    result = await locks_col.find_one_and_update(
        {"_id": "startup_migrations",
         "$or": [{"acquired_at": {"$lt": now - timedelta(seconds=60)}},
                 {"acquired_at": {"$exists": False}}]},
        {"$set": {"acquired_at": now}},
        upsert=False,
    )
    if result is not None:
        return True
    try:
        await locks_col.insert_one({"_id": "startup_migrations", "acquired_at": now})
        return True
    except Exception:  # duplicate key — another worker holds a fresh lock
        return False


@app.on_event("startup")
async def _migrate():
    # F10: an MCP-only instance serves only the connector, never the app
    # routes these one-time migrations/backfills and cache seeds exist for
    # (user_id backfill, category-kind migration, subscription seeding,
    # stale-connection/Yapily cleanup, cashflow cache warm-up, penny top-up
    # pack migration). The main app service still runs this on every boot
    # and covers the shared Mongo, so skipping it here is safe, not a
    # missed migration — see app.main's module docstring / DEPLOY.md's
    # "MCP-only service mode". Index creation (`_create_indexes` above)
    # still runs unconditionally: it's idempotent and cheap, and the
    # connector reads the same collections.
    if MCP_ONLY:
        return
    if not await _acquire_migration_lock():
        return
    email = "kevin.maingi12@gmail.com"
    for col in [connections_col, accounts_col, transactions_col]:
        await col.update_many({"user_id": {"$exists": False}}, {"$set": {"user_id": email}})
    await preferences_col.update_one(
        {"user_id": email, "pay_period_config": {"$exists": False}},
        {"$set": {"pay_period_config": {"type": "last_friday"}}},
        upsert=False,
    )
    asyncio.create_task(_encrypt_plaintext_tokens())
    asyncio.create_task(_migrate_category_kinds_and_icons())
    asyncio.create_task(_migrate_mortgage_car_finance_categories())
    asyncio.create_task(_fix_all_users_categories())
    asyncio.create_task(_seed_subscriptions())
    asyncio.create_task(_cleanup_stale_connections())
    asyncio.create_task(_cleanup_stale_yapily_data())
    asyncio.create_task(_seed_cashflow_cache())
    asyncio.create_task(_migrate_penny_topup_packs())
    asyncio.create_task(_seed_mcp_call_counters())
    asyncio.create_task(_migrate_bot_credential_expiry())


_health_sampler_task: "asyncio.Task | None" = None


@app.on_event("startup")
async def _start_health_sampler():
    """E7: write an `api_latency` trend sample every 5 minutes. The ring
    buffer lives in this process, so the worker's cron cannot sample it.
    Off for the MCP-only instance and when HEALTH_API_SAMPLER=0. Never
    blocks or fails start-up."""
    global _health_sampler_task
    if MCP_ONLY or (os.getenv("HEALTH_API_SAMPLER") or "1").strip() == "0":
        return
    try:
        from app.db.collections import db, health_samples_col
        from app.db.collections import error_types_seen_col
        from app.services.health import ApiLatencyCollector, alerts, error_types, samples
        await samples.ensure_collection(db)
        await error_types.ensure_indexes(error_types_seen_col)
        error_types.install()      # E8: exception class names only, for the new-error-type alert
        _health_sampler_task = asyncio.create_task(
            samples.api_sampler_loop([ApiLatencyCollector()], health_samples_col, after=alerts.after_api_sample)
        )
    except Exception as exc:
        logging.getLogger(__name__).warning("health sampler not started: %s", type(exc).__name__)


@app.on_event("shutdown")
async def _stop_health_sampler():
    if _health_sampler_task is not None:
        _health_sampler_task.cancel()


async def _encrypt_plaintext_tokens():
    """One-time: encrypt any bank tokens still stored as plaintext."""
    from app.core.crypto import encrypt_token, is_encrypted
    count = 0
    async for conn in connections_col.find({"access_token": {"$exists": True}}):
        update = {}
        for field in ("access_token", "refresh_token"):
            val = conn.get(field)
            if val and not is_encrypted(val):
                update[field] = encrypt_token(val)
        if update:
            await connections_col.update_one({"_id": conn["_id"]}, {"$set": update})
            count += 1
    if count:
        print(f"[startup] encrypted tokens on {count} connections")


async def _migrate_category_kinds():
    """One-time: upgrade user_categories from [str] to [{name, kind}]."""
    from app.services.categories import migrate_category_kinds
    stats = await migrate_category_kinds()
    if stats["upgraded"]:
        print(f"[startup] category kinds migrated: {stats}")


async def _migrate_category_icons():
    """G450: fill missing custom category icon metadata once kinds are stable."""
    from app.services.categories import migrate_category_icons
    stats = await migrate_category_icons()
    if stats["upgraded"]:
        print(f"[startup] category icons backfilled: {stats}")


async def _migrate_category_kinds_and_icons():
    """Keep both array migrations ordered, so they never race one document."""
    await _migrate_category_kinds()
    await _migrate_category_icons()


async def _migrate_mortgage_car_finance_categories():
    """One-time: G39 added the Mortgage/Car finance built-ins -- move any
    existing Bills/Other transaction their (now-shared) trigger keywords
    match. See app.services.categorisation.migrate_mortgage_car_finance_categories."""
    from app.services.categorisation import migrate_mortgage_car_finance_categories
    stats = await migrate_mortgage_car_finance_categories()
    if stats["updated"]:
        print(f"[startup] mortgage/car finance categories migrated: {stats}")
        for uid in stats["user_ids"]:
            await data_version.bump(uid)


async def _fix_all_users_categories():
    user_ids = await transactions_col.distinct("user_id")
    for uid in user_ids:
        if not uid:
            continue
        needs_fix = await transactions_col.count_documents({
            "user_id": uid, "custom_category": None,
            "$or": [{"category": None}, {"category": {"$in": list(RAW_TRUELAYER_CATEGORIES) + ["Other"]}}],
        })
        if needs_fix > 0:
            await apply_rules_bulk(uid)
            # Startup migration — categories changed under this user without
            # anything else invalidating their cached responses.
            await data_version.bump(uid)


async def _cleanup_stale_yapily_data():
    """Remove yapily_accounts and yapily_transactions for users with no active Yapily consent.

    These are orphaned records from past Yapily connections that were later replaced by
    TrueLayer. They cause phantom duplicate accounts on the accounts page and confuse the
    delete logic (delete_account finds the Yapily copy first, leaving the TrueLayer copy).
    """
    user_ids = await yapily_accounts_col.distinct("user_id")
    for uid in user_ids:
        if not uid:
            continue
        has_consent = await yapily_consents_col.count_documents(
            {"user_id": uid, "status": "AUTHORIZED"}
        )
        if has_consent == 0:
            accts = await yapily_accounts_col.delete_many({"user_id": uid})
            txns  = await yapily_transactions_col.delete_many({"user_id": uid})
            if accts.deleted_count:
                print(f"[startup] cleaned {accts.deleted_count} stale yapily accounts "
                      f"and {txns.deleted_count} transactions for {uid}")


async def _cleanup_stale_connections():
    """Delete pending TrueLayer OAuth records older than 2 hours that never
    completed, plus completed connections superseded by a reconnect."""
    from datetime import datetime, timedelta
    from app.services.truelayer_sync import cull_orphaned_connections
    cutoff = datetime.utcnow() - timedelta(hours=2)
    result = await connections_col.delete_many({
        "access_token": {"$exists": False},
        "created_at":   {"$lt": cutoff},
    })
    if result.deleted_count:
        print(f"[startup] cleaned up {result.deleted_count} stale pending connections")
    culled = await cull_orphaned_connections()
    if culled:
        print(f"[startup] culled {culled} superseded connections")


async def _seed_cashflow_cache():
    """Populate cashflow cache for any user who has none yet.

    Deliberately ONLY users with no doc at all: this runs on the API's
    single event loop, and a recompute blocks it for over a second per
    user. The deploy-time refresh of docs written by an older engine build
    (G159) lives in the worker instead, `app.workers.sync_worker._on_startup`
    calling `app.services.derived_caches.refresh_stale_cashflow_caches`,
    which also covers the no-doc case; this seed stays for an environment
    running the API without a worker."""
    from app.routers.analytics import compute_and_cache_cashflow
    user_ids = await transactions_col.distinct("user_id")
    for uid in user_ids:
        if not uid:
            continue
        existing = await cashflow_cache_col.find_one({"_id": uid}, {"_id": 1})
        if not existing:
            await compute_and_cache_cashflow(uid)


async def _migrate_penny_topup_packs():
    """One-time (B11): backfill legacy `penny_topups` docs — inserted back
    when a top-up was a single £2.99/100-message row that expired at month
    end — to the pack shape (`pack_id`, `remaining`, `expires_at`,
    `settled_months`) that `app.core.subscription.penny_allowance`'s
    draw-down logic now expects. Idempotent: only touches docs missing
    `expires_at`, matched by `_id` on each write, so a second run finds
    nothing left to do.

    `purchased_at` for a doc that never recorded it falls back to its
    ObjectId's own embedded creation time (`ObjectId.generation_time`)
    rather than "now" — using "now" would give an old top-up a fresh 90-day
    life it never had, letting a stale pack draw down long after a real
    purchase that old would have expired."""
    from datetime import datetime, timedelta, timezone
    from bson import ObjectId
    from app.core.subscription import PENNY_TOPUP_LIFETIME_DAYS
    from app.db.collections import penny_topups_col

    count = 0
    async for doc in penny_topups_col.find({"expires_at": {"$exists": False}}):
        purchased_at = doc.get("purchased_at")
        if not purchased_at:
            oid = doc.get("_id")
            purchased_at = oid.generation_time if isinstance(oid, ObjectId) else datetime.now(timezone.utc)
        update = {
            "remaining":      doc.get("remaining", doc.get("messages", 0)),
            "purchased_at":   purchased_at,
            "expires_at":     purchased_at + timedelta(days=PENNY_TOPUP_LIFETIME_DAYS),
            "pack_id":        doc.get("pack_id") or ("admin" if doc.get("source") == "admin" else "legacy"),
            "settled_months": doc.get("settled_months", []),
        }
        await penny_topups_col.update_one({"_id": doc["_id"]}, {"$set": update})
        count += 1
    if count:
        print(f"[startup] migrated {count} legacy penny_topups docs to the B11 pack shape")


async def _seed_mcp_call_counters():
    """One-time (F14): backfill `mcp_call_counters_col` from `mcp_calls_col`
    row counts, once per (user_id, year_month) pair, so usage already
    accumulated before this migration ran is not lost once the TTL index
    (F14) starts expiring rows older than MCP_AUDIT_TTL_DAYS. Idempotent
    via $setOnInsert: a (user, month) pair that already has a counter doc
    (from a prior run of this migration, or a live increment from
    app.routers.mcp._write_audit) is left untouched, so re-running this on
    every boot is safe and a second run seeds nothing new."""
    from datetime import datetime, timezone
    from app.db.collections import mcp_call_counters_col

    now = datetime.now(timezone.utc)
    seeded = 0
    async for row in mcp_calls_col.aggregate([
        {"$group": {"_id": {"user_id": "$user_id", "year_month": "$year_month"}, "count": {"$sum": 1}}},
    ]):
        uid = row["_id"].get("user_id")
        ym = row["_id"].get("year_month")
        if not uid or not ym:
            continue
        result = await mcp_call_counters_col.update_one(
            {"user_id": uid, "year_month": ym},
            {"$setOnInsert": {
                "user_id": uid, "year_month": ym, "count": row["count"],
                "updated_at": now, "seeded_from_rows": True,
            }},
            upsert=True,
        )
        if result.upserted_id is not None:
            seeded += 1
    if seeded:
        print(f"[startup] seeded {seeded} mcp_call_counters docs from existing rows")


async def _migrate_bot_credential_expiry():
    """One-time (A32): backfill `expires_at` onto any `bot_credentials_col`
    row that predates this field — every credential minted before this
    migration shipped had none, only manual revocation, which is the exact
    "lives forever unless a human remembers to revoke it" bug A32 exists
    to close.

    The backfilled value is `now + BOT_CREDENTIAL_DEFAULT_TTL_DAYS`
    (app.core.bot_credentials.default_expiry()), i.e. the clock starts
    from THIS migration running, not from the credential's own
    `created_at`. Anchoring to `created_at` instead would mean an old
    enough credential could already be in the past the moment this code
    deploys, expiring — and locking out — whatever is using it mid-flight
    with no warning. Anchoring to "now" gives every legacy credential a
    full, fresh grace window (as of 2026-09-14 there are zero rows in this
    collection on the live database, so this is a precaution for whenever
    the first one is minted under the old, pre-A32 shape, not a fix for
    anything currently in production — checked read-only via
    `bot_credentials_col.count_documents({})` before writing this). The
    alternative of leaving `expires_at` unset forever was rejected because
    that's silently eternal, i.e. the original bug; the alternative of
    expiring instantly was rejected because that risks a live outage for
    no attacker-facing benefit — see `resolve_bot_credential`'s own
    docstring for how a still-unmigrated (momentarily missing) field is
    treated in the meantime.

    Idempotent: only touches rows where `expires_at` doesn't exist yet, so
    a credential that already has one (freshly minted, or already
    migrated on a previous boot) is never touched again — in particular
    this never pushes an already-expired-on-purpose credential's clock
    back out."""
    from app.core.bot_credentials import default_expiry

    result = await bot_credentials_col.update_many(
        {"expires_at": {"$exists": False}},
        {"$set": {"expires_at": default_expiry()}},
    )
    if result.modified_count:
        print(f"[startup] backfilled expires_at on {result.modified_count} legacy bot credential(s)")


async def _seed_subscriptions():
    """Seed subscription tiers for all known users. Idempotent — skips existing docs."""
    from datetime import datetime, timezone
    from app.core.config import PRIMARY_EMAIL
    from app.db.collections import allowed_signups_col

    FREE_USERS = {"mbithi.maingi12@gmail.com"}

    try:
        docs = await allowed_signups_col.find({"status": "invited"}).to_list(None)
    except Exception:
        logging.getLogger(__name__).warning("_seed_subscriptions: allow-list read failed; seeding the owner only")
        docs = []
    emails = {PRIMARY_EMAIL} | {(d.get("email") or "").strip().lower() for d in docs if d.get("email")}

    for email in sorted(emails):
        existing = await subscriptions_col.find_one({"user_id": email})
        if existing:
            continue
        tier = "free" if email in FREE_USERS else "premium"
        await subscriptions_col.insert_one({
            "user_id":    email,
            "provider":   "stripe",
            "tier":       tier,
            "status":     "active",
            "managed_by": "manual",
            "started_at": datetime.now(timezone.utc),
            "expires_at": None,
        })
