"""B69 on Play: every product (Lite, Standard, Plus) carries the free-trial
offer; the trial is entitled by the product bought (Lite gives Standard) and
the renewal plan is that product. A plan change is recorded only from Play's
deferred replacement report or the replacement purchase. Fake Play API only."""
import pytest

from app.core.subscription import Tier, pick_subscription_doc
from app.services import trial_plan
from tests.test_play_billing import (  # noqa: F401  (fixtures are used by name)
    T1, T2, UID, _run, env, play_billing, sub_doc, sub_payload,
)


@pytest.mark.parametrize("product,tier,entitled", [
    ("sorted.lite.monthly", "lite", Tier.STANDARD),
    ("sorted.standard.monthly", "standard", Tier.STANDARD),
    ("sorted.plus.monthly", "plus", Tier.PLUS),
])
def test_trial_on_the_picked_product_renews_on_that_product(env, product, tier, entitled):
    env.api.subs[T1] = sub_payload(product, offer="free-trial", start_days_ago=0, expiry_days=14)
    _run(play_billing.process_subscription(T1))
    d = sub_doc(env)
    assert d["status"] == "trialing" and d["tier"] == tier and d["trial_tier"] == entitled.name.lower()
    assert pick_subscription_doc([d])[1].tier == entitled
    assert trial_plan.renewal_plan_of(d)["tier"] == tier and "plan_choice" not in d


def test_play_deferred_replacement_report_updates_the_plan_then_the_replacement_applies(env):
    env.api.subs[T1] = sub_payload("sorted.standard.monthly", offer="free-trial", start_days_ago=0, expiry_days=14)
    _run(play_billing.process_subscription(T1))
    env.cols["subscriptions_col"].docs[0]["store_change_requested"] = {"tier": "lite", "billing_period": "monthly"}
    queued = sub_payload("sorted.standard.monthly", offer="free-trial", start_days_ago=0, expiry_days=14)
    queued["lineItems"][0]["deferredItemReplacement"] = {"productId": "sorted.lite.monthly"}
    env.api.subs[T1] = queued
    _run(play_billing.process_subscription(T1))
    d = sub_doc(env)
    assert trial_plan.renewal_plan_of(d)["tier"] == "lite" and d["tier"] == "standard"
    assert trial_plan.pending_store_confirmation(d) is None
    assert pick_subscription_doc([d])[1].tier == Tier.STANDARD  # still the trial
    env.api.subs[T2] = sub_payload("sorted.lite.monthly", linked=T1)  # the replacement purchase at renewal
    _run(play_billing.process_subscription(T2))
    d = sub_doc(env)
    assert d["tier"] == "lite" and d["status"] == "active" and "plan_choice" not in d
