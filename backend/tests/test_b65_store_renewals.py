"""B65 on Apple: the trial is a Standard trial, nothing chosen renews on
Standard at day 14, a downgrade chosen during the trial is recorded and lands
at renewal (never sooner), and a second Sorted account on the same Apple ID
never gets a second trial (B64 refusal). Fake signed payloads only."""
from datetime import timedelta

from app.core.subscription import Tier, pick_subscription_doc
from tests.test_apple_billing import (  # noqa: F401  (fixtures are used by name)
    NOW, OTHER, UID, _doc, _send, _tx, env, pki,
)

TRIAL_END = NOW + timedelta(days=14)


def _start_trial(env_, **kw):
    return _send(env_, "SUBSCRIBED", tx=_tx(
        env_, product="sorted.standard.monthly", original="orig-t", expires=TRIAL_END,
        offer=1, discount="FREE_TRIAL", price=0, **kw))


def test_apple_trial_is_a_standard_trial_with_the_marker(env):
    _start_trial(env)
    d = _doc(env)
    assert d["status"] == "trialing" and d["tier"] == "standard" and d["trial_tier"] == "standard"
    assert pick_subscription_doc([d])[1].tier == Tier.STANDARD


def test_day_14_with_nothing_chosen_renews_on_standard(env):
    _start_trial(env)
    later = NOW + timedelta(days=14, minutes=1)
    _send(env, "DID_RENEW", signed=later, tx=_tx(
        env, product="sorted.standard.monthly", original="orig-t", purchase=later,
        expires=later + timedelta(days=30), signed=later))
    d = _doc(env)
    assert d["status"] == "active" and d["tier"] == "standard"
    assert pick_subscription_doc([d])[1].tier == Tier.STANDARD


def test_downgrade_chosen_in_trial_is_recorded_and_applies_only_at_renewal(env):
    _start_trial(env)
    t1 = NOW + timedelta(days=12)
    res = _send(env, "DID_CHANGE_RENEWAL_PREF", subtype="DOWNGRADE", signed=t1,
                tx=_tx(env, product="sorted.standard.monthly", original="orig-t", expires=TRIAL_END, signed=t1),
                renewal={"autoRenewProductId": "sorted.lite.monthly", "autoRenewStatus": 1})
    assert res["result"]["handled"] is False
    d = _doc(env)
    assert d["plan_choice"]["tier"] == "lite" and d["tier"] == "standard" and d["status"] == "trialing"
    assert pick_subscription_doc([d])[1].tier == Tier.STANDARD  # still the Standard trial
    later = NOW + timedelta(days=14, minutes=1)
    _send(env, "DID_RENEW", signed=later, tx=_tx(
        env, product="sorted.lite.monthly", original="orig-t", purchase=later,
        expires=later + timedelta(days=30), signed=later))
    d = _doc(env)
    assert d["tier"] == "lite" and d["status"] == "active" and "plan_choice" not in d
    assert pick_subscription_doc([d])[1].tier == Tier.LITE


def test_statements_choice_means_the_store_cancel_ends_it_at_period_end(env):
    _start_trial(env)
    t1 = NOW + timedelta(days=12)
    _send(env, "DID_CHANGE_RENEWAL_STATUS", subtype="AUTO_RENEW_DISABLED", signed=t1,
          tx=_tx(env, product="sorted.standard.monthly", original="orig-t", expires=TRIAL_END, signed=t1))
    d = _doc(env)
    assert d["cancel_at_period_end"] is True and d["status"] == "trialing"
    end = TRIAL_END + timedelta(minutes=1)
    _send(env, "EXPIRED", signed=end, tx=_tx(
        env, product="sorted.standard.monthly", original="orig-t", expires=TRIAL_END, signed=end))
    assert _doc(env)["status"] == "expired"


def test_second_sorted_account_on_the_same_apple_id_gets_no_second_trial(env):
    _start_trial(env)
    t1 = NOW + timedelta(seconds=30)
    _send(env, "SUBSCRIBED", signed=t1, tx=_tx(
        env, uid=OTHER, product="sorted.standard.monthly", original="orig-t", expires=TRIAL_END,
        offer=1, discount="FREE_TRIAL", price=0, signed=t1))
    assert [d["user_id"] for d in env["subscriptions_col"].docs if d.get("provider") == "apple"] == [UID]


def test_apple_upgrade_is_the_store_s_immediate_change_and_is_followed(env):
    """Documented limit: Apple applies an upgrade at once and bills it, so the
    server follows the paid product rather than under-serve."""
    _start_trial(env)
    t1 = NOW + timedelta(days=12)
    _send(env, "DID_CHANGE_RENEWAL_PREF", subtype="UPGRADE", signed=t1, tx=_tx(
        env, product="sorted.plus.monthly", original="orig-t", signed=t1, expires=t1 + timedelta(days=30)))
    d = _doc(env)
    assert d["tier"] == "plus" and d["status"] == "active"


def test_plus_trial_bought_on_the_plus_product_is_a_plus_trial_and_renews_on_plus(env):
    _send(env, "SUBSCRIBED", tx=_tx(
        env, product="sorted.plus.monthly", original="orig-p", expires=TRIAL_END,
        offer=1, discount="FREE_TRIAL", price=0))
    d = _doc(env)
    assert d["status"] == "trialing" and d["tier"] == "plus" and d["trial_tier"] == "plus"
    assert pick_subscription_doc([d])[1].tier == Tier.PLUS
    later = NOW + timedelta(days=14, minutes=1)
    _send(env, "DID_RENEW", signed=later, tx=_tx(
        env, product="sorted.plus.monthly", original="orig-p", purchase=later,
        expires=later + timedelta(days=30), signed=later))
    assert _doc(env)["status"] == "active" and pick_subscription_doc([_doc(env)])[1].tier == Tier.PLUS


def test_plus_trial_changed_down_on_apple_lands_at_renewal(env):
    _send(env, "SUBSCRIBED", tx=_tx(
        env, product="sorted.plus.monthly", original="orig-p", expires=TRIAL_END,
        offer=1, discount="FREE_TRIAL", price=0))
    t1 = NOW + timedelta(days=12)
    _send(env, "DID_CHANGE_RENEWAL_PREF", subtype="DOWNGRADE", signed=t1,
          tx=_tx(env, product="sorted.plus.monthly", original="orig-p", expires=TRIAL_END, signed=t1),
          renewal={"autoRenewProductId": "sorted.standard.monthly", "autoRenewStatus": 1})
    assert pick_subscription_doc([_doc(env)])[1].tier == Tier.PLUS and _doc(env)["plan_choice"]["tier"] == "standard"
    later = NOW + timedelta(days=14, minutes=1)
    _send(env, "DID_RENEW", signed=later, tx=_tx(
        env, product="sorted.standard.monthly", original="orig-p", purchase=later,
        expires=later + timedelta(days=30), signed=later))
    assert pick_subscription_doc([_doc(env)])[1].tier == Tier.STANDARD
