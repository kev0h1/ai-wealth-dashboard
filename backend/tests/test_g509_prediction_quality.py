"""G509: prediction quality. Synthetic shapes mirroring Kevin's prod data
(PLAYSTATION, SQUARESPACE, VERCEL, GOOGLE SERVICES) and the carried-forward row."""
import asyncio
from datetime import date, datetime, timedelta

import app.core.timeutil as timeutil
import app.routers.analytics as analytics
from app.routers.analytics import DEFAULT_RECURRING_CATEGORIES, _detect_recurring, _series_is_stale
from app.services.recurring_judge import anomalous_amounts_by_key
from tests.test_pending_observed import FakeCol, UID, _cached, _fake_get_category_kinds, _freeze, _pattern

TRUSTED = set(DEFAULT_RECURRING_CATEGORIES)
TODAY = date(2026, 12, 5)


def tx(merchant, d, amount, category="Subscriptions", desc=None):
    return {"merchant_name": merchant, "description": desc or merchant, "amount": amount,
            "date": datetime(d.year, d.month, d.day), "category": category, "custom_category": None,
            "account_id": "acc1"}


def detect(txns, today=TODAY):
    return _detect_recurring(txns, trusted_categories=TRUSTED, today=today)


def test_playstation_amount_and_cadence_come_from_the_dominant_cluster():
    rows = [tx("PLAYSTATION", date(2026, m, 8), 13.49) for m in (7, 8, 9, 10, 11)]
    rows += [tx("PLAYSTATION", date(2026, 10, 24), 89.99), tx("PLAYSTATION", date(2026, 10, 24), 14.99)]
    (r,) = detect(rows)
    assert r["avg_amount"] == 13.49
    assert r["amounts_recent"] == [13.49, 13.49, 13.49]
    assert 29 <= r["avg_interval"] <= 31
    assert r["next_date"] == date(2026, 12, 8)
    assert r["occurrences"] == 5


def test_playstation_is_clean_even_in_a_non_trusted_category():
    rows = [tx("PLAYSTATION", date(2026, m, 8), 13.49, "Shopping") for m in (8, 9, 10, 11)]
    rows += [tx("PLAYSTATION", date(2026, 10, 24), 89.99, "Shopping")]
    (r,) = detect(rows)
    assert r["avg_amount"] == 13.49


def test_a_genuine_two_charge_cluster_still_predicts():
    rows = [tx("GYM", date(2026, 10, 3), 25.0), tx("GYM", date(2026, 11, 3), 25.0), tx("GYM", date(2026, 10, 19), 80.0)]
    (r,) = detect(rows)
    assert r["avg_amount"] == 25.0 and r["occurrences"] == 2


def test_price_change_in_sequence_stays_one_series():
    rows = [tx("STREAM", date(2026, m, 5), 9.99) for m in (6, 7, 8)] + [tx("STREAM", date(2026, m, 5), 11.99) for m in (9, 10, 11)]
    res = detect(rows)
    assert len(res) == 1 and res[0]["amounts_recent"] == [11.99, 11.99, 11.99]


def test_variable_bill_with_no_clusters_is_unchanged():
    rows = [tx("ENERGY", date(2026, m, 12), a, "Bills") for m, a in ((8, 80.0), (9, 120.0), (10, 95.0), (11, 150.0))]
    (r,) = detect(rows)
    assert r["occurrences"] == 4


def test_blended_key_splits_into_its_concurrent_subscriptions():
    rows = []
    for m in (8, 9, 10, 11):
        rows += [tx("GOOGLE SERVICES", date(2026, m, 3), 1.99), tx("GOOGLE SERVICES", date(2026, m, 11), 9.99),
                 tx("GOOGLE SERVICES", date(2026, m, 20), 18.99)]
    res = detect(rows)
    assert sorted(r["avg_amount"] for r in res) == [1.99, 9.99, 18.99]
    assert all(28 <= r["avg_interval"] <= 32 for r in res)


