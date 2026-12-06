"""Stripe billing routes (B5): checkout, customer portal, status, and the
webhook receiver. BILLING_ENABLED is derived from whether a Stripe secret
key and every required price id are configured (app/core/config.py) —
B31 (2026-09-14) found this is already true wherever a Stripe test-mode
key and price table are set, including this codebase's own shared
environment, so /billing/checkout and /billing/portal are not a
theoretical "once billing goes live" concern. See app/services/billing.py
for the full doctrine.

B31 also added _reject_native_platform: a server-side backstop behind the
client-side native purchase gate (B26). See that function's own comment
for what signal it checks, how strong a guarantee it is, and why an
absent signal is treated as web rather than refused.

POST /webhooks/stripe is public (the app-wide auth middleware exempts any
path starting with "/webhooks/", see app/core/auth.py) and rate-limited the
same way, matching the TrueLayer/Finexer receivers in
app/routers/webhooks.py. It is defined here rather than in that file
because this whole feature (checkout, portal, webhook) ships and is
reasoned about together.

Registered in app.main._routers only, like every other non-MCP router —
mcp_only mode (app.main.build_app) bypasses _routers() entirely and never
sees this module."""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.auth import current_user
from app.core.config import APP_URL, BILLING_ENABLED
from app.core.subscription import SUBSCRIPTION_PERIODS_ENABLED, SUBSCRIPTION_TRIAL_PERIODS
from app.services import billing as billing_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["billing"])


def _require_billing_live() -> None:
    if not BILLING_ENABLED:
        raise HTTPException(
            status_code=503,
            detail={"code": "BILLING_NOT_LIVE", "message": "Billing is not live yet."},
        )


# B31: the native purchase gate (B26) is entirely client-side —
# frontend/lib/nativeAuth.ts's canPurchaseInApp() hides every purchase
# button on a Capacitor build because Apple and Google require digital
# goods to go through their own in-app purchase systems, and this app has
# no IAP integration on either platform. Apple and Google review the
# client UI, not raw API calls, so a server-side check here is defence in
# depth, not the live control — but with nothing at all server-side, a
# regression, a stale cached bundle, or a webview edge case would reopen a
# route straight to Stripe with no backstop and no way to notice.
#
# The only platform signal the server can see today is one the client
# chooses to send: `X-Client-Platform`, set by frontend/lib/api.ts's
# platformHeaders() from the same Capacitor.isNativePlatform() check
# canPurchaseInApp() uses, fixed to fail closed the same way (any
# detection error is treated as native). There is no signal the server
# can see independently of the client asserting it — no CapacitorHttp
# plugin is in use (capacitor-spike/capacitor.config.json has no `plugins`
# block), so requests go through the platform WebView's ordinary fetch,
# and neither its User-Agent nor any TLS/transport property reliably
# distinguishes a Capacitor WebView from a mobile browser. That makes this
# header a backstop against the accidental and the careless case, not a
# security control: anyone driving the app under a debugger can omit or
# forge it. If a stronger guarantee is ever needed, it would have to come
# from something the client cannot fully control from within the same
# process that would forge the header — e.g. a signed attestation
# (Apple's App Attest / Play Integrity) checked against Apple/Google
# servers, which is a materially bigger build, not a header rename.
#
# Absent header is treated as web (allowed to proceed to the billing-live
# check below), not refused. A forgeable signal cannot prove a request
# came from a browser, so refusing on absence would not stop a spoofed
# request (it would just omit the header too) while it would break every
# real web user and every pre-B31 cached web bundle, none of which have
# ever had a reason to send this header. Refusing only ever fires on a
# header that positively asserts a native platform, which is exactly the
# regression/stale-bundle/webview-edge-case this item exists to catch.
_NATIVE_PLATFORM_VALUES = {"ios", "android", "native"}


def _reject_native_platform(request: "Request | None", user: dict, *, endpoint: str) -> None:
    if request is None:
        return  # no Request available (never happens outside a direct unit-test call) — same as absent header
    platform = (request.headers.get("x-client-platform") or "").strip().lower()
    if platform not in _NATIVE_PLATFORM_VALUES:
        return
    logger.warning(
        "billing: refused %s for user=%s, X-Client-Platform=%r looks native",
        endpoint, user.get("email"), platform,
    )
    raise HTTPException(
        status_code=403,
        detail={
            "code": "BILLING_NATIVE_BLOCKED",
            # Same sentence as frontend/lib/nativeAuth.ts's
            # PURCHASE_UNAVAILABLE_SENTENCE, so a native client that
            # somehow reaches this (rather than being stopped by its own
            # canPurchaseInApp() gate) shows the identical, already-agreed
            # copy rather than inventing a second sentence for the same
            # fact.
            "message": "Paid plans are not available in this app.",
        },
    )


