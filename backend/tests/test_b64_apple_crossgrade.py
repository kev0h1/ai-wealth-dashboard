"""B64: two Sorted accounts on one Apple ID. Kevin 2026-12-05: the second
account's crossgrade is refused, the first keeps its plan. Fake signed
payloads only; Apple is never called."""
from datetime import timedelta

import pytest
from fastapi import HTTPException

import app.routers.billing as billing_router
import app.services.apple_billing as apple_billing
from tests.test_apple_billing import (  # noqa: F401  (fixtures are used by name)
    NOW, OTHER, UID, _notification, _run, _send, _signed_tx, _token, _tx, env, pki,
)


def _sub(env_, uid):
    return next((d for d in env_["subscriptions_col"].docs if d.get("provider") == "apple" and d["user_id"] == uid), None)


def _a_holds_lite(env_):
    _send(env_, "SUBSCRIBED", tx=_tx(env_, uid=UID, product="sorted.lite.monthly", original="orig-A"))
    assert _sub(env_, UID)["tier"] == "lite"


def test_client_crossgrade_by_b_is_refused_a_intact_and_flagged(env):
    _a_holds_lite(env)
    before = dict(_sub(env, UID))
    _token(env, OTHER)
    body = {"signed_transaction": _signed_tx(env, uid=OTHER, product="sorted.plus.monthly", original="orig-A")}
    with pytest.raises(HTTPException) as exc:
        _run(billing_router.apple_verify(body, {"email": OTHER}))
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "APPLE_ACCOUNT_MISMATCH"
    assert _sub(env, OTHER) is None  # B granted nothing
    a = _sub(env, UID)
    assert a["tier"] == before["tier"] and a["status"] == "active" and a["expires_at"] == before["expires_at"]
    assert a["apple_crossgrade"]["product_id"] == "sorted.plus.monthly"
    assert a["ops_note"] and "other@" not in repr(a["apple_crossgrade"])


def test_notification_crossgrade_to_lower_or_same_tier_keeps_a_untouched_and_never_grants_b(env):
    _a_holds_lite(env)
    res = _send(env, "SUBSCRIBED", tx=_tx(env, uid=OTHER, product="sorted.lite.annual", original="orig-A"))
    assert res["result"]["action"] == "crossgrade_refused"
    assert _sub(env, OTHER) is None
    a = _sub(env, UID)
    assert a["tier"] == "lite" and a["billing_period"] == "monthly" and a["apple_crossgrade"]


def test_notification_upgrade_to_higher_tier_follows_the_paid_product_on_a_never_b(env):
    _a_holds_lite(env)
    later = NOW + timedelta(seconds=30)
    _send(env, "DID_CHANGE_RENEWAL_PREF", subtype="UPGRADE", signed=later,
          tx=_tx(env, uid=OTHER, product="sorted.plus.monthly", original="orig-A", signed=later))
    assert _sub(env, OTHER) is None
    a = _sub(env, UID)
    assert a["tier"] == "plus" and a["status"] == "active" and a["apple_crossgrade"]
    assert len([d for d in env["subscriptions_col"].docs if d.get("provider") == "apple"]) == 1


def test_renewals_with_token_b_keep_a_entitled(env):
    _a_holds_lite(env)
    t1 = NOW + timedelta(seconds=10)
    _send(env, "SUBSCRIBED", signed=t1, tx=_tx(env, uid=OTHER, product="sorted.lite.monthly", original="orig-A", signed=t1))
    renewed = NOW + timedelta(days=30)
    new_end = renewed + timedelta(days=30)
    res = _send(env, "DID_RENEW", signed=renewed,
                tx=_tx(env, uid=OTHER, product="sorted.lite.monthly", original="orig-A", purchase=renewed, expires=new_end, signed=renewed))
    assert res["result"]["uid"] == UID and res["result"]["status"] == "active"
    a = _sub(env, UID)
    assert a["status"] == "active" and a["expires_at"].replace(microsecond=0) == new_end.replace(microsecond=0)
    assert _sub(env, OTHER) is None


def test_expiry_and_cancel_with_token_b_apply_to_a_not_b(env):
    _a_holds_lite(env)
    t1 = NOW + timedelta(seconds=10)
    _send(env, "DID_CHANGE_RENEWAL_STATUS", subtype="AUTO_RENEW_DISABLED", signed=t1,
          tx=_tx(env, uid=OTHER, original="orig-A", signed=t1))
    assert _sub(env, UID)["cancel_at_period_end"] is True
    t2 = NOW + timedelta(seconds=20)
    _send(env, "EXPIRED", signed=t2, tx=_tx(env, uid=OTHER, original="orig-A", signed=t2))
    assert _sub(env, UID)["status"] == "expired"
    assert _sub(env, OTHER) is None


def test_a_own_renewal_and_a_distinct_b_subscription_are_unaffected(env):
    _a_holds_lite(env)
    _send(env, "SUBSCRIBED", tx=_tx(env, uid=OTHER, product="sorted.standard.monthly", original="orig-B"))
    assert _sub(env, OTHER)["tier"] == "standard"
    a = _sub(env, UID)
    assert a["tier"] == "lite" and "apple_crossgrade" not in a


def test_an_expired_owner_does_not_make_a_new_purchase_a_crossgrade(env):
    _a_holds_lite(env)
    t1 = NOW + timedelta(seconds=10)
    _send(env, "EXPIRED", signed=t1, tx=_tx(env, uid=UID, original="orig-A", signed=t1))
    assert _sub(env, UID)["status"] == "expired"
    t2 = NOW + timedelta(seconds=20)
    _send(env, "SUBSCRIBED", signed=t2, tx=_tx(env, uid=OTHER, product="sorted.lite.monthly", original="orig-A", signed=t2))
    assert _sub(env, OTHER)["status"] == "active"


def test_first_crossgrade_time_is_kept_across_later_events(env):
    _a_holds_lite(env)
    t1 = NOW + timedelta(seconds=10)
    _send(env, "SUBSCRIBED", signed=t1, tx=_tx(env, uid=OTHER, product="sorted.lite.annual", original="orig-A", signed=t1))
    first = _sub(env, UID)["apple_crossgrade"]["at"]
    t2 = NOW + timedelta(seconds=20)
    _send(env, "DID_CHANGE_RENEWAL_STATUS", subtype="AUTO_RENEW_DISABLED", signed=t2, tx=_tx(env, uid=OTHER, original="orig-A", signed=t2))
    a = _sub(env, UID)
    assert a["apple_crossgrade"]["at"] == first and a["apple_crossgrade_last_seen_at"]
