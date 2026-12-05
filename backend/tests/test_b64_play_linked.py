"""B64: a Play purchase whose linkedPurchaseToken names another Sorted
account's purchase never supersedes it. Fake Play API only."""
from tests.test_play_billing import (  # noqa: F401  (fixtures are used by name)
    OTHER, T1, T2, UID, _run, account_id, env, play_billing, sub_payload,
)


def _purchase(env_, token):
    return next(d for d in env_.cols["play_purchases_col"].docs if d["purchase_token"] == token)


def test_linked_token_owned_by_another_user_is_not_superseded(env):
    env.api.subs[T1] = sub_payload("sorted.lite.monthly", acct=account_id(UID))
    _run(play_billing.process_subscription(T1))
    env.api.subs[T2] = sub_payload("sorted.standard.monthly", acct=account_id(OTHER), linked=T1)
    result = _run(play_billing.process_subscription(T2))
    assert result["handled"] is True
    assert _purchase(env, T1).get("superseded_at") is None
    assert "linked_purchase_token" not in _purchase(env, T2)
    docs = {d["user_id"]: d for d in env.cols["subscriptions_col"].docs if d["provider"] == "google"}
    assert docs[UID]["tier"] == "lite" and docs[UID]["status"] == "active"
    assert docs[OTHER]["tier"] == "standard"


def test_linked_token_owned_by_the_same_user_is_still_superseded(env):
    env.api.subs[T1] = sub_payload("sorted.lite.monthly")
    _run(play_billing.process_subscription(T1))
    env.api.subs[T2] = sub_payload("sorted.standard.monthly", linked=T1)
    _run(play_billing.process_subscription(T2))
    assert _purchase(env, T1).get("superseded_at") is not None
