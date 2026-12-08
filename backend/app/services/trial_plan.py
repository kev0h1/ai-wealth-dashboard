"""B65: trial eligibility, the plan choice at the end of a trial, the data
contract for the paywall (B66) and the day-12 reminder.

Kevin 2026-12-06: every trial is a 14-day Standard trial, whichever paid plan
is chosen. Statements never trials. On day 12 the user gets a push, an in-app
card and an email with their real usage and the three choices with prices. On
day 14, with nothing chosen, the plan renews on Standard. Lite or Plus take
effect at renewal; Statements means cancel at period end. Downgrades happen at
the next renewal.

B69 (Kevin 2026-12-08): in the apps a trial is bought on the PICKED product
(each of Lite, Standard and Plus has its own 14-day offer), so the renewal plan
is simply the product bought and no store switch is needed. A store plan
change is never recorded from the client: choose_plan only returns the
store_action the client must perform, and the plan changes when the store
confirms it (Apple renewal info, Play deferred replacement or the replacement
purchase). Stripe, where the server swaps the price itself, is unchanged.

Doctrine: nothing here runs at page load. The reminder is sent by the worker
(app.workers.sync_worker.task_trial_reminder) and made idempotent by one atomic
stamp (`trial_reminder_sent_at`); everything the screens show is read from the
stored document and stored usage counters.
"""
import logging
from datetime import datetime, timedelta, timezone

from app.core import timeutil
from app.core.subscription import (
    SUBSCRIPTION_PERIODS_ENABLED, TIER_BILLING_PRICES_GBP, TIER_BY_NAME, TIER_LIMITS,
    TIER_PRICES_GBP, TRIAL_REMINDER_DAYS_BEFORE_END, TRIAL_TIER, canonical_tier_name,
)

logger = logging.getLogger(__name__)

CHOICE_TIERS = ("lite", "standard", "plus", "statements")
STORE_PROVIDERS = ("apple", "google")
PENDING_REQUEST_TTL = timedelta(days=3)  # how long an unconfirmed store change request is shown as pending


PLAN_CHOICE_MESSAGES = {
    "bad_tier": "Choose Lite, Standard, Plus or Statements",
    "bad_period": "That billing period is not offered",
    "no_subscription": "There is no subscription to change",
    "upgrade": "Upgrades are made from the plan picker",
}


def apple_upgrade_action(tier: str, period: str | None = "monthly") -> dict:
    """An App Store upgrade (a higher tier in the same group) is applied and
    charged by Apple immediately, ending any free trial. The server cannot
    defer it, so it is presented as exactly that."""
    from app.core.store_catalogue import default_product_id

    period = period if period in SUBSCRIPTION_PERIODS_ENABLED else "monthly"
    return {"provider": "apple", "action": "upgrade", "tier": tier, "billing_period": period,
            "product_id": default_product_id(tier, period), "price_gbp": TIER_BILLING_PRICES_GBP[tier][period],
            "effective_at": "now", "ends_trial": True}


