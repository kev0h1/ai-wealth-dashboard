"""Subscription tier endpoints."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from app.core import timeutil
from app.core.auth import current_user
from app.core.config import BILLING_ENABLED, BILLING_PAST_DUE_GRACE_DAYS, PRIMARY_EMAIL
from app.core.subscription import (
    MCP_CALL_PACKS, PENNY_TOPUP, PENNY_TOPUP_LIFETIME_DAYS, PENNY_TOPUP_PACKS,
    SUBSCRIPTION_PERIODS_ENABLED, SUBSCRIPTION_TRIAL_DAYS, SUBSCRIPTION_TRIAL_PERIODS,
    TIER_BILLING_PRICES_GBP, TIER_BY_NAME, TIER_LIMITS, TIER_NAMES, TIER_PRICES_GBP,
    billing_period_detail, get_subscription, grant_pack, pick_subscription_doc, mcp_allowance,
    penny_allowance,
)
from app.db.collections import subscriptions_col

# B5: real billing now exists (Stripe, test mode, behind BILLING_ENABLED in
# app.core.config) but no Stripe account has been created yet, so this is
# false in every environment today. Once BILLING_ENABLED flips true (a
# secret key and every price id configured), GET /subscription's
# `billing_live` follows it straight through and the frontend swaps
# "Available soon" rows for real checkout/portal buttons (MoreMessagesSheet,
# ConnectedAssistantsCard, the "Your plan" Settings card).

router = APIRouter(tags=["subscription"])


def _tier_source(doc: dict | None, sub) -> str:
    """C37: "default" (no subscription, the DEFAULT_TIER fallback),
    "free_selected" (chose Statements), "manual" (owner or allow-list seed or
    admin set), the provider that owns the document, or "unknown" when the
    document names none."""
    if not doc:
        return "default"
    managed = doc.get("managed_by")
    if managed == "manual":
        # E14: a lapsed grant leaves the user on the default tier.
        return "default" if sub.status == "expired" else "manual"
    if managed == "self":
        return "free_selected"
    if sub.status == "expired" and not getattr(sub, "has_paid_subscription", False):
        return "default"
    provider = doc.get("provider")
    if provider in ("stripe", "apple", "google"):
        return provider
    # Core treats a document with provider None as Stripe (the filter is
    # provider in ("stripe", None)); only call it Stripe when it carries a
    # Stripe marker, otherwise nothing identifies its provider.
    if provider is None and (doc.get("stripe_subscription_id") or doc.get("source") == "stripe"):
        return "stripe"
    return "unknown"


@router.get("/subscription")
async def get_subscription_info(user: dict = Depends(current_user)):
    email = user["email"]
    sub = await get_subscription(email)

    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    usage = {
        "year_month": ym, "penny_messages": 0, "cost_usd": 0.0,
        # Message-cap fields (new): penny_limit is None for an unlimited
        # tier, mirroring app.core.subscription.penny_allowance's own
        # None-means-unlimited contract.
        "penny_limit": None, "penny_remaining": None,
        "penny_resets_on": None, "penny_topup_messages": 0,
        # B11 top-up packs (docs/pricing/tiering-unit-economics-mcp-2026-09.md
        # section 9): soonest expiry among the user's currently active packs
        # (None if they have none), and how many packs they bought THIS
        # calendar month — MoreMessagesSheet.tsx leads with "Move to Plus"
        # instead of the packs once this reaches 2.
        "penny_topup_expires_soonest": None, "penny_packs_bought_this_month": 0,
    }
    try:
        from app.core.llm import monthly_usage
        result = await monthly_usage(email, ym)
        usage["penny_messages"] = result.get("penny_messages", 0)
        usage["cost_usd"]       = result.get("cost_usd", 0.0)
        usage["year_month"]     = result.get("year_month", ym)
    except Exception:
        pass

    try:
        allowance = await penny_allowance(email)
        usage["penny_limit"]                    = allowance["limit"]
        usage["penny_remaining"]                = allowance["remaining"]
        usage["penny_resets_on"]                = allowance["resets_on"]
        usage["penny_topup_messages"]           = allowance["topup_messages"]
        usage["penny_topup_expires_soonest"]    = allowance["topup_expires_soonest"]
        usage["penny_packs_bought_this_month"]  = allowance["packs_bought_this_month"]
    except Exception:
        pass

    # F9: MCP connector call allowance, same shape family as the `usage`
    # penny_* fields above but kept as its own block since ConnectedAssistantsCard
    # (not the Penny sheet) is what reads it. `limit`/`remaining` are None
    # for a tier that would be unlimited (no tier is today) and 0 for a
    # tier without the connector at all (Statements/Lite/Standard).
    mcp = {
        "limit": 0, "used": 0, "remaining": 0,
        "resets_on": None, "packs": MCP_CALL_PACKS, "pack_calls": 0,
    }
    try:
        mcp_allow = await mcp_allowance(email)
        mcp["limit"]      = mcp_allow["limit"]
        mcp["used"]       = mcp_allow["used"]
        mcp["remaining"]  = mcp_allow["remaining"]
        mcp["resets_on"]  = mcp_allow["resets_on"]
        mcp["pack_calls"] = mcp_allow["pack_calls"]
    except Exception:
        pass

    # B22: per-tier, ordered-by-SUBSCRIPTION_PERIODS_ENABLED list of period
    # detail (id/label/months/total/saving_gbp/per_month_gbp), each entry
    # built by the shared app.core.subscription.billing_period_detail() so
    # this can never drift from the price table. PlanPicker.tsx drives its
    # period buttons off billing_periods[selected tier] rather than a local
    # constant; billing_prices_gbp is kept alongside it for any caller that
    # only wants the raw totals.
    billing_periods = {
        tier_name: [
            {"id": period, **billing_period_detail(tier_name, period)}
            for period in SUBSCRIPTION_PERIODS_ENABLED
        ]
        for tier_name in TIER_BY_NAME
    }

    # B45: lets the plan picker lead with the trial only when Checkout would
    # actually grant it. None (field omitted by older clients' fallback)
    # when the check itself could not run.
    try:
        from app.services.billing import trial_eligible as _trial_eligible
        trial_eligible = await _trial_eligible(email)
    except Exception:
        trial_eligible = None

    # C37: per-channel availability and where the plan came from, so the
    # client never labels a plan the user only has by default as "Current".
    from app.services.billing_channels import billing_channels as _billing_channels
    channels = await _billing_channels(BILLING_ENABLED)
    picked = None
    try:
        docs = [d async for d in subscriptions_col.find({"user_id": email})]
        picked = pick_subscription_doc(docs)[0]
        tier_source = _tier_source(picked, sub)
        # E14: when a manual grant has an end date, Your plan says so.
        grant_end = timeutil.as_utc((picked or {}).get("expires_at")) if tier_source == "manual" else None
        tier_expires_at = grant_end.isoformat() if grant_end else None
    except Exception:
        tier_source = None  # unknown: the client then shows the plain label
        tier_expires_at = None

    # B65: the paywall data contract (B66 renders it). Read from stored state
    # only; the reminder itself is sent by the worker, never from here.
    try:
        from app.services.trial_plan import trial_state
        trial_block = await trial_state(email, picked, sub)
    except Exception:
        trial_block = None
    return {
        "trial": trial_block,
        "billed_tier": TIER_NAMES.get(getattr(sub, "billed_tier", None), sub.tier_name),
        "plan_choice": getattr(sub, "plan_choice", None),
        "trial_eligible": trial_eligible,
        "tier":         sub.tier_name,
        "status":       sub.status,
        "prices_gbp":   TIER_PRICES_GBP,
        "billing_prices_gbp": TIER_BILLING_PRICES_GBP,
        "billing_periods": billing_periods,
        "trial_periods": list(SUBSCRIPTION_TRIAL_PERIODS),
        "trial_days": SUBSCRIPTION_TRIAL_DAYS,
        # G166 follow-up: shown to the user as "your trial charges on
        # <date>" (PlanPicker.tsx), so the date must be the Europe/London
        # calendar day, not a UTC-instant date() -- a UTC evening instant
        # during BST can already be the next London day (see
        # app.core.timeutil's module docstring, the same class of bug G161
        # fixed elsewhere).
        "trial_charge_on": (timeutil.user_today() + timedelta(days=SUBSCRIPTION_TRIAL_DAYS)).isoformat(),
        "billing_period": getattr(sub, "billing_period", None),
        "trial_ends_at": sub.trial_ends_at.isoformat() if getattr(sub, "trial_ends_at", None) else None,
        "renews_at": sub.renews_at.isoformat() if getattr(sub, "renews_at", None) else None,
        "cancel_at_period_end": bool(getattr(sub, "cancel_at_period_end", False)),
        "has_paid_subscription": bool(getattr(sub, "has_paid_subscription", False)),
        "is_test_purchase": bool(getattr(sub, "is_test_purchase", False)),  # C46: an Apple Sandbox test purchase
        # C21: which provider's document is in force ("stripe" | "apple" |
        # None when the user has no document at all), so the client can say
        # where to manage it: the Stripe portal, or iOS Settings.
        "billing_provider": getattr(sub, "provider", None), "double_play_subscription": bool(getattr(sub, "double_play_subscription", False)),  # C24: second live Play plan flagged
        # B45: failed-payment grace (access runs to this instant) and the
        # plan-has-no-open-banking flag the accounts screen reads as "paused".
        "past_due": sub.status == "past_due",
        "grace_days": BILLING_PAST_DUE_GRACE_DAYS,
        "grace_until": sub.grace_until.isoformat() if getattr(sub, "grace_until", None) else None,
        "open_banking_paused": (getattr(sub, "limits", None) or {}).get("open_banking") is False,
        # Stripe web checkout only. Use billing_channels for the real answer.
        "billing_live": BILLING_ENABLED,
        "billing_channels": {k: v for k, v in channels.items() if k != "any_live"},
        "billing_live_any": channels["any_live"],
        "tier_source": tier_source,
        "is_default_tier": tier_source == "default",
        "tier_expires_at": tier_expires_at,
        # Legacy single-pack shape, kept for one release (see PENNY_TOPUP's
        # own comment in core/subscription.py) alongside the real pack list.
        "topup":        PENNY_TOPUP,
        "topups":       PENNY_TOPUP_PACKS,
        "limits":       TIER_LIMITS[sub.tier],
        "usage":        usage,
        "mcp":          mcp,
        "mcp_packs":    MCP_CALL_PACKS,
    }


@router.post("/subscription/trial-choice")
async def choose_plan_for_renewal(body: dict, user: dict = Depends(current_user)):
    """B65: record the plan for the first renewal (during a trial) or a
    downgrade at the next renewal (a paying subscriber). Takes effect at
    renewal, never now. Stripe is updated here; for Apple and Google the
    response carries `store_action` for the client to perform, and the store's
    renewal notification is what applies it. Statements means cancel at period
    end."""
    from app.services import billing
    from app.services.trial_plan import (
        APPLE_PLUS_NO_TRIAL, PLAN_CHOICE_MESSAGES, PlanChoiceError, apple_plus_upgrade, choose_plan,
    )

    if not isinstance(body, dict):
        raise HTTPException(400, "Send a JSON object")
    try:
        return await choose_plan(user["email"], body.get("tier"), body.get("billing_period"))
    except PlanChoiceError as exc:
        code = exc.code
        if code == "apple_plus_trial":
            raise HTTPException(400, {
                "code": APPLE_PLUS_NO_TRIAL, "message": PLAN_CHOICE_MESSAGES[code],
                "store_action": apple_plus_upgrade(body.get("billing_period")),
            })
        raise HTTPException(400, PLAN_CHOICE_MESSAGES.get(code, "That plan change is not possible"))
    except billing.BillingError:
        raise HTTPException(409, "That plan change could not be made right now")


@router.post("/subscription/select-free")
async def select_free_tier(user: dict = Depends(current_user)):
    """Let a user explicitly choose Statements without Stripe.

    An active Stripe subscription must be cancelled in Stripe's portal so
    changing an app document can never leave a paid renewal running unseen.

    D12: refused while NO payment channel is live (C37: Stripe web, Apple or
    Google Play, see services.billing_channels). With none live every user
    sits on the DEFAULT_TIER fallback (plus); writing a Statements document
    here would silently override that fallback and remove Add bank, so even a
    stale client cannot do it.
    """
    from app.services.billing_channels import billing_channels as _billing_channels
    if not (await _billing_channels(BILLING_ENABLED))["any_live"]:
        raise HTTPException(409, "Plans are not available yet, so there is nothing to select")
    email = user["email"]
    # C21: the per-user slot this writes is the provider="stripe" one (manual
    # and self-selected plans have always shared it with Stripe). An active
    # Apple subscription is likewise never silently replaced: it is
    # cancelled in iOS Settings, and its own document is left untouched.
    stripe_slot = {"user_id": email, "provider": {"$in": ["stripe", None]}}
    existing = await subscriptions_col.find_one(stripe_slot)
    if existing and existing.get("source") == "stripe" and existing.get("status") in {
        "active", "trialing", "past_due",
    }:
        raise HTTPException(409, "Cancel your paid subscription in billing first")
    apple = await subscriptions_col.find_one({"user_id": email, "provider": "apple"})
    # C46: a Sandbox test purchase cannot be cancelled in iOS Settings, and a
    # document whose period has passed is no longer a live subscription, so
    # neither blocks choosing the free plan.
    apple_expires = timeutil.as_utc(apple.get("expires_at")) if apple and apple.get("expires_at") else None
    apple_lapsed = bool(apple_expires and apple_expires < datetime.now(timezone.utc))  # naive-ok: aware instant compared with as_utc stamps
    if apple and not apple.get("is_test") and not apple_lapsed and apple.get("status") in {"active", "trialing", "past_due"}:
        raise HTTPException(409, "Cancel your paid subscription in iOS Settings first")
    google = await subscriptions_col.find_one({"user_id": email, "provider": "google"})
    if google and google.get("status") in {"active", "trialing", "past_due"}:
        raise HTTPException(409, "Cancel your paid subscription in Google Play first")

    now = datetime.now(timezone.utc)
    await subscriptions_col.update_one(
        stripe_slot,
        {
            "$set": {
                "user_id": email, "provider": "stripe", "tier": "statements", "status": "active",
                "managed_by": "self", "updated_at": now,
            },
            "$unset": {
                "expires_at": "", "trial_ends_at": "", "billing_period": "",
                "cancel_at_period_end": "", "stripe_subscription_id": "",
                "provider_subscription_id": "", "source": "",
            },
            "$setOnInsert": {"started_at": now},
        },
        upsert=True,
    )
    return {"ok": True, "tier": "statements"}


@router.patch("/subscription/admin/set-tier")
async def admin_set_tier(body: dict, user: dict = Depends(current_user)):
    """Bot credential with `subscription:admin` scope, or Kevin's own
    session (break-glass — A28, same bot-or-owner pairing as
    app.routers.admin_usage._require_admin) — manually set a user's
    subscription tier."""
    is_bot = user.get("name") == "Bot"
    is_owner = (user.get("email") or "").strip().lower() == PRIMARY_EMAIL
    if not (is_bot or is_owner):
        raise HTTPException(403, "Admin only")

    target_email = (body.get("email") or "").strip().lower()
    tier_name    = body.get("tier", "").lower()
    if not target_email:
        raise HTTPException(400, "email required")
    if tier_name not in TIER_BY_NAME:
        raise HTTPException(400, f"tier must be one of: {list(TIER_BY_NAME)}")

    # E14: one write shared with the owner's People page.
    from app.services import response_cache
    from app.services.subscription_admin import LIVE_REFUSAL, LiveProviderError, set_manual_tier
    try:
        await set_manual_tier(target_email, tier_name)
    except LiveProviderError:
        from app.services.subscription_admin import live_provider, user_docs
        raise HTTPException(409, LIVE_REFUSAL[live_provider(await user_docs(target_email)) or "stripe"])
    await response_cache.ainvalidate(target_email)
    return {"ok": True, "email": target_email, "tier": tier_name}


@router.post("/subscription/admin/topup")
async def admin_topup(body: dict, user: dict = Depends(current_user)):
    """Bot/admin only — grant a Penny message top-up pack (`kind: "penny"`,
    the default) or an MCP connector call-pack (`kind: "mcp"`, F9), no
    purchase flow behind either yet (billing is item B5). Exists so the
    message/call caps (app.core.subscription.penny_allowance /
    mcp_allowance) can be tested/lifted without billing being live.

    Accepts either `pack_id` (one of PENNY_TOPUP_PACKS' or MCP_CALL_PACKS'
    ids, depending on `kind` — the amount and price are looked up from
    there) or a raw `messages`/`calls` count. Either way the stored doc's
    own `pack_id` is "admin", not the referenced pack's id — this is an
    admin grant, not a purchase, so it must never count as a genuine pack
    sale if that distinction matters later. Bot credential with
    `subscription:admin` scope, or Kevin's own session (break-glass — A28,
    same pairing as admin_set_tier above)."""
    is_bot = user.get("name") == "Bot"
    is_owner = (user.get("email") or "").strip().lower() == PRIMARY_EMAIL
    if not (is_bot or is_owner):
        raise HTTPException(403, "Admin only")

    target_email = body.get("email")
    if not target_email:
        raise HTTPException(400, "email required")

    kind = (body.get("kind") or "penny").lower()
    if kind not in ("penny", "mcp"):
        raise HTTPException(400, "kind must be 'penny' or 'mcp'")

    now = datetime.now(timezone.utc)
    ym = now.strftime("%Y-%m")

    if kind == "mcp":
        pack_id = body.get("pack_id")
        if pack_id:
            # B5: shared with the Stripe purchase webhook — see
            # app.core.subscription.grant_pack's own docstring for why the
            # stored doc's pack_id field stays "admin" here (source="admin"
            # is the default already used by every caller below).
            try:
                doc = await grant_pack(target_email, "mcp", pack_id, source="admin")
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            return {"ok": True, "email": target_email, "calls": doc["calls"], "year_month": doc["year_month"]}

        try:
            calls = int(body.get("calls"))
        except (TypeError, ValueError):
            raise HTTPException(400, "calls must be an integer")
        if calls <= 0:
            raise HTTPException(400, "calls must be positive")
        price_gbp = 0.0

        from app.db.collections import mcp_call_packs_col

        await mcp_call_packs_col.insert_one({
            "user_id":        target_email,
            "pack_id":        "admin",
            "calls":          calls,
            "remaining":      calls,
            "price_gbp":      price_gbp,
            "purchased_at":   now,
            "expires_at":     now + timedelta(days=PENNY_TOPUP_LIFETIME_DAYS),
            "year_month":     ym,
            "source":         "admin",
            "settled_months": [],
        })
        return {"ok": True, "email": target_email, "calls": calls, "year_month": ym}

    pack_id = body.get("pack_id")
    if pack_id:
        try:
            doc = await grant_pack(target_email, "penny", pack_id, source="admin")
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, "email": target_email, "messages": doc["messages"], "year_month": doc["year_month"]}

    try:
        messages = int(body.get("messages"))
    except (TypeError, ValueError):
        raise HTTPException(400, "messages must be an integer")
    if messages <= 0:
        raise HTTPException(400, "messages must be positive")
    price_gbp = 0.0

    from app.db.collections import penny_topups_col

    await penny_topups_col.insert_one({
        "user_id":        target_email,
        "pack_id":        "admin",
        "messages":       messages,
        "remaining":      messages,
        "price_gbp":      price_gbp,
        "purchased_at":   now,
        "expires_at":     now + timedelta(days=PENNY_TOPUP_LIFETIME_DAYS),
        "year_month":     ym,
        "source":         "admin",
        "settled_months": [],
    })
    return {"ok": True, "email": target_email, "messages": messages, "year_month": ym}
