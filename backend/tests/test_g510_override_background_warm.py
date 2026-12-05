"""G510 (H145): editing or dismissing an upcoming payment replies as soon as the
override is saved and the data version is bumped; the rebuild runs in a
single-flight background loop.

No database and no wall-clock timing: the warm is a stub that blocks on an
asyncio.Event, so "the reply does not wait for the warm" is proved by the
event still being unset when the route has returned."""
import asyncio
import logging

import pytest

import app.routers.analytics as analytics
import app.services.warmup as warmup
from app.services import data_version

UID = "fixture-user@example.com"
USER = {"email": UID}
KEY = "EXAMPLE RENT"


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q=None, projection=None):
        return self.docs[0] if self.docs else None

    async def update_one(self, filt, update, upsert=False):
        self.docs = [d for d in self.docs if not all(d.get(k) == v for k, v in filt.items())]
        self.docs.append({**filt, **(update.get("$set") or {})})

    async def delete_many(self, q):
        self.docs = []


@pytest.fixture
def h(monkeypatch):
    s = type("S", (), {})()
    s.overrides = _Col()
    s.version = 1
    s.release = asyncio.Event()
    s.block = True
    s.warm_started = 0
    s.running = 0
    s.max_running = 0
    s.seen = []  # override count visible to each warm
    s.fail = False
    s.rows_builds = 0
    s.store = {}

    monkeypatch.setattr(analytics, "upcoming_overrides_col", s.overrides)
    monkeypatch.setattr(analytics, "cashflow_cache_col", _Col([{"_id": UID, "recurring_spend": [{"key": KEY, "avg_interval": 7}]}]))
    analytics._override_warm.clear()

    async def ainvalidate(uid):
        s.version += 1

    async def current(uid, fresh=False):
        return s.version

    async def warm(uid, include_cover_plan=True):
        s.warm_started += 1
        s.running += 1
        s.max_running = max(s.max_running, s.running)
        try:
            if s.block:
                await s.release.wait()
            s.seen.append(len(s.overrides.docs))
            if s.fail:
                raise RuntimeError("warm blew up")
            return {"warmed": [], "failed": []}
        finally:
            s.running -= 1

    async def build(cached, uid=None, prefs=None):
        s.rows_builds += 1
        return {"upcoming_bills": [
            {"name": KEY, "occurrence_id": d, "expected_date": d, "original_date": None, "edited": False}
            for d in ("2026-12-04", "2026-12-11", "2026-12-18")
        ], "upcoming_income": []}

    async def aget(name, uid, ttl=None):
        return s.store.get((name, uid))

    async def aput(name, uid, payload, *, version):
        s.store[(name, uid)] = payload

    async def snapshot(uid):
        return s.version

    monkeypatch.setattr(analytics.response_cache, "ainvalidate", ainvalidate)
    monkeypatch.setattr(analytics.response_cache, "aget", aget)
    monkeypatch.setattr(analytics.response_cache, "aput", aput)
    monkeypatch.setattr(analytics.response_cache, "snapshot", snapshot)
    monkeypatch.setattr(data_version, "current", current)
    monkeypatch.setattr(warmup, "warm_user", warm)
    monkeypatch.setattr(analytics, "_build_cashflow_response", build)
    return s


def _skip(day):
    return analytics.skip_occurrence({"key": KEY, "date": day}, USER)


def test_reply_does_not_wait_for_the_warm_and_is_never_stale(h):
    async def go():
        out = await _skip("2026-12-11")
        # The warm is parked on the event: the reply came back without it.
        await asyncio.sleep(0)
        assert not h.release.is_set() and h.running == 1
        # The version was bumped before the reply, so every cache is already stale.
        assert out == {"ok": True, "data_version": 2, "refreshing": True}
        assert h.version == 2 and h.seen == []
        h.release.set()
        await analytics._drain_override_warm()
        return out
    asyncio.run(go())
    # Figures after the warm: it saw the saved override.
    assert h.seen == [1]
    assert analytics._override_warm == {}


