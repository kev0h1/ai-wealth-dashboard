"""G518: after quick successive edits, affected_account_ids reuses the last stored
cover plan (older version) only when every bump since was a recorded reduce-only
edit; otherwise null. Stored results only, no build on the request path. No database."""
import asyncio

import pytest

import app.routers.analytics as analytics
import app.routers.companion as companion
import app.services.affected_accounts as aa
import app.services.data_version as dv
import app.services.reduce_ledger as rl
import app.services.response_cache as rc
import app.services.warmup as warmup

UID = "fixture-user@example.com"
USER = {"email": UID}
CHECKING, SAVINGS, JOINT, CARD, OTHER = "a1", "a2", "a3", "a4", "a5"
OWNED = [CHECKING, SAVINGS, JOINT, CARD, OTHER]
FOREIGN = "zz9"


class _Cur:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, n):
        return list(self.docs)


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q=None, projection=None):
        return self.docs[0] if self.docs else None

    def find(self, q=None, projection=None):
        return _Cur(self.docs)

    async def update_one(self, *a, **k):
        pass

    async def delete_many(self, q):
        pass


class _VersionCol:
    """In-memory user_data_version: $inc bump, dotted $set/$unset on reduce_log."""

    def __init__(self):
        self.doc = {"_id": UID, "version": 1}

    async def find_one_and_update(self, filt, update, upsert=False, return_document=None):
        self.doc["version"] += update["$inc"]["version"]
        return dict(self.doc)

    async def find_one(self, filt, projection=None, max_time_ms=None):
        return dict(self.doc) if self.doc is not None else None

    async def update_one(self, filt, update, upsert=False):
        log = self.doc.setdefault("reduce_log", {})
        for k, v in (update.get("$set") or {}).items():
            log[k.split(".", 1)[1]] = v
        for k in update.get("$unset") or {}:
            log.pop(k.split(".", 1)[1], None)


@pytest.fixture
def h(monkeypatch):
    s = type("S", (), {})()
    s.col = _VersionCol()
    s.plan = {"items": [], "account_eligibility": {}}
    s.plan_version = 1
    s.plan_day_ok = True
    s.builds = 0
    monkeypatch.setattr(dv, "user_data_version_col", s.col)
    monkeypatch.setattr(rl, "user_data_version_col", s.col)
    monkeypatch.setattr(dv, "_schedule_warm", lambda uid: None)
    rl.disarm()

    async def aget(name, uid, ttl=None):
        return None  # the current-version read always misses: a bump came after the store

    async def astale_versioned(name, uid):
        if not s.plan_day_ok or s.plan is None:
            return None
        return s.plan, s.plan_version

    monkeypatch.setattr(aa.response_cache, "aget", aget)
    monkeypatch.setattr(rc, "astale_versioned", astale_versioned)
    monkeypatch.setattr(rc, "ended_in_scope", lambda: False)

    async def boom(*a, **k):
        s.builds += 1
        raise AssertionError("a full build ran on the request path")

    async def warm(uid, include_cover_plan=True):
        return {}

    monkeypatch.setattr(analytics, "_build_cashflow_response", boom)
    monkeypatch.setattr(companion, "build_cover_plan_payload", boom)
    monkeypatch.setattr(companion, "compute_today_items", boom)
    monkeypatch.setattr(warmup, "warm_user", warm)
    patterns = {"_id": UID, "recurring_spend": [
        {"key": "RENT", "account_id": CHECKING, "avg_amount": 100.0},
        {"key": "SUB", "account_id": OTHER, "avg_amount": 10.0},
        {"key": "CARDPAY", "account_id": CHECKING, "card_dest_account_id": CARD, "avg_amount": 30.0},
    ], "recurring_income": []}
    monkeypatch.setattr(aa, "cashflow_cache_col", _Col([patterns]))
    monkeypatch.setattr(aa, "accounts_col", _Col([{"_id": i} for i in OWNED]))
    monkeypatch.setattr(aa, "yapily_accounts_col", _Col([]))
    s.terms = _Col([])
    monkeypatch.setattr(aa, "card_terms_col", s.terms)
    monkeypatch.setattr(aa, "transactions_col", _Col([]))  # G517 removal reads recent debits
    monkeypatch.setattr(aa, "yapily_transactions_col", _Col([]))
    monkeypatch.setattr(aa, "upcoming_overrides_col", _Col([]))
    monkeypatch.setattr(analytics, "upcoming_overrides_col", _Col())
    monkeypatch.setattr(analytics, "upcoming_rules_col", _Col())
    monkeypatch.setattr(analytics, "preferences_col", _Col([{"user_id": UID}]))
    monkeypatch.setattr(analytics, "cashflow_cache_col", _Col([patterns]))
    analytics._override_warm.clear()

    async def stored_rows(uid, key, cached):
        return []
    monkeypatch.setattr(analytics, "_series_rows", stored_rows)
    return s


