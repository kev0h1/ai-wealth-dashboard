"""B69: a store trial-choice never persists a plan from the client, it returns
the store_action to perform and reports pending_store_confirmation; the
Stripe path, where the server swaps the price itself, is unchanged; one trial
per person across products and platforms."""
import pytest

from app.core.subscription import pick_subscription_doc
from app.services import store_subscriptions as seam
from app.services import trial_plan
from tests.test_b65_trial_reshape import (  # noqa: F401  (fixtures are used by name)
    UID, _now, _run, _start_trial, _trial_doc, cols, stripe_rec,
)
from datetime import timedelta


@pytest.mark.parametrize("provider,action", [("apple", "crossgrade"), ("google", "manage_subscription")])
def test_native_trial_choice_persists_no_plan_and_returns_a_store_action(cols, provider, action):
    _start_trial(cols, provider=provider, source=provider, stripe_subscription_id=None, tier="standard")
    before = {k: v for k, v in cols["subscriptions_col"].docs[0].items() if k != "store_change_requested"}
    res = _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    assert res["store_action"]["action"] == action and res["store_action"]["product_id"] == "sorted.lite.monthly"
    assert res["pending_store_confirmation"] is True
    doc = cols["subscriptions_col"].docs[0]
    assert {k: v for k, v in doc.items() if k != "store_change_requested"} == before  # no plan_choice, no tier change
    block = _run(trial_plan.trial_state(UID, doc, pick_subscription_doc([doc])[1]))
    assert block["renewal_plan"]["tier"] == "standard"  # the confirmed plan, not the request
    assert block["pending_store_confirmation"]["tier"] == "lite"
    reminder = trial_plan.reminder_copy({"penny_used": 1, "penny_limit": 150, "accounts": 1}, "monthly", provider,
                                        block["renewal_plan"])[1]
    assert "moves to Standard" in reminder


def test_stripe_choice_is_still_recorded_by_the_server(cols, stripe_rec):
    _start_trial(cols)
    res = _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    assert "store_action" not in res and "pending_store_confirmation" not in res
    assert cols["subscriptions_col"].docs[0]["plan_choice"]["tier"] == "lite"
    assert stripe_rec.calls


def test_a_lite_store_trial_after_any_earlier_trial_is_flagged_not_a_second_trial(cols):
    cols["subscriptions_col"].docs.append(_trial_doc(_id="old", status="expired"))
    _run(seam.upsert_store_subscription(
        UID, "apple", tier="lite", billing_period="monthly", status="trialing",
        expires_at=_now() + timedelta(days=14), provider_subscription_id="orig-9",
        trial_ends_at=_now() + timedelta(days=14), trial_started_at=_now()))
    apple = next(d for d in cols["subscriptions_col"].docs if d.get("provider") == "apple")
    assert apple["trial_repeat"] == "already_used"
    assert _run(trial_plan.trial_eligible_for(UID)) is False


def test_an_unconfirmed_store_request_stops_showing_as_pending_after_three_days(cols):
    _start_trial(cols, provider="google", source="google", stripe_subscription_id=None)
    _run(trial_plan.choose_plan(UID, "lite", "monthly"))
    doc = cols["subscriptions_col"].docs[0]
    assert trial_plan.pending_store_confirmation(doc)["tier"] == "lite"
    doc["store_change_requested"]["requested_at"] = _now() - timedelta(days=4)
    assert trial_plan.pending_store_confirmation(doc) is None