def test_stale_series_stop_projecting():
    vercel = [tx("VERCEL", date(2026, m, 23), 20.0, "Software") for m in (6, 7, 8, 9)]
    assert detect(vercel) == []
    assert detect(vercel, today=date(2026, 10, 10))  # one missed cycle is still live
    assert _series_is_stale(date(2026, 9, 7), 30, TODAY)
    assert not _series_is_stale(date(2026, 11, 20), 30, TODAY)


def test_ai_single_charge_prediction_older_than_two_cycles_is_dropped():
    squarespace = {"key": "SQUARESPACE", "avg_interval": 30.0, "last_date": datetime(2026, 9, 7)}
    fresh = {"key": "NEW", "avg_interval": 30.0, "last_date": datetime(2026, 11, 20)}
    assert analytics._ai_prediction_is_stale(squarespace, TODAY)
    assert not analytics._ai_prediction_is_stale(fresh, TODAY)


def test_split_key_keeps_every_series_when_detected_again_without_an_anomaly():
    rows = []
    for m in (8, 9, 10, 11):
        rows += [tx("GOOGLE SERVICES", date(2026, m, 3), 1.99), tx("GOOGLE SERVICES", date(2026, m, 11), 9.99),
                 tx("GOOGLE SERVICES", date(2026, m, 20), 18.99), tx("GOOGLE SERVICES", date(2026, 10, 15), 55.0)]
    again = detect([r for r in rows if r["amount"] != 55.0])
    assert sorted(r["avg_amount"] for r in again) == [1.99, 9.99, 18.99]


def test_judge_anomalies_name_only_present_amounts_and_keep_two():
    series = [{"key": "PS", "occurrences_detail": [{"amount": 13.49}, {"amount": 13.49}, {"amount": 89.99}]},
              {"key": "TWO", "occurrences_detail": [{"amount": 5.0}, {"amount": 99.0}]},
              {"key": "VETO", "occurrences_detail": [{"amount": 1.0}, {"amount": 1.0}, {"amount": 7.0}]}]
    verdicts = {"PS": {"recurring": True, "anomalous_amounts": [89.99, 55.0]},
                "TWO": {"recurring": True, "anomalous_amounts": [99.0]},
                "VETO": {"recurring": False, "anomalous_amounts": [7.0]}}
    assert anomalous_amounts_by_key(series, verdicts) == {"PS": [89.99]}


def _bills(monkeypatch, pattern):
    monkeypatch.setattr(analytics, "transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "pending_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_overrides_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_rules_col", FakeCol([]))
    monkeypatch.setattr(analytics, "planned_expenses_col", FakeCol([]))
    monkeypatch.setattr(analytics, "get_category_kinds", _fake_get_category_kinds)
    return asyncio.run(analytics._build_cashflow_response(_cached([pattern]), uid=UID, prefs={}))["upcoming_bills"]


def test_missed_occurrence_is_retired_once_the_next_is_due(monkeypatch):
    _freeze(monkeypatch)
    today = timeutil.user_today()
    pat = _pattern(key="WEEKLY THING", avg_interval=7, next_date=(today - timedelta(days=8)).isoformat(), monthly_anchor=None)
    dates = sorted(b["occurrence_id"] for b in _bills(monkeypatch, pat))
    assert (today - timedelta(days=8)).isoformat() not in dates
    assert (today - timedelta(days=1)).isoformat() in dates


def test_only_one_missed_occurrence_is_kept_when_the_next_is_still_ahead(monkeypatch):
    _freeze(monkeypatch)
    today = timeutil.user_today()
    pat = _pattern(key="MONTHLY THING", avg_interval=30, next_date=(today - timedelta(days=3)).isoformat(), monthly_anchor=None)
    assert [b["occurrence_id"] for b in _bills(monkeypatch, pat)][0] == (today - timedelta(days=3)).isoformat()
