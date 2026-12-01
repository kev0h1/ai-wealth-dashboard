"""G506: stale balances and expired consents make Left to spend degraded."""
from datetime import datetime, timedelta, timezone

import pytest

from app.core import timeutil
from app.services import stale_balances as sb

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timeutil.LONDON)


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(timeutil, "user_now", lambda: NOW)


def _acc(aid="a", **kw):
    doc = {"_id": aid, "name": f"Acc {aid}", "type": "BANK", "subtype": "TRANSACTION", "provider": "x",
           "currency": "GBP", "status": "connected", "balance": 100.0}
    doc.update(kw)
    return doc


def _ago(hours):
    return (NOW - timedelta(hours=hours)).astimezone(timezone.utc).replace(tzinfo=None)


def _reasons(accs, **kw):
    return {s["id"]: s["reason"] for s in sb.stale_accounts(accs, **kw)}


def test_fresh_is_not_stale():
    assert _reasons([_acc(balance_as_of=_ago(2), bank_synced_to=_ago(3))]) == {}


def test_twelve_hour_boundary():
    assert _reasons([_acc(balance_as_of=_ago(11.9))]) == {}
    assert _reasons([_acc(balance_as_of=_ago(12.1))]) == {"a": "balance_old"}


def test_older_timestamp_wins():
    assert _reasons([_acc(balance_as_of=_ago(1), bank_synced_to=_ago(14))]) == {"a": "bank_sync_old"}
    assert _reasons([_acc(balance_as_of=_ago(13), bank_synced_to=_ago(1))]) == {"a": "balance_old"}


def test_expired_consent_flagged_even_with_fresh_timestamps():
    assert _reasons([_acc(status="expired", balance_as_of=_ago(1))]) == {"a": "consent_expired"}


def test_missing_timestamps_never_flagged():
    assert _reasons([_acc()]) == {}


def test_offline_manual_excluded_cards_savings_never_flagged():
    old = _ago(500)
    assert _reasons([
        _acc("off", provider="Offline", balance_as_of=old),
        _acc("man", manual=True, balance_as_of=old),
        _acc("off2", provider="Offline", status="expired"),
        _acc("ex", include_in_safe_to_spend=False, balance_as_of=old),
        _acc("ex2", include_in_safe_to_spend=False, status="expired"),
        _acc("card", type="credit", subtype="CREDIT_CARD", balance_as_of=old),
        _acc("sav", subtype="SAVINGS", balance_as_of=old),
        _acc("usd", currency="USD", balance_as_of=old),
    ]) == {}


def test_limit_is_configurable():
    assert _reasons([_acc(balance_as_of=_ago(5))], limit_hours=4) == {"a": "balance_old"}
    assert _reasons([_acc(balance_as_of=_ago(30))], limit_hours=48) == {}


def test_config_default_is_twelve_hours():
    from app.core.config import STALE_BALANCE_HOURS
    assert STALE_BALANCE_HOURS == 12.0


def test_safe_to_spend_projection_carries_the_timestamps():
    import inspect
    from app.routers import analytics
    src = inspect.getsource(analytics._safe_to_spend_accounts)
    for key in ("balance_as_of", "bank_synced_to", "provider", "manual"):
        assert f'"{key}"' in src


def test_plan_without_open_banking_is_not_flagged_for_good():
    """A paused plan skips every sync, so its retained accounts must not read as stale forever."""
    import inspect
    from app.routers import analytics
    src = inspect.getsource(analytics.compute_safe_to_spend)
    assert "open_banking_paused(uid)" in src and src.index("open_banking_paused(uid)") < src.index("stale_accounts(all_accs_raw)")