@router.post("/billing/checkout")
async def create_checkout(
    body: dict,
    # Typed exactly `Request` (not `Request | None`), because FastAPI's own
    # dependency resolver only recognises the injected-Request special case
    # via `lenient_issubclass(type_annotation, Request)`
    # (fastapi/dependencies/utils.py) — a Union annotation fails that
    # isinstance check and would make FastAPI try to treat this as an
    # ordinary field instead. The `= None` default is never seen over real
    # HTTP (FastAPI injects the true Request regardless of the default);
    # it only matters for the handful of existing tests that call this
    # function directly without a request, which then behave exactly like
    # "no X-Client-Platform header" (see _reject_native_platform above).
    request: Request = None,  # type: ignore[assignment]
    user: dict = Depends(current_user),
):
    """{kind: "subscription"|"pack", target: tier-or-pack-id} -> {url}.
    `target` is never trusted beyond "does a Stripe price exist for it" —
    what a user actually gets is granted only once Stripe's own webhook
    fires (app.services.billing.handle_event), never from this request."""
    _reject_native_platform(request, user, endpoint="POST /billing/checkout")
    _require_billing_live()

    kind = (body.get("kind") or "").strip().lower()
    target = (body.get("target") or "").strip()
    billing_period = (body.get("billing_period") or "monthly").strip().lower()
    trial = body.get("trial", False)
    flow = (body.get("flow") or "settings").strip().lower()
    if kind not in ("subscription", "pack"):
        raise HTTPException(400, "kind must be 'subscription' or 'pack'")
    if not target:
        raise HTTPException(400, "target required")
    if not isinstance(trial, bool):
        raise HTTPException(400, "trial must be true or false")
    if flow not in ("settings", "onboarding"):
        raise HTTPException(400, "flow must be 'settings' or 'onboarding'")
    # B22: reject early, before touching Stripe, on a period that isn't
    # currently offered or a trial requested on a period that doesn't
    # carry one (app.core.subscription.SUBSCRIPTION_PERIODS_ENABLED /
    # SUBSCRIPTION_TRIAL_PERIODS — both Kevin-flippable). create_checkout_session
    # below re-checks the same two things for kind="subscription"; this is
    # belt and braces so a bad request never reaches Stripe at all.
    if kind == "subscription" and billing_period not in SUBSCRIPTION_PERIODS_ENABLED:
        raise HTTPException(400, f"billing_period '{billing_period}' is not currently offered")
    if trial and (kind != "subscription" or billing_period not in SUBSCRIPTION_TRIAL_PERIODS):
        raise HTTPException(400, "the 14-day trial is not available with this billing period")

    if flow == "onboarding":
        success_url = f"{APP_URL}/?billing=success"
        cancel_url = f"{APP_URL}/?billing=cancelled"
    else:
        success_url = f"{APP_URL}/settings?billing=success"
        cancel_url = f"{APP_URL}/settings?billing=cancelled"

    try:
        url = await billing_service.create_checkout_session(
            user["email"], kind=kind, target=target,
            success_url=success_url, cancel_url=cancel_url,
            billing_period=billing_period, trial=trial,
        )
    except billing_service.BillingError as exc:
        raise HTTPException(400, str(exc))
    return {"url": url}


@router.post("/billing/portal")
async def create_portal(
    body: dict | None = None,
    # See create_checkout's own comment above for why this is typed
    # `Request` (not `Request | None`) with a `= None` default.
    request: Request = None,  # type: ignore[assignment]
    user: dict = Depends(current_user),
):
    """Open a Stripe customer-portal session for the signed-in user, so
    they can manage or cancel a subscription and update their card."""
    _reject_native_platform(request, user, endpoint="POST /billing/portal")
    _require_billing_live()

    return_url = (body or {}).get("return_url") or f"{APP_URL}/settings"
    try:
        url = await billing_service.create_portal_session(user["email"], return_url)
    except billing_service.NoStripeCustomer:
        raise HTTPException(404, "No billing account yet")
    except billing_service.BillingError as exc:
        raise HTTPException(400, str(exc))
    return {"url": url}


