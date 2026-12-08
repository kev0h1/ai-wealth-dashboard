"""B69 on Apple: a trial is bought on the picked product (each of Lite,
Standard and Plus has its own 14-day offer). Lite and Standard picks are a
Standard trial, a Plus pick a Plus trial, and the renewal plan is the product
bought. A change of renewal plan is recorded only from Apple's own renewal
info. Fake signed payloads only."""
from datetime import timedelta

import pytest

from app.core.subscription import Tier, pick_subscription_doc
from app.services import trial_plan
from tests.test_apple_billing import (  # noqa: F401  (fixtures are used by name)
    NOW, UID, _doc, _send, _tx, env, pki,
)

TRIAL_END = NOW + timedelta(days=14)


def _trial(env_, product):
    return _send(env_, "SUBSCRIBED", tx=_tx(
        env_, product=product, original="orig-b69", expires=TRIAL_END,
        offer=1, discount="FREE_TRIAL", price=0))


@pytest.mark.parametrize("product,tier,entitled", [
    ("sorted.lite.monthly", "lite", Tier.STANDARD),
    ("sorted.standard.monthly", "standard", Tier.STANDARD),
    ("sorted.plus.monthly", "plus", Tier.PLUS),
])
def test_trial_on_the_picked_product_renews_on_that_product(env, product, tier, entitled):
    _trial(env, product)
    d = _doc(env)
    assert d["status"] == "trialing" and d["tier"] == tier
    assert d["trial_tier"] == entitled.name.lower()
    assert pick_subscription_doc([d])[1].tier == entitled
    renewal = trial_plan.renewal_plan_of(d)
    assert renewal["tier"] == tier and renewal["source"] == "purchase" and "plan_choice" not in d
    later = NOW + timedelta(days=14, minutes=1)
    _send(env, "DID_RENEW", signed=later, tx=_tx(
        env, product=product, original="orig-b69", purchase=later,
        expires=later + timedelta(days=30), signed=later))
    d = _doc(env)
    assert d["status"] == "active" and pick_subscription_doc([d])[1].tier == Tier[tier.upper()]


def test_a_confirmed_renewal_product_change_updates_the_plan(env):
    _trial(env, "sorted.standard.monthly")
    d = _doc(env)
    env["subscriptions_col"].docs[0]["store_change_requested"] = {"tier": "lite", "billing_period": "monthly"}
    assert trial_plan.pending_store_confirmation(env["subscriptions_col"].docs[0])["tier"] == "lite"
    t1 = NOW + timedelta(days=12)
    _send(env, "DID_CHANGE_RENEWAL_PREF", subtype="DOWNGRADE", signed=t1,
          tx=_tx(env, product="sorted.standard.monthly", original="orig-b69", expires=TRIAL_END, signed=t1),
          renewal={"autoRenewProductId": "sorted.lite.monthly", "autoRenewStatus": 1})
    d = _doc(env)
    assert trial_plan.renewal_plan_of(d)["tier"] == "lite" and d["tier"] == "standard"
    assert "store_change_requested" not in d and trial_plan.pending_store_confirmation(d) is None
    assert pick_subscription_doc([d])[1].tier == Tier.STANDARD  # entitlement unchanged until renewal