def test_every_edit_route_replies_before_the_warm(h):
    async def go():
        for coro in (
            analytics.edit_upcoming({"key": KEY, "date": "2026-12-11", "new_amount": 5}, USER),
            analytics.clear_override({"key": KEY, "date": "2026-12-11"}, USER),
            _skip("2026-12-11"),
        ):
            out = await coro
            assert out["refreshing"] is True and out["data_version"] == h.version
        assert not h.release.is_set()
        h.release.set()
        await analytics._drain_override_warm()
    asyncio.run(go())


def test_rapid_edits_converge_with_one_warm_at_a_time(h):
    async def go():
        await _skip("2026-12-01")
        await asyncio.sleep(0)  # let the first warm start and park
        assert h.warm_started == 1
        for d in ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"):
            await _skip(d)
        assert h.warm_started == 1  # one loop, the other four only marked it dirty
        h.release.set()
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert h.max_running == 1
    assert h.warm_started == 2  # the in-flight pass plus one catch-up pass
    assert h.seen[-1] == 5  # the last warm saw every edit
    assert analytics._override_warm == {}


def test_edit_after_the_loop_finished_starts_a_new_one(h):
    h.block = False

    async def go():
        await _skip("2026-12-01")
        await analytics._drain_override_warm()
        await _skip("2026-12-02")
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert h.warm_started == 2 and h.seen == [1, 2]


def test_background_warm_failure_is_logged_and_the_loop_recovers(h, caplog):
    h.block = False
    h.fail = True

    async def go():
        out = await _skip("2026-12-01")
        assert out["ok"] is True
        await analytics._drain_override_warm()
        h.fail = False
        await _skip("2026-12-02")
        await analytics._drain_override_warm()
    with caplog.at_level(logging.ERROR, logger=analytics.logger.name):
        asyncio.run(go())
    assert any("background warm failed" in r.getMessage() and r.exc_info for r in caplog.records)
    assert h.warm_started == 2 and analytics._override_warm == {}


def _edit(**kw):
    return analytics.edit_upcoming({"key": KEY, "date": "2026-12-11", "scope": "one", **kw}, USER)


def test_collision_is_still_reported_from_stored_rows_without_a_build(h):
    h.block = False
    h.store[(analytics._SERIES_ROWS_CACHE, UID)] = {KEY: [
        {"occurrence_id": d, "date": d, "edited": False} for d in ("2026-12-04", "2026-12-11", "2026-12-18")]}

    async def go():
        with pytest.raises(analytics.HTTPException) as e:
            await _edit(new_date="2026-12-07")
        assert e.value.status_code == 400 and "too close" in e.value.detail
        assert h.overrides.docs == []
        assert (await _edit(new_date="2026-12-08"))["ok"] is True
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert h.rows_builds == 1  # the background refill only: the request path read the stored rows


def test_collision_check_builds_once_on_a_miss_and_fills_the_store(h):
    h.block = False

    async def go():
        with pytest.raises(analytics.HTTPException):
            await _edit(new_date="2026-12-07")
        assert h.rows_builds == 1
        with pytest.raises(analytics.HTTPException):
            await _edit(new_date="2026-12-15")
        assert h.rows_builds == 1  # second check read the stored rows
    asyncio.run(go())
    assert (analytics._SERIES_ROWS_CACHE, UID) in h.store


def test_background_warm_refills_the_series_rows(h):
    h.block = False
    asyncio.run(_run_skip_and_drain(h))
    assert h.rows_builds == 1
    assert [r["occurrence_id"] for r in h.store[(analytics._SERIES_ROWS_CACHE, UID)][KEY]] == ["2026-12-04", "2026-12-11", "2026-12-18"]


async def _run_skip_and_drain(h):
    await _skip("2026-12-11")
    await analytics._drain_override_warm()
