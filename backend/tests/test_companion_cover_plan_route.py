"""The Settings cover-plan route must be an exact, read-only engine view.

Also covers G110 (2026-09-16): plain `GET /today` (the one Home already
fetches every load) now returns the SAME `account_eligibility` snapshot
`/today/cover-plan` exposes to Settings, so Home's "spend from" line
(lib/spendFromAccount.ts) needs no second request and no new backend
computation — just one more key on a response already being built.
"""

import asyncio
import inspect

import pytest

import app.routers.companion as companion_router
import app.services.response_cache as response_cache
from app.core.auth import current_user


def test_cover_plan_route_requires_authentication():
    """`GET /today/cover-plan` must stay behind the same session dependency
    as every other companion route -- this pins the FastAPI wiring itself
    (not just that the handler happens to take a `user` dict), following
    the convention `test_money_shape.py` established for asserting router
    signatures without spinning up TestClient/a real DB."""
    sig = inspect.signature(companion_router.get_cover_plan)
    user_param = sig.parameters["user"]
    assert user_param.default.dependency is current_user


def test_cover_plan_route_uses_read_only_engine_mode_and_filters_items(monkeypatch):
    calls = []

    async def compute(uid, payday_preview=False, persist=True, account_eligibility_out=None):
        calls.append({
            "uid": uid,
            "payday_preview": payday_preview,
            "persist": persist,
        })
        if account_eligibility_out is not None:
            account_eligibility_out["acc-1"] = {"short": True, "headroom": -2.5}
            account_eligibility_out["acc-2"] = {"short": False, "headroom": 40.0}
        return [
            {"id": "move-1", "type": "move", "headline": "Move £20"},
            {"id": "ask-1", "type": "ask", "headline": "Confirm payday"},
        ]

    monkeypatch.setattr(companion_router, "compute_today_items", compute)
    monkeypatch.setattr(companion_router, "response_cache", _CacheSpy())

    result = asyncio.run(companion_router.get_cover_plan({"email": "kevin"}))

    assert calls == [{
        "uid": "kevin",
        "payday_preview": False,
        "persist": False,
    }]
    assert result == {
        "status": "ok",
        "items": [{"id": "move-1", "type": "move", "headline": "Move £20"}],
        "account_eligibility": {
            "acc-1": {"short": True, "headroom": -2.5},
            "acc-2": {"short": False, "headroom": 40.0},
        },
    }


def test_cover_plan_route_never_persists_even_when_engine_would(monkeypatch):
    """Read-only guarantee audited at G46 merge: this route must ALWAYS call
    the engine with persist=False, no matter what the caller passes (there
    is no way to pass anything else — `get_cover_plan` takes no body — but
    this pins the contract so a future edit can't accidentally thread a
    persist=True path through)."""
    calls = []

    async def compute(uid, payday_preview=False, persist=True, account_eligibility_out=None):
        calls.append(persist)
        assert persist is False, "cover-plan route must never persist"
        if account_eligibility_out is not None:
            pass  # engine fills this in memory only; nothing written here
        return []

    monkeypatch.setattr(companion_router, "compute_today_items", compute)
    monkeypatch.setattr(companion_router, "response_cache", _CacheSpy())

    asyncio.run(companion_router.get_cover_plan({"email": "kevin"}))

    assert calls == [False]


# ── GET /today: same account_eligibility snapshot, no extra computation ────

class _CacheSpy:
    """No-op stand-in for app.services.response_cache — GET /today's own
    caching behaviour is not what these tests are about, so this just
    records calls and always reports a cold cache (aget -> None), matching
    _CacheSpy's role in test_cover_plan_exclusions_persist.py et al."""

    def __init__(self):
        self.aget_calls = []
        self.aput_calls = []

    async def aget(self, name, uid):
        self.aget_calls.append((name, uid))
        return None

    async def strict_snapshot(self, uid):
        return 7

    snapshot = strict_snapshot

    with_data_version = staticmethod(response_cache.with_data_version)

    async def aput(self, name, uid, payload, *, version):
        self.aput_calls.append((name, uid, payload, version))


@pytest.fixture(autouse=True)
def _no_stored_overspending(monkeypatch):
    """G493: GET /today adds the stored overspending doc on read (never
    computed); none is stored in these route tests."""
    async def _none(uid):
        return None

    import app.services.overspending as _ov
    monkeypatch.setattr(_ov, "read_stored_overspending", _none)


