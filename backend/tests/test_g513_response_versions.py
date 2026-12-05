"""G513's response-version boundary is additive and never changes cache data."""
import asyncio

from app.services import response_cache


UID = "g513@example.com"


def test_versioned_cache_hits_copy_only_public_financial_payloads(monkeypatch):
    async def current(_uid, *, fresh=False):
        return 7

    async def strict(_uid):
        return 7

    monkeypatch.setattr(response_cache.data_version, "current", current)
    monkeypatch.setattr(response_cache.data_version, "current_strict", strict)
    monkeypatch.setattr(response_cache, "local_day", lambda: "2026-12-05")
    response_cache._caches.clear()
    public = {"status": "ok", "figure": 12}
    internal = {"series": [{"occurrence_id": "2026-12-15"}]}
    response_cache._caches["today"] = {UID: {"version": 7, "day": "2026-12-05", "shape": response_cache.SHAPE_VERSION, "ts": response_cache.time.monotonic(), "payload": public}}
    response_cache._caches["upcoming_series_rows"] = {UID: {"version": 7, "day": "2026-12-05", "shape": response_cache.SHAPE_VERSION, "ts": response_cache.time.monotonic(), "payload": internal}}

    async def go():
        stamped = await response_cache.aget("today", UID)
        untouched = await response_cache.aget("upcoming_series_rows", UID)
        assert stamped == {"status": "ok", "figure": 12, "data_version": 7}
        assert public == {"status": "ok", "figure": 12}
        assert untouched is internal

    asyncio.run(go())


def test_zero_is_a_valid_build_version_but_unknown_is_omitted():
    payload = {"status": "insufficient_data"}
    assert response_cache.with_data_version(payload, 0) == {**payload, "data_version": 0}
    assert response_cache.with_data_version(payload, None) is payload
    assert response_cache.with_data_version(payload, -1) is payload


def test_stale_put_never_revives_or_relabels_a_raced_build(monkeypatch):
    versions = [3, 4]

    async def current(_uid, *, fresh=False):
        return versions.pop(0) if fresh else 3

    async def strict(_uid):
        return 4

    monkeypatch.setattr(response_cache.data_version, "current", current)
    monkeypatch.setattr(response_cache.data_version, "current_strict", strict)
    response_cache._caches.clear()

    async def go():
        await response_cache.aput("safe_to_spend", UID, {"status": "ok"}, version=3)
        assert response_cache._caches.get("safe_to_spend", {}).get(UID) is None
        assert response_cache.with_data_version({"status": "ok"}, 3)["data_version"] == 3

    asyncio.run(go())


def test_card_terms_receipt_keeps_terms_shape_and_uses_refresh_floor(monkeypatch):
    import app.routers.analytics as analytics
    import app.routers.card_terms as card_terms

    class Terms:
        doc = None

        async def update_one(self, _filter, update, upsert=False):
            self.doc = {**(self.doc or {}), **update["$set"]}

        async def find_one(self, _filter):
            return self.doc

    terms = Terms()

    async def refresh(_uid):
        return 12

    monkeypatch.setattr(card_terms, "card_terms_col", terms)
    monkeypatch.setattr(analytics, "_refresh_after_override", refresh)

    async def go():
        out = await card_terms._update_scoped_terms(UID, "card", {"statement_amount_override": None}, {})
        assert out["status"] == "ok" and "terms" in out
        assert out["data_version"] == 12 and out["refreshing"] is True

    asyncio.run(go())


def test_confirmed_bump_never_turns_an_old_memo_into_a_receipt(monkeypatch):
    from app.services import data_version

    class BrokenVersions:
        async def find_one_and_update(self, *_args, **_kwargs):
            raise RuntimeError("offline")

    monkeypatch.setattr(data_version, "user_data_version_col", BrokenVersions())
    monkeypatch.setitem(data_version._memo, UID, (data_version.time.monotonic(), 41))

    async def go():
        assert await data_version.bump_confirmed(UID) is None
        assert await data_version.bump(UID) == 41  # legacy callers retain fallback behaviour

    asyncio.run(go())


def test_safe_response_keeps_build_pin_when_mutation_lands_during_compute(monkeypatch):
    from app.routers import analytics

    version = 3

    async def strict(_uid):
        return version

    async def miss(*_args, **_kwargs):
        return None

    async def build(_uid, include_series=False):
        nonlocal version
        version = 4  # A newer write completes during the older computation.
        return {"status": "ok", "safe_to_spend": 125}

    monkeypatch.setattr(response_cache.data_version, "current_strict", strict)
    monkeypatch.setattr(response_cache, "aget", miss)
    monkeypatch.setattr(response_cache, "adrop", miss)
    monkeypatch.setattr(analytics, "build_safe_to_spend_response", build)
    response_cache._caches.clear()

    async def go():
        result = await analytics.cached_safe_to_spend_response(UID)
        assert result["data_version"] == 3
        assert response_cache._caches.get("safe_to_spend", {}).get(UID) is None

    asyncio.run(go())
