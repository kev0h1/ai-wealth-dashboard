"""G506 (Kevin 2026-12-01): an account is flagged only when its connection's scheduled
sync is overdue by a margin, its last sync failed, or its consent has expired."""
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
           "currency": "GBP", "status": "connected", "balance": 100.0, "connection_id": "c"}
    doc.update(kw)
    return doc


def _ago(hours):
    return (NOW - timedelta(hours=hours)).astimezone(timezone.utc).replace(tzinfo=None)


def _r(acc, conn, **kw):
    return {s["id"]: s["reason"] for s in sb.stale_accounts(acc, {"c": conn} if conn is not None else {}, **kw)}


def test_quiet_day_with_healthy_webhooks_is_never_flagged():
    # Re-synced about every 23.5h, so any age up to that plus a margin is normal.
    for h in (1, 12, 20, 23.5, 29):
        assert _r([_acc()], {"last_synced": _ago(h), "last_webhook_at": _ago(h)}) == {}, h


def test_overdue_past_the_real_cadence_plus_margin():
    assert _r([_acc()], {"last_synced": _ago(31), "last_webhook_at": _ago(2)}) == {"a": "sync_overdue"}


def test_no_webhooks_falls_back_to_the_tier_window():
    assert _r([_acc()], {"last_synced": _ago(8)}) == {}
    assert _r([_acc()], {"last_synced": _ago(11)}) == {"a": "sync_overdue"}


def test_margin_is_configurable():
    assert _r([_acc()], {"last_synced": _ago(8)}, margin_hours=2) == {"a": "sync_overdue"}
    assert _r([_acc()], {"last_synced": _ago(40)}, margin_hours=48) == {}


def test_failure_must_persist_to_flag():
    # a failure 1h ago after a good sync: not flagged
    assert _r([_acc()], {"last_synced": _ago(3), "last_sync_error_at": _ago(1)}) == {}
    # older than the margin with no success since: flagged
    assert _r([_acc()], {"last_synced": _ago(10), "last_sync_error_at": _ago(7)}) == {"a": "sync_failed"}
    # a failure followed by a success: not flagged
    assert _r([_acc()], {"last_synced": _ago(1), "last_sync_error_at": _ago(7)}) == {}


def test_expired_consent_flags_whatever_the_sync_says():
    assert _r([_acc(status="expired")], {"last_synced": _ago(1)}) == {"a": "consent_expired"}
    assert _r([_acc(status="expired")], None) == {"a": "consent_expired"}


def test_never_synced_or_missing_connection_is_not_judged():
    assert _r([_acc()], {}) == {}
    assert _r([_acc()], None) == {}
    assert _r([_acc(connection_id=None)], {"last_synced": _ago(500)}) == {}


def test_offline_manual_excluded_cards_savings_never_flagged():
    bad = {"last_synced": _ago(500), "last_sync_error_at": _ago(1)}
    assert _r([
        _acc("off", provider="Offline"),
        _acc("man", manual=True),
        _acc("off2", provider="Offline", status="expired"),
        _acc("ex", include_in_safe_to_spend=False),
        _acc("ex2", include_in_safe_to_spend=False, status="expired"),
        _acc("card", type="credit", subtype="CREDIT_CARD"),
        _acc("sav", subtype="SAVINGS"),
        _acc("usd", currency="USD"),
    ], bad) == {}


def test_config_default_margin_is_six_hours():
    from app.core.config import STALE_SYNC_MARGIN_HOURS
    assert STALE_SYNC_MARGIN_HOURS == 6.0


def test_projection_carries_the_connection():
    import inspect
    from app.routers import analytics
    src = inspect.getsource(analytics._safe_to_spend_accounts)
    for key in ("connection_id", "provider", "manual"):
        assert f'"{key}"' in src


def test_plan_without_open_banking_is_not_flagged_for_good():
    import inspect
    from app.routers import analytics
    src = inspect.getsource(analytics.compute_safe_to_spend)
    assert "open_banking_paused(uid)" in src and src.index("open_banking_paused(uid)") < src.index("stale_accounts_for(uid")


def test_daily_tier_and_raised_poll_hours_follow_the_real_cadence():
    daily = timedelta(hours=23, minutes=30)
    c = {"last_synced": _ago(20)}
    assert {s["id"] for s in sb.stale_accounts([_acc()], {"c": c})} == {"a"}  # 3h30 tier: overdue
    assert sb.stale_accounts([_acc()], {"c": c}, tier_window=daily) == []  # daily tier: a normal day
    assert sb.stale_accounts([_acc()], {"c": {"last_synced": _ago(20)}}, tier_window=None) == []  # on-upload: never polled
    # SYNC_POLL_HOURS raised to 24 stretches the Finexer window to 23.5h
    assert sb.stale_accounts([_acc()], {"c": c}, sync_poll_hours=24) == []
    # TrueLayer takes the tier window as is
    assert sb.stale_accounts([_acc()], {"c": {**c, "_kind": "truelayer"}}, tier_window=daily) == []
    assert {s["id"] for s in sb.stale_accounts([_acc()], {"c": {"last_synced": _ago(11), "_kind": "truelayer"}})} == {"a"}
