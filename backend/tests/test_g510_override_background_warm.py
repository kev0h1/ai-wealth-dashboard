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

_REAL_BUILD = analytics._build_cashflow_response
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

    def find(self, q=None):
        docs = list(self.docs)

        class _Cur:
            async def to_list(self, n):
                return docs
        return _Cur()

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
    monkeypatch.setattr(analytics, "upcoming_rules_col", _Col())
    monkeypatch.setattr(analytics, "preferences_col", _Col([{"user_id": UID, "income_streams": []}]))
    monkeypatch.setattr(analytics, "cashflow_cache_col", _Col([{"_id": UID, "recurring_spend": [{"key": KEY, "avg_interval": 7}]}]))
    analytics._override_warm.clear()

    async def ainvalidate(uid):
        s.version += 1
        return s.version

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

    s.stale = {}

    async def astale(name, uid):
        return s.stale.get((name, uid))

    async def snapshot(uid):
        return s.version

    monkeypatch.setattr(analytics.response_cache, "ainvalidate", ainvalidate)
    monkeypatch.setattr(analytics.response_cache, "aget", aget)
    monkeypatch.setattr(analytics.response_cache, "aput", aput)
    monkeypatch.setattr(analytics.response_cache, "astale", astale)
    monkeypatch.setattr(analytics.response_cache, "snapshot", snapshot)
    monkeypatch.setattr(data_version, "current", current)
    monkeypatch.setattr(warmup, "warm_user", warm)
    monkeypatch.setattr(analytics, "_build_cashflow_response", build)
    return s


def _stored(days, sig=None):
    return {"series": [{"key": KEY, "sig": sig, "rows": [{"occurrence_id": d, "date": d, "edited": False} for d in days]}]}


def _rows_of(payload):
    return analytics._stored_series(payload, KEY)["rows"]


def _skip(day):
    return analytics.skip_occurrence({"key": KEY, "date": day}, USER)


def test_reply_does_not_wait_for_the_warm_and_is_never_stale(h):
    async def go():
        out = await _skip("2026-12-11")
        # The warm is parked on the event: the reply came back without it.
        await asyncio.sleep(0)
        assert not h.release.is_set() and h.running == 1
        # The version was bumped before the reply, so every cache is already stale.
        assert out == {"ok": True, "data_version": 2, "refreshing": True, "affected_account_ids": None}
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
    h.store[(analytics._SERIES_ROWS_CACHE, UID)] = _stored(("2026-12-04", "2026-12-11", "2026-12-18"))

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
    assert [r["occurrence_id"] for r in _rows_of(h.store[(analytics._SERIES_ROWS_CACHE, UID)])] == ["2026-12-04", "2026-12-11", "2026-12-18"]


async def _run_skip_and_drain(h):
    await _skip("2026-12-11")
    await analytics._drain_override_warm()


def test_request_path_miss_after_an_edit_uses_stale_raws_and_current_overrides_without_a_build(h):
    """Every override bumps the version, so the stored rows read as a miss right after an edit.
    The check must then re-resolve the stored raw ids against the saved overrides, no build."""
    h.block = False
    h.stale[(analytics._SERIES_ROWS_CACHE, UID)] = _stored(("2026-12-04", "2026-12-11", "2026-12-18"), analytics._pattern_sig({"key": KEY, "avg_interval": 7}, [], []))

    async def go():
        # Edit the 18th to the 12th (one): saved, version bumped, store now a miss.
        h.overrides.docs.append({"uid": UID, "key": KEY, "date": "2026-12-18", "scope": "one", "new_date": "2026-12-12", "new_amount": None})
        # The 11th row is 1 day from the edited 12th row, which is edited so it is exempt;
        # moving the 4th to the 17th (13 days from 11th... gap is 3.5 days) is fine and no build runs.
        assert (await _edit_on("2026-12-04", new_date="2026-12-17"))["ok"] is True
        # The edited row sits at the 12th now: a move of the 4th next to it is not refused for it,
        # but a move next to the unedited 11th is.
        with pytest.raises(analytics.HTTPException):
            await _edit_on("2026-12-04", new_date="2026-12-10")
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert h.rows_builds == 1  # only the background refill, never the request path


def _edit_on(day, **kw):
    return analytics.edit_upcoming({"key": KEY, "date": day, "scope": "one", **kw}, USER)


def test_warm_build_deposits_rows_so_there_is_no_second_build(h, monkeypatch):
    h.block = False
    impl_calls = []

    async def impl(cached, uid=None, prefs=None):
        impl_calls.append(uid)
        return {"upcoming_bills": [
            {"name": KEY, "occurrence_id": d, "expected_date": d, "original_date": None, "edited": False}
            for d in ("2026-12-04", "2026-12-11")], "upcoming_income": []}

    async def warm_with_build(uid, include_cover_plan=True):
        h.warm_started += 1
        await analytics._build_cashflow_response({"_id": uid}, uid=uid)  # what today / safe-to-spend do inside a warm
        return {}

    monkeypatch.setattr(analytics, "_build_cashflow_response", _REAL_BUILD)
    monkeypatch.setattr(analytics, "_build_cashflow_response_impl", impl)
    monkeypatch.setattr(warmup, "warm_user", warm_with_build)

    async def go():
        await _skip("2026-12-11")
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert impl_calls == [UID]  # one build in the whole warm, none extra for the series rows
    assert [r["occurrence_id"] for r in _rows_of(h.store[(analytics._SERIES_ROWS_CACHE, UID)])] == ["2026-12-04", "2026-12-11"]


