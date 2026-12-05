"""G503: the edit route refuses a date edit that would land next to another occurrence of the series.

Synthetic data, no database: tiny in-memory fakes and a stubbed cashflow builder."""
import asyncio

import pytest

import app.routers.analytics as analytics

UID = "fixture-user@example.com"
USER = {"email": UID}
KEY = "EXAMPLE WEEKLY SAVER"


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q=None, projection=None):
        return self.docs[0] if self.docs else None

    async def update_one(self, filt, update, upsert=False):
        self.docs.append({**filt, **(update.get("$set") or {})})

    def find(self, q=None):
        docs = list(self.docs)

        class _Cur:
            async def to_list(self, n):
                return docs
        return _Cur()


@pytest.fixture
def harness(monkeypatch):
    overrides = _Col()
    monkeypatch.setattr(analytics, "upcoming_overrides_col", overrides)
    monkeypatch.setattr(analytics, "cashflow_cache_col", _Col([{"_id": UID, "recurring_spend": [{"key": KEY, "avg_interval": 7}]}]))

    async def build(cached, uid=None, prefs=None):
        return {"upcoming_bills": [
            {"name": KEY, "occurrence_id": d, "expected_date": d, "original_date": None, "edited": False}
            for d in ("2026-12-04", "2026-12-11", "2026-12-18")
        ], "upcoming_income": []}

    async def refresh(uid):
        return None

    store = {}

    async def aget(name, uid, ttl=None):
        return store.get((name, uid))

    async def aput(name, uid, payload, *, version):
        store[(name, uid)] = payload

    async def snapshot(uid):
        return 1

    async def astale(name, uid):
        return None

    monkeypatch.setattr(analytics, "upcoming_rules_col", _Col())
    monkeypatch.setattr(analytics, "preferences_col", _Col([{"user_id": UID}]))
    monkeypatch.setattr(analytics.response_cache, "astale", astale)
    monkeypatch.setattr(analytics.response_cache, "aget", aget)
    monkeypatch.setattr(analytics.response_cache, "aput", aput)
    monkeypatch.setattr(analytics.response_cache, "snapshot", snapshot)

    monkeypatch.setattr(analytics, "_build_cashflow_response", build)
    monkeypatch.setattr(analytics, "_refresh_after_override", refresh)
    return overrides


def _edit(**kw):
    return asyncio.run(analytics.edit_upcoming({"key": KEY, "date": "2026-12-11", "scope": "one", **kw}, USER))


def test_close_edit_is_refused_with_a_reason_and_nothing_is_saved(harness):
    with pytest.raises(analytics.HTTPException) as e:
        _edit(new_date="2026-12-07")
    assert e.value.status_code == 400 and "this and future" in e.value.detail and "different day" in e.value.detail
    assert "—" not in e.value.detail
    assert harness.docs == []


def test_edit_far_enough_from_neighbours_is_saved(harness):
    assert _edit(new_date="2026-12-08") == {"ok": True}
    assert len(harness.docs) == 1


def test_amount_only_edit_is_not_checked(harness):
    assert _edit(new_amount=12.0) == {"ok": True}