class PlanChoiceError(Exception):
    """A plan choice that cannot be recorded. `code` keys PLAN_CHOICE_MESSAGES,
    so the text sent to a user is always one of those fixed sentences."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code

    @property
    def public_message(self) -> str:
        return PLAN_CHOICE_MESSAGES.get(self.code, "That plan change is not possible")


def _now() -> datetime:
    return datetime.now(timezone.utc)  # naive-ok: aware instant compared with as_utc stamps


# ── Trial marker ─────────────────────────────────────────────────────────────

def trial_tier_for(tier: str | None) -> str:
    """The tier a trial is entitled to (Kevin 2026-12-07): a Plus pick gets a
    14-day Plus trial; a Lite or Standard pick gets a 14-day Standard trial."""
    return "plus" if canonical_tier_name(tier) == "plus" else TRIAL_TIER


def trial_marker_fields(existing: dict | None, status: str, tier: str | None = None) -> dict:
    """`trial_tier` for a document being written as "trialing", fixed when the
    trial starts from the plan it started on and never rewritten by later
    events (so changing the renewal plan mid-trial leaves today's entitlement
    alone). A trial already running before B65 (trialing, no marker) keeps the
    tier it began with, so nobody is moved mid-trial."""
    if status != "trialing":
        return {}
    existing = existing or {}
    if existing.get("status") == "trialing":
        return {}  # already marked, or a pre-B65 trial that stays as it was
    return {"trial_tier": trial_tier_for(tier)}


# ── Eligibility ──────────────────────────────────────────────────────────────

def _doc_used_trial(doc: dict) -> bool:
    from app.services.billing import _trial_reset_applies

    if not (doc.get("trial_used_at") or doc.get("trial_ends_at")):
        return False
    return not _trial_reset_applies(doc)


async def _identity_family(uid: str) -> set[str]:
    """Every user id that is the same person as `uid`: the Gmail-equivalent
    spellings of the address and the account an email alias or explicit
    identity link resolves to. Best effort, never raises."""
    from app.core.config import _gmail_key
    from app.db.collections import linked_identities_col

    family = {uid}
    try:
        key = _gmail_key(uid)
        alias = await linked_identities_col.find_one({"_id": f"email:{key}"})
        if alias and alias.get("user_id"):
            family.add(alias["user_id"])
        async for link in linked_identities_col.find({"user_id": uid}):
            link_key = link.get("subject") if link.get("provider") == "email" else None
            if link_key:
                other = await linked_identities_col.find_one({"_id": f"email:{link_key}"})
                if other and other.get("user_id"):
                    family.add(other["user_id"])
    except Exception:
        logger.warning("trial_plan: identity family lookup failed", exc_info=True)
    return family


async def trial_block_reason(uid: str) -> str | None:
    """Why `uid` may not start another trial, or None when they may. The one
    place the rule lives: the same user, another account of the same person
    (Gmail spelling or a linked identity), or another Sorted account holding
    the same store subscription (B64) have each had the one trial.

    Every lookup is by a key scoped to this person (user_id, or a store
    subscription id), never a scan of all trials. Other spellings of the same
    mailbox are found through the sign-in alias map (linked_identities, keyed
    by the Gmail-normalised address), which sign-in writes for every account."""
    from app.db.collections import subscriptions_col

    own = [d async for d in subscriptions_col.find({"user_id": uid})]
    if any(_doc_used_trial(d) for d in own):
        return "already_used"
    family = await _identity_family(uid)
    family.discard(uid)
    if family:
        async for d in subscriptions_col.find({"user_id": {"$in": sorted(family)}}):
            if _doc_used_trial(d):
                return "identity_already_used"
    # Another Sorted account on the same store account: the store
    # subscription id is shared (Apple originalTransactionId).
    store_ids = sorted({d.get("provider_subscription_id") for d in own
                        if d.get("provider") in STORE_PROVIDERS and d.get("provider_subscription_id")})
    if store_ids:
        async for d in subscriptions_col.find({"provider_subscription_id": {"$in": store_ids}}):
            if d.get("user_id") != uid and _doc_used_trial(d):
                return "store_account_already_used"
    return None


async def trial_eligible_for(uid: str) -> bool:
    return await trial_block_reason(uid) is None


# ── Choices and the paywall data contract ────────────────────────────────────

def choice_options(trial_period: str | None, provider: str | None = None, trial_tier: str | None = None,
                   billed_tier: str | None = None) -> list[dict]:
    """The three paid choices plus Statements, each with the price that will
    apply from renewal. Standard is the default when nothing is chosen."""
    period = trial_period if trial_period in SUBSCRIPTION_PERIODS_ENABLED else "monthly"
    out = []
    for name in ("lite", "standard", "plus"):
        # A Lite product can have Standard trial entitlement. Apple upgrades
        # the billed product, so Lite -> Standard is paid immediately too.
        current = billed_tier or trial_tier or TRIAL_TIER
        immediate = provider == "apple" and int(TIER_BY_NAME[name]) > int(TIER_BY_NAME.get(current, TIER_BY_NAME[TRIAL_TIER]))
        out.append({
            "tier": name, "billing_period": period,
            "price_gbp": TIER_BILLING_PRICES_GBP[name][period],
            "default": name == TRIAL_TIER, "effective_at": "now" if immediate else "renewal",
            "ends_trial": immediate,
            "max_accounts": TIER_LIMITS[TIER_BY_NAME[name]]["max_accounts"],
            "penny_messages_per_month": TIER_LIMITS[TIER_BY_NAME[name]]["penny_messages_per_month"],
            "connector": TIER_LIMITS[TIER_BY_NAME[name]]["mcp_tool_calls_per_month"] > 0,
        })
    out.append({"tier": "statements", "billing_period": None, "price_gbp": 0.0,
                "default": False, "effective_at": "period_end", "action": "cancel_at_period_end"})
    return out


async def usage_snapshot(uid: str) -> dict:
    """Real usage for the reminder and the paywall, from stored counters."""
    from app.core.subscription import penny_allowance
    from app.db.collections import accounts_col

    out = {"penny_used": 0, "penny_limit": None, "accounts": 0}
    try:
        allowance = await penny_allowance(uid, persist=False)
        out["penny_used"] = int(allowance["used"])
        out["penny_limit"] = allowance["limit"]
    except Exception:
        logger.warning("trial_plan: penny usage unavailable", exc_info=True)
    try:
        out["accounts"] = int(await accounts_col.count_documents({"user_id": uid}))
    except Exception:
        logger.warning("trial_plan: account count unavailable", exc_info=True)
    return out


def days_left(trial_ends_at, now: datetime | None = None) -> int | None:
    end = timeutil.as_utc(trial_ends_at) if trial_ends_at else None
    if end is None:
        return None
    seconds = (end - (now or _now())).total_seconds()
    return max(0, -(-int(seconds) // 86400))  # ceil to whole days


async def trial_state(uid: str, doc: dict | None, sub, *, now: datetime | None = None) -> dict:
    """The `trial` block of GET /subscription (the B66 contract). `doc` is the
    document in force, `sub` its Subscription."""
    now = now or _now()
    active = bool(doc) and doc.get("status") == "trialing" and sub.status == "trialing"
    block: dict = {
        "active": active, "eligible": await trial_eligible_for(uid), "tier": sub.tier_name if active else TRIAL_TIER,
        "days_left": None, "ends_at": None, "choice": None, "reminder_due": False,
        "reminder_sent_at": None, "usage": None, "choices": [],
    }
    if not active:
        return block
    ends = timeutil.as_utc(doc.get("trial_ends_at"))
    left = days_left(ends, now)
    block.update({
        "days_left": left,
        "ends_at": ends.isoformat() if ends else None,
        "choice": doc.get("plan_choice") or None,
        "reminder_sent_at": timeutil.as_utc(doc["trial_reminder_sent_at"]).isoformat()
        if doc.get("trial_reminder_sent_at") else None,
        "provider": doc.get("provider"),
        "choices": choice_options(doc.get("billing_period"), doc.get("provider"), doc.get("trial_tier"),
                                  canonical_tier_name(doc.get("tier"))),
        "usage": await usage_snapshot(uid),
        # In-app card: shown from day 12 until the user has chosen. Derived,
        # never stored, so it needs no page-load write.
        "reminder_due": bool(ends and (ends - now) <= timedelta(days=TRIAL_REMINDER_DAYS_BEFORE_END)
                            ),
        "renewal_plan": renewal_plan_of(doc),
        "pending_store_confirmation": pending_store_confirmation(doc),
    })
    return block


def pending_store_confirmation(doc: dict) -> dict | None:
    """A client-initiated store plan change the store has not confirmed yet
    (B69), or None. It disappears by itself once the confirmed renewal plan
    matches the request (or Statements is confirmed as a store cancel)."""
    req = doc.get("store_change_requested")
    if not isinstance(req, dict) or doc.get("provider") not in STORE_PROVIDERS:
        return None
    tier = req.get("tier")
    if tier == "statements":
        if doc.get("cancel_at_period_end"):
            return None
    elif tier == renewal_plan_of(doc)["tier"]:
        return None
    requested = req.get("requested_at")
    if requested and timeutil.as_utc(requested) < _now() - PENDING_REQUEST_TTL:
        return None  # never completed in the store: stop saying it is pending
    return {"tier": tier, "billing_period": req.get("billing_period"),
            "requested_at": timeutil.as_utc(requested).isoformat() if requested else None}


# ── Recording a choice ───────────────────────────────────────────────────────

def _rank(name: str | None) -> int:
    return int(TIER_BY_NAME.get(name or "", 0))


def _store_action(provider: str, tier: str, period: str | None, current_tier: str | None = None) -> dict:
    if tier == current_tier:
        return {"provider": provider, "action": "none"}
    if tier == "statements":
        return {"provider": provider, "action": "cancel_in_store"}
    from app.core.store_catalogue import default_product_id

    if provider == "apple" and _rank(tier) > _rank(current_tier):
        return apple_upgrade_action(tier, period)  # a store upgrade is charged and applied now
    product_id = default_product_id(tier, period or "monthly")
    if provider == "apple":
        return {"provider": provider, "action": "crossgrade", "product_id": product_id, "effective_at": "renewal"}
    # Play: the app cannot request a replacement mode, so the client opens
    # Play's subscription management on the target product. Nothing here is
    # recorded until Play confirms it.
    return {"provider": provider, "action": "manage_subscription", "product_id": product_id,
            "effective_at": "renewal"}


async def choose_plan(uid: str, tier: str, billing_period: str | None = None) -> dict:
    """Record the user's choice for the first renewal (or, for a paying
    subscriber, a downgrade at the next renewal). Never changes what they are
    entitled to today. Stripe subscriptions are updated at Stripe so the
    change lands at renewal; store subscriptions record the intent and return
    the store action the client must perform (the store owns the change, and
    its renewal notification is what applies it)."""
    from app.core.subscription import get_subscription_doc
    from app.db.collections import subscriptions_col

    tier = (tier or "").strip().lower()
    if tier not in CHOICE_TIERS:
        raise PlanChoiceError("bad_tier")
    period = billing_period or "monthly"
    if tier != "statements" and period not in SUBSCRIPTION_PERIODS_ENABLED:
        raise PlanChoiceError("bad_period")
    doc, sub = await get_subscription_doc(uid)
    if not doc or sub.status not in ("trialing", "active") or not sub.has_paid_subscription:
        raise PlanChoiceError("no_subscription")
    if sub.status == "active":
        # Outside a trial only a move to a cheaper plan, at renewal.
        current = canonical_tier_name(doc.get("tier")) or "lite"
        if tier != "statements" and TIER_PRICES_GBP.get(tier, 0) >= TIER_PRICES_GBP.get(current, 0):
            raise PlanChoiceError("upgrade")
    provider = doc.get("provider") or "stripe"
    if provider == "apple" and tier != "statements" and _rank(tier) > _rank(canonical_tier_name(doc.get("tier"))):
        # Apple applies an upgrade at once and bills it, ending the trial. It is
        # not a renewal choice, so nothing is recorded: the store's own
        # notification is what moves the plan.
        return {"tier": tier, "billing_period": period, "effective_at": "now", "provider": provider,
                "store_action": apple_upgrade_action(tier, period)}
    now = _now()
    effective_at = doc.get("trial_ends_at") if sub.status == "trialing" else doc.get("expires_at")
    result: dict = {"tier": tier, "billing_period": None if tier == "statements" else period,
                    "effective_at": timeutil.as_utc(effective_at).isoformat() if effective_at else None,
                    "provider": provider}
    if provider in STORE_PROVIDERS:
        # B69: the store owns the change. Never write plan_choice (or any plan)
        # from the client's word: the confirmed plan only moves from the
        # store's own notification or a re-verification. The only thing kept
        # is a request marker, so the trial block can say "pending store
        # confirmation"; it grants nothing and changes no plan.
        confirmed = renewal_plan_of(doc)["tier"]
        result["store_action"] = _store_action(provider, tier, period, confirmed)
        result["pending_store_confirmation"] = result["store_action"]["action"] != "none"
        marker_filter = {"_id": doc["_id"]} if doc.get("_id") else {"user_id": uid, "provider": provider}
        if result["pending_store_confirmation"]:
            await subscriptions_col.update_one(marker_filter, {"$set": {"store_change_requested": {
                "tier": tier, "billing_period": result["billing_period"], "requested_at": now,
                "provider": provider}}})
        elif doc.get("store_change_requested"):
            await subscriptions_col.update_one(marker_filter, {"$unset": {"store_change_requested": ""}})
        return result
    fields: dict = {"plan_choice": {"tier": tier, "billing_period": result["billing_period"],
                                    "chosen_at": now, "provider": provider}, "updated_at": now}
    from app.services import billing
    await billing.apply_stripe_plan_choice(doc, tier, period)
    if tier == "statements":
        fields["cancel_at_period_end"] = True
    elif doc.get("cancel_at_period_end") and (doc.get("plan_choice") or {}).get("tier") == "statements":
        # Changed their mind after choosing Statements: keep the plan.
        fields["cancel_at_period_end"] = False
    await subscriptions_col.update_one({"_id": doc["_id"]} if doc.get("_id") else {"user_id": uid, "provider": provider},
                                       {"$set": fields})
    return result


# ── Day-12 reminder ──────────────────────────────────────────────────────────

def renewal_plan_of(doc: dict) -> dict:
    """The CONFIRMED plan this trial will renew on: the stored choice (Stripe
    checkout or trial-choice, or a store-confirmed change), else the product
    the document is billed on, which for a store trial is the product bought."""
    choice = doc.get("plan_choice") or {}
    tier = choice.get("tier") or canonical_tier_name(doc.get("tier")) or TRIAL_TIER
    period = choice.get("billing_period") or doc.get("billing_period") or "monthly"
    if tier == "statements":
        return {"tier": "statements", "billing_period": None, "price_gbp": 0.0,
                "source": choice.get("source") or "choice"}
    if period not in SUBSCRIPTION_PERIODS_ENABLED:
        period = "monthly"
    return {"tier": tier, "billing_period": period, "price_gbp": TIER_BILLING_PRICES_GBP[tier][period],
            "source": choice.get("source") or ("choice" if choice else (
                "purchase" if doc.get("provider") in STORE_PROVIDERS else "default"))}


def reminder_copy(usage: dict, trial_period: str | None, provider: str | None = None,
                  renewal: dict | None = None) -> tuple[str, str]:
    """(title, body) of the day-12 reminder: real usage and the three choices
    with prices. Facts only, no claim about money saved."""
    period = trial_period if trial_period in SUBSCRIPTION_PERIODS_ENABLED else "monthly"
    prices = {n: TIER_BILLING_PRICES_GBP[n][period] for n in ("lite", "standard", "plus")}
    limit = usage.get("penny_limit")
    used_text = f"{usage['penny_used']} of {limit} Penny messages" if limit is not None else f"{usage['penny_used']} Penny messages"
    unit = "a month" if period == "monthly" else "a year"
    title = "Your trial ends in 2 days"
    renewal = renewal or {"tier": TRIAL_TIER, "billing_period": period, "price_gbp": prices[TRIAL_TIER]}
    if renewal["tier"] == "statements":
        plan_line = "You've chosen Statements, so your plan ends when the trial does. "
    else:
        r_unit = "a month" if renewal.get("billing_period") == "monthly" else "a year"
        plan_line = (f"Your trial moves to {renewal['tier'].title()} at £{renewal['price_gbp']:.2f} "
                     f"{r_unit}. ")
    where = ("Change it in Settings, Your plan." if provider not in STORE_PROVIDERS else
             f"Change or cancel in {'the App Store' if provider == 'apple' else 'Google Play'} subscription settings.")
    body = (
        f"You've used {used_text} and have {usage['accounts']} accounts connected. "
        f"Lite is £{prices['lite']:.2f} {unit}, Standard £{prices['standard']:.2f} and Plus £{prices['plus']:.2f}. "
        + plan_line + where
    )
    return title, body


async def _send_email(uid: str, title: str, body: str) -> bool:
    """Transactional email through the Resend/Postmark seam. Never raises."""
    try:
        from app.services import email_provider
        provider = email_provider.get_provider()
        if provider is None:
            return False
        await provider.send(to=uid, subject=title, text=f"{body}\n\nSorted, by Auriq\n")
        return True
    except Exception:
        logger.warning("trial_plan: reminder email failed", exc_info=True)
        return False


async def send_day12_reminder(doc: dict, *, now: datetime | None = None, subs_col=None, push=None) -> dict:
    """Send the reminder for one trialing document, at most once. The claim is
    an atomic stamp, so two workers or a webhook cannot also send; a failed
    push clears it so the next run retries. Push and email are independent, the
    in-app card is derived from state (trial_state.reminder_due)."""
    if push is None:
        from app.core.push import send_push_to_user as push
    if subs_col is None:
        from app.db.collections import subscriptions_col as subs_col

    now = now or _now()
    uid = doc.get("user_id")
    ends = timeutil.as_utc(doc.get("trial_ends_at")) if doc.get("trial_ends_at") else None
    if not uid or ends is None or doc.get("status") != "trialing":
        return {"sent": False, "reason": "not trialing"}
    if doc.get("cancel_at_period_end") and (doc.get("plan_choice") or {}).get("tier") != "statements":
        return {"sent": False, "reason": "cancelled"}
    if not (timedelta(0) <= ends - now <= timedelta(days=TRIAL_REMINDER_DAYS_BEFORE_END)):
        return {"sent": False, "reason": "outside window"}
    claimed = await subs_col.update_one(
        {"_id": doc["_id"], "trial_reminder_sent_at": None}, {"$set": {"trial_reminder_sent_at": now}},
    )
    if not claimed.modified_count:
        return {"sent": False, "reason": "already reminded"}
    title, body = reminder_copy(await usage_snapshot(uid), doc.get("billing_period"), doc.get("provider"), renewal_plan_of(doc))
    try:
        await push(uid, title, body, url="/settings")
    except Exception:
        logger.exception("trial reminder push failed")
        await subs_col.update_one({"_id": doc["_id"]}, {"$unset": {"trial_reminder_sent_at": ""}})
        return {"sent": False, "reason": "push failed"}
    emailed = await _send_email(uid, title, body)
    return {"sent": True, "emailed": emailed}


def note_ignored_renewal_plan(product_tier: str | None, renewal_plan) -> None:
    """B69: a store purchase is bought on the picked product, so the renewal
    plan is the product itself. A `renewal_plan` sent by an older client is
    never persisted; when it disagrees with the product it is logged."""
    if not isinstance(renewal_plan, dict):
        return
    sent = canonical_tier_name(renewal_plan.get("tier"))
    if sent and sent != canonical_tier_name(product_tier):
        logger.info("trial_plan: ignored a client renewal_plan (%s) that differs from the purchased product (%s)",
                    sent, product_tier)