def _run(coro):
    async def go():
        out = await coro
        await analytics._drain_override_warm()
        return out
    return asyncio.run(go())


def _skip(key, date="2026-12-11"):
    return analytics.skip_occurrence({"key": key, "date": date}, USER)


def _move(src, dst):
    return {"type": "move", "moves": [{"move_map": {"from": {"account_id": src}, "to": {"account_id": dst}}}]}


def _edits(h, *coros):
    async def go():
        outs = []
        for c in coros:
            outs.append(await c)
        h.request_builds = h.builds  # builds on the request path, before the background warm drains
        await analytics._drain_override_warm()
        return outs
    return asyncio.run(go())


def test_two_quick_reduce_edits_give_a_narrowed_union(h):
    h.plan = {"items": [_move(SAVINGS, JOINT)], "account_eligibility": {}}
    first, second = _edits(h, _skip("SUB"), _skip("RENT", "2026-12-12"))
    # first edit: the plan's version (1) is behind live (1)? equal, so no extra seeds
    assert first["affected_account_ids"] == [OTHER]
    # second edit: version 2 was a recorded reduce of SUB, so its seeds are in the union
    assert second["affected_account_ids"] == sorted([CHECKING, OTHER])
    assert h.request_builds == 0


def test_reduce_after_a_sync_bump_gives_null(h):
    async def go():
        await _skip("SUB")
        await dv.bump_confirmed(UID)  # a sync/webhook/any other bump: unarmed, unrecorded
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None


def test_reduce_after_a_raise_gives_null(h):
    async def go():
        await analytics.edit_upcoming({"key": "SUB", "date": "2026-12-11", "new_amount": 50}, USER)  # raises need
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None


def test_missing_marker_gives_null(h):
    async def go():
        await _skip("SUB")
        h.col.doc["reduce_log"] = {}
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None


def test_different_day_plan_gives_null(h):
    async def go():
        await _skip("SUB")
        h.plan_day_ok = False
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None


def test_arming_is_not_inherited_by_another_task(h):
    async def go():
        await _skip("SUB")  # arms nothing after the refresh disarms it
        rl.arm({CHECKING})
        await asyncio.ensure_future(dv.bump_confirmed(UID))  # child task: not the arming task
        rl.disarm()
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None


def test_ids_are_caller_owned_only(h):
    h.plan = {"items": [_move(SAVINGS, FOREIGN)], "account_eligibility": {FOREIGN: {"short_after_cover": 5}}}
    async def go():
        await _skip("SUB")
        return await _skip("RENT", "2026-12-12")
    out = _run(go())["affected_account_ids"]
    assert out is not None and FOREIGN not in out


def test_ledger_reads_are_all_or_nothing(h):
    h.col.doc["reduce_log"] = {"2": [CHECKING], "4": [SAVINGS]}
    assert asyncio.run(rl.seeds_between(UID, 1, 2)) == {CHECKING}
    assert asyncio.run(rl.seeds_between(UID, 1, 4)) is None
    assert asyncio.run(rl.seeds_between(UID, 4, 4)) == set()
    assert asyncio.run(rl.seeds_between(UID, 5, 4)) is None


def test_dismiss_double_bump_is_fully_recorded(h, monkeypatch):
    async def compute(uid, clear_ai_cache=True):
        await analytics.response_cache.ainvalidate(uid)  # the dismiss rebuild bumps in-task
        return True
    monkeypatch.setattr(analytics, "compute_and_cache_cashflow", compute)

    async def go():
        await analytics.dismiss_recurring({"key": "SUB"}, USER)
        return await _skip("RENT", "2026-12-12")
    out = _run(go())
    assert out["affected_account_ids"] == sorted([CHECKING, OTHER])


def _dismiss_with_rebuild_bump(monkeypatch):
    async def compute(uid, clear_ai_cache=True):
        await analytics.response_cache.ainvalidate(uid)
        return True
    monkeypatch.setattr(analytics, "compute_and_cache_cashflow", compute)


def test_removal_that_narrows_arms_and_records_every_bump(h, monkeypatch):
    _dismiss_with_rebuild_bump(monkeypatch)
    out = _run(analytics.dismiss_recurring({"key": "SUB"}, USER))
    assert out["affected_account_ids"] == [OTHER]
    assert set(h.col.doc["reduce_log"]) == {"2", "3"}  # the rebuild bump and the refresh bump


def test_removal_that_returns_null_never_arms_and_leaves_a_gap(h, monkeypatch):
    _dismiss_with_rebuild_bump(monkeypatch)
    h.terms.docs = [{"payment_match": {"x": 1}}]  # G413 defined bill leans on the learned series

    async def go():
        out = await analytics.dismiss_recurring({"key": "CARDPAY"}, USER)
        assert out["affected_account_ids"] is None
        assert "reduce_log" not in h.col.doc or not h.col.doc["reduce_log"]
        return await _skip("RENT", "2026-12-12")
    assert _run(go())["affected_account_ids"] is None