@router.get("/billing/status")
async def billing_status(user: dict = Depends(current_user)):
    """Current tier, Stripe subscription status, period end, and whether a
    Stripe customer exists for this user — a lighter-weight sibling of GET
    /subscription for a dedicated billing/account screen."""
    from app.core.subscription import get_subscription_doc
    from app.db.collections import billing_customers_col

    # C21: the document that is in force under the precedence rule (highest
    # live tier across Stripe and Apple), so the figures below and `tier`
    # always describe the same subscription.
    sub_doc, sub = await get_subscription_doc(user["email"])
    customer_doc = await billing_customers_col.find_one({"user_id": user["email"]})

    return {
        "billing_live":  BILLING_ENABLED,
        "billing_provider": sub.provider,
        "tier":          sub.tier_name,
        "status":        sub.status,
        "expires_at":    sub_doc.get("expires_at").isoformat() if sub_doc and sub_doc.get("expires_at") else None,
        "has_customer":  bool(customer_doc and customer_doc.get("stripe_customer_id")),
        "billing_period": sub_doc.get("billing_period") if sub_doc else None,
        "trial_ends_at": sub_doc.get("trial_ends_at").isoformat() if sub_doc and sub_doc.get("trial_ends_at") else None,
        "renews_at": sub_doc.get("expires_at").isoformat() if sub_doc and sub_doc.get("expires_at") else None,
        "cancel_at_period_end": bool(sub_doc and sub_doc.get("cancel_at_period_end")),
        "past_due": sub.status == "past_due",
        "grace_until": sub.grace_until.isoformat() if getattr(sub, "grace_until", None) else None,
        "open_banking_paused": sub.limit("open_banking") is False,
    }


@router.post("/webhooks/stripe", status_code=200)
async def stripe_webhook(request: Request):
    """Stripe webhook receiver. Always verifies the signature over the raw
    body first (400 on failure — see verify_and_parse_event's own
    docstring for why a bad signature is a 400, not a 401/500), then
    processes inline (no queue, matching the size of this event volume)
    through billing_service.handle_event, which is idempotent on the
    event's own id. Always 200 once the signature verifies, even for an
    event type this app doesn't act on, so Stripe doesn't retry forever
    on something it will never need to retry."""
    body = await request.body()
    sig_header = request.headers.get("stripe-signature")

    try:
        event = billing_service.verify_and_parse_event(body, sig_header)
    except billing_service.SignatureVerificationFailed:
        raise HTTPException(status_code=400, detail="Invalid signature")

    result = await billing_service.handle_event(event)
    return {"ok": True, "result": result.get("result")}


# ── Apple in-app purchase (C21, docs/pricing/store-billing-c13.md) ───────────
# Native iOS buys through StoreKit, never through the Stripe routes above (the
# B31 backstop on those stays exactly as it was). These three routes are the
# server side of that path. The receiver is public like every /webhooks/ path;
# the other two are the signed-in user's own.

_APPLE_WEBHOOK_MAX_BYTES = 256 * 1024


def _apple_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


@router.get("/billing/apple/account-token")
async def apple_account_token(user: dict = Depends(current_user)):
    """The signed-in user's appAccountToken, the product ids to load from the
    store, and whether a StoreKit purchase may start. The token is minted on
    first call (a random UUID, never the email). While in-app purchase is
    switched off nothing is minted and the client is told so."""
    from app.core import config
    from app.services import apple_billing, store_subscriptions

    from app.services import runtime_settings

    if not await runtime_settings.asetting("APPLE_IAP_ENABLED", env=config.APPLE_IAP_ENABLED):
        return {"enabled": False, "app_account_token": None, "products": {},
                "purchase_allowed": False, "blocked_reason": "not_enabled"}
    blocked = None
    try:
        await store_subscriptions.validate_store_purchase(user["email"])
    except store_subscriptions.StorePurchaseRefused as exc:
        blocked = {"code": "stripe_subscription_active", "message": str(exc)}
    from app.core.subscription import SUBSCRIPTION_TRIAL_DAYS

    return {
        "enabled": True,
        "app_account_token": await apple_billing.get_or_create_account_token(user["email"]),
        "products": apple_billing.client_products(),
        "trial_days": SUBSCRIPTION_TRIAL_DAYS,
        "purchase_allowed": blocked is None,
        "blocked_reason": blocked["code"] if blocked else None,
        "blocked_message": blocked["message"] if blocked else None,
    }