def test_edit_waits_for_a_pre_edit_inflight_warm_then_runs_its_own(h, monkeypatch):
    """A warm that began before the edit is let finish, then a fresh one runs (it cannot hold post-edit figures)."""
    h.block = False
    order = []
    gate = asyncio.Event()

    async def go():
        async def prior_body():
            order.append("prior-start")
            await gate.wait()
            order.append("prior-end")
        prior = asyncio.ensure_future(prior_body())
        monkeypatch.setattr(warmup, "_inflight", {UID: prior}, raising=False)

        real_warm = warmup.warm_user

        async def tracked(uid, include_cover_plan=True):
            order.append("own-warm")
            return await real_warm(uid, include_cover_plan)
        monkeypatch.setattr(warmup, "warm_user", tracked)
        await asyncio.sleep(0)
        await _skip("2026-12-11")
        await asyncio.sleep(0.01)
        assert order == ["prior-start"]  # our warm is waiting behind the pre-edit one
        gate.set()
        await analytics._drain_override_warm()
        assert order == ["prior-start", "prior-end", "own-warm"]
    asyncio.run(go())


def test_cancelling_the_loop_does_not_cancel_the_shared_inflight_warm(h, monkeypatch):
    async def go():
        gate = asyncio.Event()

        async def prior_body():
            await gate.wait()
        prior = asyncio.ensure_future(prior_body())
        monkeypatch.setattr(warmup, "_inflight", {UID: prior}, raising=False)
        await asyncio.sleep(0)
        await _skip("2026-12-11")
        await asyncio.sleep(0.01)
        task = analytics._override_warm[UID]["task"]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert not prior.cancelled() and not prior.done()
        gate.set()
        await prior
    asyncio.run(go())


def test_real_version_pinned_aput_skips_rows_built_across_a_newer_edit(h, monkeypatch):
    """Uses the real snapshot/aput (only the Mongo collection and the version counter are faked):
    an edit landing while the warm's build runs bumps the version, so the build's rows are stale
    before they are written and must be dropped, never stored as current."""
    import app.services.response_cache as rc
    writes = []

    class _RC:
        async def replace_one(self, filt, doc, upsert=False):
            writes.append(doc)

        async def find_one(self, *a, **k):
            return None

    async def fresh_current(uid, fresh=False):
        return h.version

    async def impl(cached, uid=None, prefs=None):
        h.version += 1  # an edit lands while the build is running
        return {"upcoming_bills": [
            {"name": KEY, "occurrence_id": "2026-12-04", "expected_date": "2026-12-04", "original_date": None, "edited": False}],
            "upcoming_income": []}

    async def warm_with_build(uid, include_cover_plan=True):
        await analytics._build_cashflow_response({"_id": uid}, uid=uid)
        return {}

    monkeypatch.setattr(analytics, "_build_cashflow_response", _REAL_BUILD)
    monkeypatch.setattr(analytics, "_build_cashflow_response_impl", impl)
    monkeypatch.setattr(analytics.response_cache, "snapshot", rc.snapshot)
    monkeypatch.setattr(analytics.response_cache, "aput", rc.aput)
    monkeypatch.setattr(rc, "response_cache_col", _RC())
    monkeypatch.setattr(rc.data_version, "current", fresh_current)
    monkeypatch.setattr(warmup, "warm_user", warm_with_build)
    rc._caches.clear()

    async def go():
        h.block = False
        await _skip("2026-12-11")
        await analytics._drain_override_warm()
    asyncio.run(go())
    assert writes == [] and not rc._caches.get(analytics._SERIES_ROWS_CACHE)


def test_stale_rows_are_ignored_after_the_pattern_or_a_rule_changed(h):
    """A sync or apply-rule/clear-rule moves the raw dates; re-resolving old raws would miss a neighbour."""
    h.block = False
    h.stale[(analytics._SERIES_ROWS_CACHE, UID)] = _stored(("2026-12-04", "2026-12-11", "2026-12-18"), analytics._pattern_sig({"key": KEY, "avg_interval": 14}, [], []))  # built from another pattern

    async def go():
        with pytest.raises(analytics.HTTPException):
            await _edit(new_date="2026-12-07")  # build path: its rows catch the collision
        assert h.rows_builds == 1
    asyncio.run(go())
    assert h.store[(analytics._SERIES_ROWS_CACHE, UID)]['series'][0]['sig']


def test_stale_rows_are_ignored_after_the_income_schedules_changed(h):
    h.block = False
    h.stale[(analytics._SERIES_ROWS_CACHE, UID)] = _stored(("2026-12-04", "2026-12-11", "2026-12-18"), analytics._pattern_sig({"key": KEY, "avg_interval": 7}, [], [{"key": "x", "schedule": {"type": "day_of_month", "day": 1}}]))

    async def go():
        with pytest.raises(analytics.HTTPException):
            await _edit(new_date="2026-12-07")
        assert h.rows_builds == 1
    asyncio.run(go())


def test_stored_payload_is_bson_safe_for_awkward_bill_names(h):
    """The series are a list, not a dict keyed by bill name: dots, dollars and NULs in names must encode."""
    import bson
    resp = {"upcoming_bills": [{"name": "A.B $C\x00D", "occurrence_id": "2026-12-04", "expected_date": "2026-12-04", "edited": False}], "upcoming_income": []}
    cached = {"recurring_spend": [{"key": "A.B $C\x00D", "avg_interval": 7}], "recurring_income": []}
    payload = asyncio.run(analytics._series_payload(resp, cached, UID))
    bson.encode({"payload": payload})