def test_today_route_now_returns_the_same_account_eligibility_snapshot(monkeypatch):
    """G110: Home's 'spend from' line reads this off plain GET /today —
    the same {account_id: {short, headroom}} shape /today/cover-plan
    already returns, straight from compute_today_items's own out-param."""
    calls = []

    async def compute(uid, payday_preview=False, persist=True, account_eligibility_out=None):
        calls.append({"uid": uid, "payday_preview": payday_preview, "persist": persist})
        if account_eligibility_out is not None:
            account_eligibility_out["acc-1"] = {"short": True, "headroom": -2.5}
            account_eligibility_out["acc-2"] = {"short": False, "headroom": 40.0}
        return [{"id": "move-1", "type": "move", "headline": "Move £20"}]

    async def _settled(uid):
        return {"status": "ok", "calculation_status": "complete", "safe_to_spend": 100000.0}  # G436: only its health is read

    monkeypatch.setattr(companion_router, "_cached_left_to_spend", _settled)
    monkeypatch.setattr(companion_router, "compute_today_items", compute)
    spy = _CacheSpy()
    monkeypatch.setattr(companion_router, "response_cache", spy)

    result = asyncio.run(companion_router.get_today(payday_preview=0, user={"email": "kevin"}))

    # persist stays at its default (True) — G110 only adds the out-param,
    # it must not touch the existing persist/caching contract.
    assert calls == [{"uid": "kevin", "payday_preview": False, "persist": True}]
    assert result == {
        "status": "ok",
        "items": [{"id": "move-1", "type": "move", "headline": "Move £20"}],
        # G436: the figures are each account's own, as the engine built them: no cap,
        # no allocation, no extra keys from the router.
        "account_eligibility": {
            "acc-1": {"short": True, "headroom": -2.5},
            "acc-2": {"short": False, "headroom": 40.0},
        },
        # G493: added on read, outside the cache.
        "overspending": None,
        "data_version": 7,
    }
    # The enriched payload is what actually gets cached, not a stripped copy
    # (the G493 overspending key is added after the cache write).
    cached_payload = {k: v for k, v in result.items() if k not in {"overspending", "data_version"}}
    assert spy.aput_calls == [("today", "kevin", cached_payload, 7)]


def test_today_route_payday_preview_still_skips_the_response_cache(monkeypatch):
    """Preview requests are a one-off design/QA look, never read from or
    written to the cache — G110 must not change that, only add a key to
    the payload both branches already build."""
    async def compute(uid, payday_preview=False, persist=True, account_eligibility_out=None):
        if account_eligibility_out is not None:
            account_eligibility_out["acc-1"] = {"short": False, "headroom": 12.0}
        return []

    async def _settled(uid):
        return {"status": "ok", "calculation_status": "complete", "safe_to_spend": 100000.0}  # G436: only its health is read

    monkeypatch.setattr(companion_router, "_cached_left_to_spend", _settled)
    monkeypatch.setattr(companion_router, "compute_today_items", compute)
    spy = _CacheSpy()
    monkeypatch.setattr(companion_router, "response_cache", spy)

    result = asyncio.run(companion_router.get_today(payday_preview=1, user={"email": "kevin"}))

    assert spy.aget_calls == []
    assert spy.aput_calls == []
    assert result == {
        "status": "ok",
        "items": [],
        "account_eligibility": {"acc-1": {"short": False, "headroom": 12.0}},
        "overspending": None,
        "data_version": 7,
    }


def test_today_route_returns_cached_payload_unchanged_when_warm(monkeypatch):
    """A warm cache entry (already carrying account_eligibility from a
    prior call, or an old entry from before G110 that simply lacks the
    key) is returned as-is -- GET /today must not recompute just to backfill
    a field on a cache hit."""
    async def compute(*args, **kwargs):
        raise AssertionError("must not recompute on a warm cache hit")

    monkeypatch.setattr(companion_router, "compute_today_items", compute)
    spy = _CacheSpy()
    cached_payload = {"status": "ok", "items": [{"id": "old"}]}

    async def warm_aget(name, uid):
        return cached_payload

    spy.aget = warm_aget
    monkeypatch.setattr(companion_router, "response_cache", spy)

    result = asyncio.run(companion_router.get_today(payday_preview=0, user={"email": "kevin"}))

    # G493: the stored overspending key is added to a copy; the cached entry is untouched.
    assert result == {**cached_payload, "overspending": None}
    assert "overspending" not in cached_payload