@router.post("/billing/apple/verify")
async def apple_verify(body: dict, user: dict = Depends(current_user)):
    """{signed_transaction} -> the entitlement it grants. Used after a
    purchase and for Restore purchases. The JWS is verified here against the
    pinned Apple root; the client's own claim about what it bought is never
    trusted, and a transaction for another account is refused."""
    from app.services import apple_billing

    signed = (body or {}).get("signed_transaction")
    if not isinstance(signed, str) or not signed:
        raise _apple_error(400, "APPLE_BAD_REQUEST", "signed_transaction is required")
    renewal = (body or {}).get("renewal_plan")
    if isinstance(renewal, dict) and str(renewal.get("tier") or "").strip().lower() == "plus":
        # Kevin 2026-12-06: no Plus trial on iPhone. A trial purchase that asks
        # to renew on Plus is refused before anything is recorded; Plus is a
        # paid upgrade that starts now.
        from app.services.trial_plan import APPLE_PLUS_NO_TRIAL, PLAN_CHOICE_MESSAGES, apple_plus_upgrade
        err = _apple_error(400, APPLE_PLUS_NO_TRIAL, PLAN_CHOICE_MESSAGES["apple_plus_trial"])
        err.detail["store_action"] = apple_plus_upgrade(renewal.get("billing_period"))
        raise err
    try:
        result = await apple_billing.verify_signed_transaction(user["email"], signed)
    except apple_billing.AppleNotConfigured:
        raise _apple_error(503, "APPLE_NOT_LIVE", "In-app purchase is not live yet.")
    except apple_billing.AppleVerificationError as exc:
        logger.warning("apple verify: rejected (%s)", exc)
        raise _apple_error(400, "APPLE_VERIFY_FAILED", "This purchase could not be verified.")
    except apple_billing.AppleAccountMismatch as exc:
        # C48: say whose it is, masked, so the app can explain the account
        # link. Nothing is bound or moved; the refusal stands.
        await apple_billing.record_account_mismatch(user["email"], exc.owner_hint)
        err = _apple_error(403, "APPLE_ACCOUNT_MISMATCH", "This purchase belongs to a different account.")
        err.detail["owner_hint"] = exc.owner_hint
        raise err
    out = {
        "ok": True, "handled": bool(result.get("handled")), "reason": result.get("reason"),
        "tier": result.get("tier"), "status": result.get("status"),
    }
    if (body or {}).get("renewal_plan") and result.get("handled"):
        from app.services.trial_plan import record_renewal_plan
        out["renewal"] = await record_renewal_plan(user["email"], body["renewal_plan"])  # B65
    return out


@router.post("/webhooks/apple", status_code=200)
async def apple_webhook(request: Request):
    """App Store Server Notifications V2 receiver. The body is
    {"signedPayload": "<JWS>"}. The JWS chain is verified against the pinned
    Apple root before anything in it is read; anything untrustworthy is a 4xx
    with a generic body (no detail about which check failed), anything that
    verifies is applied idempotently on notificationUUID and answered 200.
    A genuine processing fault answers a bare 500 so Apple retries, with no
    detail in the body and nothing user-identifying in the log."""
    from app.services import apple_billing

    # Reject on the declared size before reading anything (an absent or
    # malformed header falls through to the post-read check below).
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > _APPLE_WEBHOOK_MAX_BYTES:
        raise HTTPException(status_code=400, detail="Invalid request")
    body = await request.body()
    if len(body) > _APPLE_WEBHOOK_MAX_BYTES:
        raise HTTPException(status_code=400, detail="Invalid request")
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid request")
    signed = parsed.get("signedPayload") if isinstance(parsed, dict) else None
    if not isinstance(signed, str) or not signed:
        raise HTTPException(status_code=400, detail="Invalid request")

    try:
        result = await apple_billing.handle_notification(signed)
    except apple_billing.AppleNotConfigured:
        raise HTTPException(status_code=503, detail="Not available")
    except apple_billing.AppleVerificationError as exc:
        logger.warning("apple webhook: rejected (%s)", exc)
        raise HTTPException(status_code=400, detail="Invalid notification")
    except Exception as exc:
        logger.error("apple webhook: processing failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Error")
    return {"ok": True, "idempotent": bool(result.get("idempotent"))}
