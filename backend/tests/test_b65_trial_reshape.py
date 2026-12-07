"""B65: every trial is a 14-day Standard trial, Statements never trials, the
plan choice at day 14, the day-12 reminder, eligibility across accounts, the
paywall data contract, and the limit-hit upgrade prompts. Synthetic data, fakes
for every collection, push, email and Stripe. No network."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import app.core.config as config_module
import app.core.subscription as sub_module
import app.db.collections as collections_module
import app.services.billing as billing
import app.services.trial_plan as trial_plan
import app.workers.sync_worker as sync_worker
from app.core.subscription import (
    TIER_LIMITS, Tier, TIER_BY_NAME, pick_subscription_doc, upgrade_prompt,
)
from tests.fake_cols import FakeCol
from tests.test_billing import _FULL_PRICE_IDS, _patch_billing_enabled

UID = "b65-user@example.com"
OTHER = "b65-other@example.com"


def _run(coro):
    return asyncio.run(coro)


def _now():
    return datetime.now(timezone.utc)


@pytest.fixture
def cols(monkeypatch):
    c = {
        "subscriptions_col": FakeCol(),
        "linked_identities_col": FakeCol(),
        "accounts_col": FakeCol(),
        "billing_events_col": FakeCol(unique=(("event_id",),)),
        "billing_customers_col": FakeCol([{"user_id": UID, "stripe_customer_id": "cus_1"}]),
        "finexer_consents_col": FakeCol(),
    }
    for name, col in c.items():
        monkeypatch.setattr(collections_module, name, col)
    monkeypatch.setattr(billing, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
    monkeypatch.setattr(config_module, "DEFAULT_TIER", "plus")

    async def fake_usage(uid, persist=True):
        return {"used": 37, "limit": 150}
    monkeypatch.setattr(sub_module, "penny_allowance", fake_usage)
    return c


def _trial_doc(**kw):
    ends = kw.pop("ends", _now() + timedelta(days=2))
    doc = {
        "_id": "d1", "user_id": UID, "provider": "stripe", "source": "stripe",
        "stripe_subscription_id": "sub_1", "provider_subscription_id": "sub_1",
        "tier": "standard", "status": "trialing", "billing_period": "monthly",
        "trial_tier": "standard", "trial_ends_at": ends, "expires_at": ends,
        "trial_used_at": ends - timedelta(days=14),
    }
    doc.update(kw)
    return doc


# ── limits ───────────────────────────────────────────────────────────────────

def test_plan_table_follows_kevins_2026_12_06_decisions():
    lite, std, plus, st = (TIER_LIMITS[t] for t in (Tier.LITE, Tier.STANDARD, Tier.PLUS, Tier.STATEMENTS))
    assert lite["max_accounts"] == 5 and lite["penny_messages_per_month"] == 40
    assert [lim["mcp_tool_calls_per_month"] for lim in (st, lite, std, plus)] == [0, 0, 5000, 5000]
    assert st["penny_messages_per_month"] == 10 and st["open_banking"] is False
    assert sub_module.SUBSCRIPTION_TRIAL_DAYS == 14
    assert sub_module.TIER_PRICES_GBP == {"statements": 0.0, "lite": 5.99, "standard": 9.99, "plus": 12.99}


def test_upgrade_prompt_is_non_blocking_facts_only():
    p = upgrade_prompt("lite", "accounts")
    assert p["blocking"] is False and p["dismissible"] is True
    assert (p["suggested_tier"], p["price_gbp"], p["suggested_limit"]) == ("standard", 9.99, 25)
    assert upgrade_prompt("lite", "connector")["suggested_limit"] == 5000
    assert upgrade_prompt("plus", "accounts") is None
    assert not any(w in repr(p).lower() for w in ("save", "saving"))


# ── every trial is a Standard trial ──────────────────────────────────────────

def test_trial_on_a_lite_billed_document_is_entitled_as_standard():
    doc = _trial_doc(tier="lite")
    _, sub = pick_subscription_doc([doc])
    assert sub.tier == Tier.STANDARD and sub.billed_tier == Tier.LITE
    ended = dict(doc, status="active")
    assert pick_subscription_doc([ended])[1].tier == Tier.LITE


def test_a_trial_already_running_before_b65_keeps_its_tier():
    legacy = _trial_doc(tier="plus")
    legacy.pop("trial_tier")
    assert pick_subscription_doc([legacy])[1].tier == Tier.PLUS


def test_stripe_checkout_trial_bills_the_picked_plan_but_is_a_standard_trial(monkeypatch, cols):
    from tests.test_billing import _make_fake_stripe
    fake = _make_fake_stripe()
    monkeypatch.setattr(billing, "stripe", fake)
    monkeypatch.setattr(billing, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    from tests.test_billing import _FakeCol
    for target in ("lite", "plus"):
        monkeypatch.setattr(collections_module, "billing_customers_col",
                            _FakeCol([{"user_id": UID, "stripe_customer_id": "cus_1"}]))
        _run(billing.create_checkout_session(
            UID, kind="subscription", target=target, billing_period="monthly", trial=True,
            success_url="https://app/s", cancel_url="https://app/c"))
    assert [c["line_items"][0]["price"] for c in fake.checkout_calls] == ["price_lite", "price_plus"]
    assert all(c["subscription_data"]["trial_period_days"] == 14 for c in fake.checkout_calls)


def _stripe_event(status, *, price="price_standard", trial=True, days_to_end=14, eid="e1"):
    end = int((_now() + timedelta(days=days_to_end)).timestamp())
    obj = {"id": "sub_1", "customer": "cus_1", "status": status, "metadata": {"uid": UID},
           "items": {"data": [{"id": "si_1", "price": {"id": price}, "current_period_end": end}]}}
    if trial:
        obj.update(trial_end=end, trial_start=int(_now().timestamp()))
    return {"id": eid, "type": "customer.subscription.updated", "data": {"object": obj}}


def test_stripe_trial_writes_the_marker_and_renewal_on_the_chosen_plan_applies_it(cols):
    _run(billing.handle_event(_stripe_event("trialing")))
    doc = cols["subscriptions_col"].docs[0]
    assert doc["trial_tier"] == "standard" and doc["tier"] == "standard"
    # the user chose Lite; Stripe swaps the price and the document is billed on Lite
    doc["plan_choice"] = {"tier": "lite", "billing_period": "monthly"}
    _run(billing.handle_event(_stripe_event("trialing", price="price_lite", eid="e2")))
    _, sub = pick_subscription_doc(cols["subscriptions_col"].docs)
    assert sub.tier == Tier.STANDARD and sub.billed_tier == Tier.LITE  # still the trial
    _run(billing.handle_event(_stripe_event("active", price="price_lite", trial=False, eid="e3")))
    doc = cols["subscriptions_col"].docs[0]
    assert "plan_choice" not in doc
    assert pick_subscription_doc([doc])[1].tier == Tier.LITE


def test_day_14_with_no_choice_renews_on_standard(cols):
    _run(billing.handle_event(_stripe_event("trialing")))
    _run(billing.handle_event(_stripe_event("active", trial=False, eid="e2")))
    doc = cols["subscriptions_col"].docs[0]
    assert doc["status"] == "active" and doc["tier"] == "standard"
    assert pick_subscription_doc([doc])[1].tier == Tier.STANDARD
    assert sub_module.TIER_PRICES_GBP["standard"] == 9.99


def test_stripe_trial_will_end_webhook_no_longer_sends(cols, monkeypatch):
    _run(billing.handle_event(_stripe_event("trialing")))
    res = _run(billing.handle_event({"id": "tw", "type": "customer.subscription.trial_will_end",
                                     "data": {"object": {"id": "sub_1", "customer": "cus_1", "metadata": {"uid": UID}}}}))
    assert res["result"]["notified"] is False


# ── eligibility: never granted twice ─────────────────────────────────────────

def test_fresh_user_is_eligible(cols):
    assert _run(trial_plan.trial_block_reason(UID)) is None


def test_same_user_is_refused(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(status="expired", expires_at=_now() - timedelta(days=1)))
    assert _run(trial_plan.trial_block_reason(UID)) == "already_used"


def test_gmail_spelling_of_the_same_person_is_refused(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(user_id="a.b.c@gmail.com", status="expired"))
    cols["linked_identities_col"].docs.append(
        {"_id": "email:abc@gmail.com", "provider": "email", "user_id": "a.b.c@gmail.com"})
    assert _run(trial_plan.trial_block_reason("abc@gmail.com")) == "identity_already_used"


def test_eligibility_never_scans_every_trial(cols):
    for i in range(50):
        cols["subscriptions_col"].docs.append(_trial_doc(user_id=f"u{i}@example.com", status="expired"))
    seen = []
    real = cols["subscriptions_col"].find
    cols["subscriptions_col"].find = lambda q=None, p=None: (seen.append(q), real(q, p))[1]
    assert _run(trial_plan.trial_block_reason(UID)) is None
    assert all(q and ("user_id" in q or "provider_subscription_id" in q) for q in seen), seen


def test_linked_identity_alias_is_refused(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(user_id="first@gmail.com", status="expired"))
    cols["linked_identities_col"].docs.append(
        {"_id": f"email:{config_module._gmail_key(OTHER)}", "provider": "email", "user_id": "first@gmail.com"})
    assert _run(trial_plan.trial_block_reason(OTHER)) == "identity_already_used"


def test_another_sorted_account_on_the_same_store_account_is_refused(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(
        user_id=OTHER, provider="apple", source="apple", provider_subscription_id="orig-1",
        stripe_subscription_id=None, status="expired"))
    cols["subscriptions_col"].docs.append({
        "_id": "mine", "user_id": UID, "provider": "apple", "source": "apple",
        "provider_subscription_id": "orig-1", "status": "active", "tier": "standard"})
    assert _run(trial_plan.trial_block_reason(UID)) == "store_account_already_used"


def test_checkout_refuses_a_second_trial_for_an_identity_that_had_one(cols, monkeypatch):
    cols["subscriptions_col"].docs.append(_trial_doc(user_id="first@gmail.com", status="expired"))
    cols["linked_identities_col"].docs.append(
        {"_id": "email:first@gmail.com", "provider": "email", "user_id": "first@gmail.com"})
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    with pytest.raises(billing.BillingError, match="already been used"):
        _run(billing.create_checkout_session(
            "f.irst@gmail.com", kind="subscription", target="standard", billing_period="monthly", trial=True,
            success_url="https://app/s", cancel_url="https://app/c"))


def test_store_trial_for_someone_who_had_one_is_flagged_not_silently_granted(cols):
    from app.services import store_subscriptions as seam
    cols["subscriptions_col"].docs.append(_trial_doc(user_id="first@gmail.com", status="expired"))
    cols["linked_identities_col"].docs.append(
        {"_id": "email:first@gmail.com", "provider": "email", "user_id": "first@gmail.com"})
    res = _run(seam.upsert_store_subscription(
        "f.irst@gmail.com", "google", tier="standard", billing_period="monthly", status="trialing",
        expires_at=_now() + timedelta(days=14), provider_subscription_id="tok-1",
        trial_ends_at=_now() + timedelta(days=14), trial_started_at=_now()))
    assert res["handled"] is True
    doc = next(d for d in cols["subscriptions_col"].docs if d["user_id"] == "f.irst@gmail.com")
    assert doc["trial_repeat"] == "identity_already_used" and doc["ops_note"]


# ── choices ──────────────────────────────────────────────────────────────────

class _StripeRecorder:
    def __init__(self):
        self.calls = []
        rec = self

        class Subscription:
            @staticmethod
            def retrieve(sid):
                return {"id": sid, "items": {"data": [{"id": "si_1", "price": {"id": "price_standard"}}]}}

            @staticmethod
            def modify(sid, **kw):
                rec.calls.append(("modify", sid, kw))

        class SubscriptionSchedule:
            @staticmethod
            def create(**kw):
                rec.calls.append(("schedule", kw))
                return {"id": "sched_1", "phases": [{"start_date": 1, "end_date": 2}]}

            @staticmethod
            def modify(sid, **kw):
                rec.calls.append(("schedule_modify", sid, kw))

        self.Subscription, self.SubscriptionSchedule = Subscription, SubscriptionSchedule


@pytest.fixture
def stripe_rec(monkeypatch):
    rec = _StripeRecorder()
    monkeypatch.setattr(billing, "stripe", rec)
    monkeypatch.setattr(billing, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    return rec


def _start_trial(cols, **kw):
    cols["subscriptions_col"].docs.append(_trial_doc(**kw))


@pytest.mark.parametrize("choice,price", [("lite", "price_lite"), ("plus", "price_plus"), ("standard", "price_standard")])
def test_stripe_choice_swaps_the_price_at_trial_end_and_changes_nothing_now(cols, stripe_rec, choice, price):
    _start_trial(cols)
    res = _run(trial_plan.choose_plan(UID, choice, "monthly"))
    kind, sid, kw = stripe_rec.calls[0]
    assert kind == "modify" and kw["items"] == [{"id": "si_1", "price": price}] and kw["proration_behavior"] == "none"
    assert "trial_end" not in kw and "trial_period_days" not in kw
    doc = cols["subscriptions_col"].docs[0]
    assert doc["plan_choice"]["tier"] == choice and doc["status"] == "trialing"
    assert pick_subscription_doc([doc])[1].tier == Tier.STANDARD  # entitlement unchanged until renewal
    assert res["effective_at"]


def test_statements_choice_cancels_at_period_end(cols, stripe_rec):
    _start_trial(cols)
    _run(trial_plan.choose_plan(UID, "statements"))
    assert stripe_rec.calls[0][2] == {"cancel_at_period_end": True}
    doc = cols["subscriptions_col"].docs[0]
    assert doc["cancel_at_period_end"] is True and doc["status"] == "trialing"


def test_downgrade_of_a_paying_subscriber_is_scheduled_for_renewal(cols, stripe_rec):
    _start_trial(cols, status="active", trial_tier="standard", tier="plus", billing_period="monthly",
                 expires_at=_now() + timedelta(days=10))
    _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    assert [c[0] for c in stripe_rec.calls] == ["schedule", "schedule_modify"]
    phases = stripe_rec.calls[1][2]["phases"]
    assert phases[0]["items"][0]["price"] == "price_standard" and phases[1]["items"][0]["price"] == "price_lite"
    assert cols["subscriptions_col"].docs[0]["tier"] == "plus"  # still Plus until renewal


def test_paying_subscriber_cannot_use_the_choice_to_upgrade(cols, stripe_rec):
    _start_trial(cols, status="active", tier="lite", expires_at=_now() + timedelta(days=10))
    with pytest.raises(trial_plan.PlanChoiceError):
        _run(trial_plan.choose_plan(UID, "plus", "monthly"))
    assert stripe_rec.calls == []


def test_bad_choice_and_no_subscription_are_refused(cols, stripe_rec):
    with pytest.raises(trial_plan.PlanChoiceError):
        _run(trial_plan.choose_plan(UID, "lite"))
    _start_trial(cols)
    with pytest.raises(trial_plan.PlanChoiceError):
        _run(trial_plan.choose_plan(UID, "gold"))
    with pytest.raises(trial_plan.PlanChoiceError):
        _run(trial_plan.choose_plan(UID, "lite", "six_months"))


@pytest.mark.parametrize("provider,action", [("apple", "crossgrade"), ("google", "deferred_replacement")])
def test_store_choice_records_intent_and_returns_the_store_action(cols, provider, action):
    _start_trial(cols, provider=provider, source=provider, stripe_subscription_id=None)
    res = _run(trial_plan.choose_plan(UID, "lite", "annual"))
    assert res["store_action"] == {"provider": provider, "action": action,
                                   "product_id": "sorted.lite.annual", "effective_at": "renewal"}
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "lite"
    cancel = _run(trial_plan.choose_plan(UID, "statements"))
    assert cancel["store_action"]["action"] == "cancel_in_store"


# ── day-12 reminder ──────────────────────────────────────────────────────────

class _Email:
    def __init__(self):
        self.sent = []

    async def send(self, *, to, subject, text, html=None):
        self.sent.append((to, subject, text))


@pytest.fixture
def outbox(monkeypatch, cols):
    from app.services import email_provider
    email = _Email()
    monkeypatch.setattr(email_provider, "_provider_override", email)
    pushes = []

    async def push(uid, title, body, url="/"):
        pushes.append((uid, title, body, url))
        return {}
    cols["accounts_col"].docs.extend({"user_id": UID, "n": i} for i in range(3))
    monkeypatch.setattr(sync_worker, "send_push_to_user", push)
    monkeypatch.setattr(sync_worker, "subscriptions_col", cols["subscriptions_col"])
    return SimpleNamespace(email=email, pushes=pushes)


def test_day_12_reminder_has_real_usage_prices_and_is_sent_once(cols, outbox):
    _start_trial(cols)
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 1
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 0
    assert len(outbox.pushes) == 1 and len(outbox.email.sent) == 1
    text = outbox.pushes[0][2]
    assert "37 of 150 Penny messages" in text and "3 accounts connected" in text
    assert "£5.99" in text and "£9.99" in text and "£12.99" in text
    assert "moves to Standard at £9.99 a month" in text
    assert not any(w in (text + outbox.email.sent[0][2]).lower() for w in ("save", "—"))
    assert cols["subscriptions_col"].docs[0]["trial_reminder_sent_at"] is not None


def test_day_12_reminder_concurrent_claims_send_once(cols, outbox):
    _start_trial(cols)
    doc = dict(cols["subscriptions_col"].docs[0])

    async def two():
        return await asyncio.gather(
            trial_plan.send_day12_reminder(doc, subs_col=cols["subscriptions_col"], push=_push_to(outbox)),
            trial_plan.send_day12_reminder(doc, subs_col=cols["subscriptions_col"], push=_push_to(outbox)))
    results = _run(two())
    assert sorted(r["sent"] for r in results) == [False, True]


def _push_to(outbox):
    async def push(uid, title, body, url="/"):
        outbox.pushes.append((uid, title, body, url))
        return {}
    return push


def test_reminder_not_sent_early_or_when_cancelled_but_sent_when_a_plan_is_stored(cols, outbox):
    _start_trial(cols, ends=_now() + timedelta(days=5))
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 0
    cols["subscriptions_col"].docs[0].update(
        trial_ends_at=_now() + timedelta(days=1),
        plan_choice={"tier": "lite", "billing_period": "monthly"})
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 1
    assert "moves to Lite at £5.99 a month" in outbox.pushes[0][2]
    cols["subscriptions_col"].docs[0].pop("trial_reminder_sent_at")
    cols["subscriptions_col"].docs[0]["cancel_at_period_end"] = True
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 0
    assert len(outbox.pushes) == 1


def test_failed_push_clears_the_claim_so_the_next_run_retries(cols, monkeypatch, outbox):
    _start_trial(cols)

    async def boom(uid, title, body, url="/"):
        raise RuntimeError("down")
    monkeypatch.setattr(sync_worker, "send_push_to_user", boom)
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 0
    assert cols["subscriptions_col"].docs[0].get("trial_reminder_sent_at") is None


def test_apple_and_google_trials_get_the_reminder_too(cols, outbox):
    _start_trial(cols, provider="apple", source="apple", stripe_subscription_id=None)
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 1


# ── paywall data contract ────────────────────────────────────────────────────

def test_trial_state_is_the_contract_b66_reads(cols):
    _start_trial(cols, ends=_now() + timedelta(days=2, hours=1))
    doc = cols["subscriptions_col"].docs[0]
    sub = pick_subscription_doc([doc])[1]
    block = _run(trial_plan.trial_state(UID, doc, sub))
    assert block["active"] is True and block["days_left"] == 3 and block["tier"] == "standard"
    assert block["usage"] == {"penny_used": 37, "penny_limit": 150, "accounts": 0}
    assert [c["tier"] for c in block["choices"]] == ["lite", "standard", "plus", "statements"]
    assert [c["price_gbp"] for c in block["choices"]] == [5.99, 9.99, 12.99, 0.0]
    assert [c["default"] for c in block["choices"]] == [False, True, False, False]
    assert block["choice"] is None and block["eligible"] is False
    assert block["reminder_due"] is False  # more than 2 days out
    assert block["renewal_plan"]["tier"] == "standard" and block["renewal_plan"]["price_gbp"] == 9.99
    doc["trial_ends_at"] = _now() + timedelta(days=1)
    assert _run(trial_plan.trial_state(UID, doc, sub))["reminder_due"] is True


def test_trial_state_for_someone_with_no_trial(cols):
    sub = pick_subscription_doc([])[1]
    block = _run(trial_plan.trial_state(UID, None, sub))
    assert block["active"] is False and block["eligible"] is True and block["choices"] == []


# ── legacy six-month subscribers are untouched ───────────────────────────────

def test_legacy_six_month_subscriber_is_unchanged():
    doc = {"user_id": UID, "provider": "stripe", "source": "stripe", "stripe_subscription_id": "s",
           "tier": "lite", "status": "active", "billing_period": "six_months",
           "expires_at": _now() + timedelta(days=90)}
    sub = pick_subscription_doc([doc])[1]
    assert sub.tier == Tier.LITE and sub.billing_period == "six_months" and sub.plan_choice is None
    from app.core.store_catalogue import build_catalogue
    assert build_catalogue()["sorted.lite.six_months"].legacy is True
    assert sub_module.billing_period_detail("lite", "six_months")["total"] == 31.99
    assert "six_months" not in sub_module.SUBSCRIPTION_PERIODS_ENABLED


# ── audit follow-ups ─────────────────────────────────────────────────────────

def test_a_pending_downgrade_on_a_paying_subscriber_survives_stripe_updates(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(
        status="active", tier="plus", billing_period="monthly", trial_tier="standard",
        plan_choice={"tier": "lite", "billing_period": "monthly"}, expires_at=_now() + timedelta(days=10)))
    _run(billing.handle_event(_stripe_event("active", price="price_plus", trial=False, eid="sched")))
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "lite"


def test_store_trial_reminder_points_at_the_store_not_settings():
    usage = {"penny_used": 4, "penny_limit": 150, "accounts": 2}
    assert "App Store" in trial_plan.reminder_copy(usage, "monthly", "apple")[1]
    assert "Google Play" in trial_plan.reminder_copy(usage, "monthly", "google")[1]
    assert "Settings, Your plan" in trial_plan.reminder_copy(usage, "monthly", "stripe")[1]
    plus = {"tier": "plus", "billing_period": "annual", "price_gbp": 129.99}
    assert "moves to Plus at £129.99 a year" in trial_plan.reminder_copy(usage, "annual", "stripe", plus)[1]
    st = {"tier": "statements", "billing_period": None, "price_gbp": 0.0}
    assert "Statements" in trial_plan.reminder_copy(usage, "monthly", "stripe", st)[1]


def test_connector_prompt_never_suggests_a_plan_without_the_connector():
    assert upgrade_prompt("statements", "connector")["suggested_tier"] == "standard"
    assert upgrade_prompt("lite", "connector")["suggested_limit"] == 5000


# ── the plan picked at checkout is the renewal plan (Kevin 2026-12-06) ───────

@pytest.mark.parametrize("pick", ["lite", "plus", "standard"])
def test_stripe_pick_at_checkout_is_stored_and_renews_on_the_pick_at_day_14(cols, pick):
    price = f"price_{pick}"
    _run(billing.handle_event(_stripe_event("trialing", price=price)))
    doc = cols["subscriptions_col"].docs[0]
    assert doc["plan_choice"]["tier"] == pick and doc["plan_choice"]["source"] == "checkout"
    sub = pick_subscription_doc([doc])[1]
    # Kevin 2026-12-07: a Plus pick is a Plus trial; Lite and Standard picks are Standard trials
    assert sub.tier == (Tier.PLUS if pick == "plus" else Tier.STANDARD) and sub.billed_tier == TIER_BY_NAME[pick]
    assert doc["trial_tier"] == ("plus" if pick == "plus" else "standard")
    block = _run(trial_plan.trial_state(UID, doc, sub))
    assert block["renewal_plan"]["tier"] == pick
    _run(billing.handle_event(_stripe_event("active", price=price, trial=False, eid="e2")))
    doc = cols["subscriptions_col"].docs[0]
    assert pick_subscription_doc([doc])[1].tier == TIER_BY_NAME[pick] and "plan_choice" not in doc


def test_pick_lite_then_change_to_standard_renews_on_standard(cols, stripe_rec):
    _run(billing.handle_event(_stripe_event("trialing", price="price_lite")))
    cols["subscriptions_col"].docs[0]["_id"] = "d1"
    _run(trial_plan.choose_plan(UID, "standard", "monthly"))
    assert stripe_rec.calls[0][2]["items"] == [{"id": "si_1", "price": "price_standard"}]
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "standard"
    _run(billing.handle_event(_stripe_event("trialing", price="price_standard", eid="e2")))
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "standard"
    _run(billing.handle_event(_stripe_event("active", price="price_standard", trial=False, eid="e3")))
    assert pick_subscription_doc([cols["subscriptions_col"].docs[0]])[1].tier == Tier.STANDARD


@pytest.mark.parametrize("provider,action,pick", [("apple", "crossgrade", "lite"), ("google", "deferred_replacement", "plus")])
def test_store_trial_records_the_picked_plan_and_names_the_store_action(cols, provider, action, pick):
    _start_trial(cols, provider=provider, source=provider, stripe_subscription_id=None)
    res = _run(trial_plan.record_renewal_plan(UID, {"tier": pick, "billing_period": "annual"}))
    assert res["store_action"]["action"] == action and res["store_action"]["product_id"] == f"sorted.{pick}.annual"
    doc = cols["subscriptions_col"].docs[0]
    assert trial_plan.renewal_plan_of(doc)["tier"] == pick
    same = _run(trial_plan.record_renewal_plan(UID, {"tier": "standard", "billing_period": "monthly"}))
    assert same["store_action"] == {"provider": provider, "action": "none"}
    assert _run(trial_plan.record_renewal_plan(UID, "junk")) is None


def test_statements_then_changing_mind_uncancels_and_keeps_the_new_plan(cols, stripe_rec):
    _run(billing.handle_event(_stripe_event("trialing", price="price_standard")))
    cols["subscriptions_col"].docs[0]["_id"] = "d1"
    _run(trial_plan.choose_plan(UID, "statements"))
    assert cols["subscriptions_col"].docs[0]["cancel_at_period_end"] is True
    _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    kinds = [c[2] for c in stripe_rec.calls if c[0] == "modify"]
    assert {"cancel_at_period_end": False} in kinds
    doc = cols["subscriptions_col"].docs[0]
    assert doc["cancel_at_period_end"] is False and doc["plan_choice"]["tier"] == "lite"


# ── Plus pick is a Plus trial (Kevin 2026-12-07), same on every platform ─────

def test_trial_tier_follows_the_pick():
    assert trial_plan.trial_tier_for("plus") == "plus"
    assert [trial_plan.trial_tier_for(t) for t in ("lite", "standard", "max")] == ["standard", "standard", "plus"]


def test_plus_trial_is_entitled_plus_with_300_penny_and_the_marker_survives_later_events(cols):
    _run(billing.handle_event(_stripe_event("trialing", price="price_plus")))
    doc = cols["subscriptions_col"].docs[0]
    sub = pick_subscription_doc([doc])[1]
    assert doc["trial_tier"] == "plus" and sub.tier == Tier.PLUS
    assert sub.limit("penny_messages_per_month") == 300
    _run(billing.handle_event(_stripe_event("trialing", price="price_lite", eid="swap")))  # changed down mid-trial
    doc = cols["subscriptions_col"].docs[0]
    assert doc["trial_tier"] == "plus" and doc["tier"] == "lite"
    assert pick_subscription_doc([doc])[1].tier == Tier.PLUS  # still Plus until renewal
    _run(billing.handle_event(_stripe_event("active", price="price_lite", trial=False, eid="end")))
    assert pick_subscription_doc([cols["subscriptions_col"].docs[0]])[1].tier == Tier.LITE


@pytest.mark.parametrize("provider", ["apple", "google"])
@pytest.mark.parametrize("tier,expected", [("plus", "plus"), ("standard", "standard"), ("lite", "standard")])
def test_store_trial_is_entitled_by_the_pick(cols, provider, tier, expected):
    from app.services import store_subscriptions as seam
    _run(seam.upsert_store_subscription(
        UID, provider, tier=tier, billing_period="monthly", status="trialing",
        expires_at=_now() + timedelta(days=14), provider_subscription_id="orig-x",
        trial_ends_at=_now() + timedelta(days=14), trial_started_at=_now()))
    doc = cols["subscriptions_col"].docs[0]
    assert doc["trial_tier"] == expected
    assert pick_subscription_doc([doc])[1].tier == TIER_BY_NAME[expected]


def test_plus_trial_reminder_says_300_and_the_plus_price(cols, outbox, monkeypatch):
    async def usage(uid, persist=True):
        return {"used": 120, "limit": 300, "tier": "plus"}
    monkeypatch.setattr(sub_module, "penny_allowance", usage)
    _start_trial(cols, tier="plus", trial_tier="plus", plan_choice={"tier": "plus", "billing_period": "monthly"})
    assert _run(sync_worker.task_trial_reminder({}))["sent"] == 1
    text = outbox.pushes[0][2]
    assert "120 of 300 Penny messages" in text and "moves to Plus at £12.99 a month" in text


def test_plus_trial_changed_down_applies_at_renewal_on_every_platform(cols, stripe_rec):
    _start_trial(cols, tier="plus", trial_tier="plus")
    res = _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    assert stripe_rec.calls[0][2]["items"] == [{"id": "si_1", "price": "price_lite"}]
    assert pick_subscription_doc(cols["subscriptions_col"].docs)[1].tier == Tier.PLUS
    cols["subscriptions_col"].docs.clear()
    for provider, action in (("apple", "crossgrade"), ("google", "deferred_replacement")):
        cols["subscriptions_col"].docs[:] = [_trial_doc(provider=provider, source=provider, tier="plus",
                                                        trial_tier="plus", stripe_subscription_id=None)]
        res = _run(trial_plan.choose_plan(UID, "standard", "monthly"))
        assert res["store_action"]["action"] == action and res["store_action"]["effective_at"] == "renewal"


def test_apple_standard_trial_changed_up_to_plus_is_an_honest_immediate_upgrade(cols):
    _start_trial(cols, provider="apple", source="apple", stripe_subscription_id=None)
    res = _run(trial_plan.choose_plan(UID, "plus", "annual"))
    a = res["store_action"]
    assert (a["action"], a["effective_at"], a["ends_trial"], a["product_id"]) == ("upgrade", "now", True, "sorted.plus.annual")
    assert "plan_choice" not in cols["subscriptions_col"].docs[0]  # not a renewal choice; Apple's notification moves the plan
    doc = cols["subscriptions_col"].docs[0]
    block = _run(trial_plan.trial_state(UID, doc, pick_subscription_doc([doc])[1]))
    plus = next(c for c in block["choices"] if c["tier"] == "plus")
    assert plus["effective_at"] == "now" and plus["ends_trial"] is True


@pytest.mark.parametrize("provider", ["google", "stripe"])
def test_plus_up_from_a_standard_trial_still_waits_for_renewal_off_apple(cols, stripe_rec, provider):
    _start_trial(cols, provider=provider, source=provider, **({"stripe_subscription_id": None} if provider == "google" else {}))
    block_doc = cols["subscriptions_col"].docs[0]
    block = _run(trial_plan.trial_state(UID, block_doc, pick_subscription_doc([block_doc])[1]))
    assert next(c for c in block["choices"] if c["tier"] == "plus")["effective_at"] == "renewal"
    assert _run(trial_plan.choose_plan(UID, "plus", "monthly"))["effective_at"]


def test_apple_plus_trial_bought_directly_needs_no_upgrade(cols):
    _start_trial(cols, provider="apple", source="apple", stripe_subscription_id=None, tier="plus", trial_tier="plus")
    res = _run(trial_plan.record_renewal_plan(UID, {"tier": "plus", "billing_period": "monthly"}))
    assert res["store_action"] == {"provider": "apple", "action": "none"}
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "plus"


def test_one_trial_per_person_whatever_the_plan(cols):
    from app.services import store_subscriptions as seam
    _run(seam.upsert_store_subscription(
        UID, "apple", tier="plus", billing_period="monthly", status="trialing",
        expires_at=_now() + timedelta(days=14), provider_subscription_id="orig-1",
        trial_ends_at=_now() + timedelta(days=14), trial_started_at=_now()))
    assert _run(trial_plan.trial_block_reason(UID)) == "already_used"
    _run(seam.upsert_store_subscription(
        UID, "google", tier="standard", billing_period="monthly", status="trialing",
        expires_at=_now() + timedelta(days=14), provider_subscription_id="tok-2",
        trial_ends_at=_now() + timedelta(days=14), trial_started_at=_now()))
    google = next(d for d in cols["subscriptions_col"].docs if d["provider"] == "google")
    assert google["trial_repeat"] == "already_used"
