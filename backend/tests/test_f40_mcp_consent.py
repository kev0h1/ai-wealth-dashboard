"""F40: every MCP connector tool excludes an account whose AIS consent is
withdrawn, expired or lapsed, from the moment that state is known (checked at
request time), including stored summaries.

Part 1 needs no database: the resolver over fake collections, the scoped
collection classes, the cache bypass and the per-tool wiring of
`_handle_tools_call` (every tool in TOOL_SCOPES runs inside the scope).
Part 2 runs real tools through the real scoped collections against the
disposable wealth_test_* database, with synthetic data only."""
import asyncio
import sys
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from motor.motor_asyncio import AsyncIOMotorCollection

import app.db.collections as dbc
from app.db import scoped
from app.db.scoped import AccountScopedCollection, CashflowCacheCollection, DerivedCacheCollection
from app.services import mcp_consent as mc

NOW = datetime(2026, 12, 4, 12, 0, 0)


# ---------------------------------------------------------------- part 1 --
class _Col:
    def __init__(self, docs):
        self.docs = list(docs)

    def find(self, query=None, projection=None):
        q = query or {}
        out = []
        for d in self.docs:
            ok = True
            for k, v in q.items():
                if isinstance(v, dict) and "$in" in v:
                    ok = ok and d.get(k) in v["$in"]
                else:
                    ok = ok and d.get(k) == v
            if ok:
                out.append(d)
        return _Cur(out)


class _Cur:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, _n):
        return list(self.docs)

    def __aiter__(self):
        async def gen():
            for d in self.docs:
                yield d
        return gen()


def _world(monkeypatch, accounts, finexer=(), tl=(), yac=(), ycons=()):
    monkeypatch.setattr(mc, "accounts_col", _Col(accounts))
    monkeypatch.setattr(mc, "finexer_consents_col", _Col(finexer))
    monkeypatch.setattr(mc, "connections_col", _Col(tl))
    monkeypatch.setattr(mc, "yapily_accounts_col", _Col(yac))
    monkeypatch.setattr(mc, "yapily_consents_col", _Col(ycons))


def _ended(uid="u"):
    return asyncio.run(mc.ended_account_ids_now(uid, NOW))


def test_active_consent_is_not_ended(monkeypatch):
    _world(monkeypatch,
           [{"_id": "a1", "user_id": "u", "status": "connected", "connection_id": "c1"}],
           finexer=[{"_id": "c1", "status": "authorized", "expiry_date": NOW + timedelta(days=30)}])
    assert _ended() == set()


@pytest.mark.parametrize("status", ["revoked", "canceled", "expired", "rejected", "pending"])
def test_withdrawn_or_non_authorised_finexer_consent_is_ended(monkeypatch, status):
    _world(monkeypatch,
           [{"_id": "a1", "user_id": "u", "status": "connected", "connection_id": "c1"}],
           finexer=[{"_id": "c1", "status": status}])
    assert _ended() == {"a1"}


def test_account_status_expired_is_ended(monkeypatch):
    _world(monkeypatch,
           [{"_id": "a1", "user_id": "u", "status": "expired", "connection_id": "c1"}],
           finexer=[{"_id": "c1", "status": "authorized"}])
    assert _ended() == {"a1"}


def test_consent_that_lapses_between_sync_and_request_is_ended(monkeypatch):
    # Synced as authorised and connected; expiry_date passed one second ago.
    _world(monkeypatch,
           [{"_id": "a1", "user_id": "u", "status": "connected", "connection_id": "c1"}],
           finexer=[{"_id": "c1", "status": "authorized", "expiry_date": NOW - timedelta(seconds=1)}])
    assert _ended() == {"a1"}


def test_reconfirm_date_alone_does_not_end_a_consent(monkeypatch):
    _world(monkeypatch,
           [{"_id": "a1", "user_id": "u", "status": "connected", "connection_id": "c1"}],
           finexer=[{"_id": "c1", "status": "authorized", "authed_at": NOW - timedelta(days=200),
                     "expiry_date": NOW + timedelta(days=100)}])
    assert _ended() == set()


def test_missing_consent_is_ended_but_offline_never(monkeypatch):
    _world(monkeypatch, [
        {"_id": "gone", "user_id": "u", "status": "connected", "connection_id": "nope"},
        {"_id": "off", "user_id": "u", "status": "connected"},
    ])
    assert _ended() == {"gone"}


def test_truelayer_expiry_and_reauth(monkeypatch):
    _world(monkeypatch, [
        {"_id": "ok", "user_id": "u", "connection_id": "t1"},
        {"_id": "old", "user_id": "u", "connection_id": "t2"},
        {"_id": "re", "user_id": "u", "connection_id": "t3"},
    ], tl=[
        {"_id": "t1", "consent_expires_at": NOW + timedelta(days=1)},
        {"_id": "t2", "consent_expires_at": NOW - timedelta(minutes=1)},
        {"_id": "t3", "needs_reauth": True},
    ])
    assert _ended() == {"old", "re"}


def test_yapily_not_authorised_is_ended(monkeypatch):
    _world(monkeypatch, [], yac=[
        {"_id": "y1", "user_id": "u", "consent": "yc1"},
        {"_id": "y2", "user_id": "u", "consent": "yc2"},
    ], ycons=[{"_id": "yc1", "user_id": "u", "status": "AUTHORIZED"},
              {"_id": "yc2", "user_id": "u", "status": "REVOKED"}])
    assert _ended() == {"y2"}


def test_scoped_filter_hides_ended_ids_only_inside_scope():
    col = AccountScopedCollection(dbc.db, "transactions", field="account_id")
    assert col._scoped({"user_id": "u"}) == {"user_id": "u"}  # outside the scope: untouched
    token = scoped.set_ended({"a1"})
    try:
        f = col._scoped({"user_id": "u"})
        assert f["$and"][0] == {"user_id": "u"}
        assert "a1" in f["$and"][1]["account_id"]["$nin"]
        assert col._scoped(None)["$and"][0] == {}
    finally:
        scoped.reset_ended(token)
    assert scoped.ended_in_scope() == frozenset()


def test_derived_cache_reads_empty_and_swallows_writes_inside_scope():
    col = DerivedCacheCollection(dbc.db, "savings_insights")
    token = scoped.set_ended({"a1"})
    try:
        assert asyncio.run(col.find_one({"_id": "u"})) is None
        assert asyncio.run(col.update_one({"_id": "u"}, {"$set": {"x": 1}}, upsert=True)).modified_count == 0
        assert asyncio.run(col.count_documents({})) == 0
    finally:
        scoped.reset_ended(token)


def test_response_cache_is_bypassed_and_not_written_inside_scope():
    from app.services import response_cache
    token = scoped.set_ended({"a1"})
    try:
        assert asyncio.run(response_cache.aget("debt_plan", "u")) is None
        assert asyncio.run(response_cache.aput("debt_plan", "u", {"x": 1}, version=1)) is None
        assert "u" not in response_cache._caches.get("debt_plan", {})
    finally:
        scoped.reset_ended(token)


def test_counted_accounts_treats_scoped_ids_as_ended():
    from app.services.counted_accounts import connection_ended, ended_account_ids
    assert not connection_ended({"_id": "a1", "status": "connected"})
    token = scoped.set_ended({"a1"})
    try:
        assert connection_ended({"_id": "a1", "status": "connected"})
        assert connection_ended({"id": "a1"})
        assert not connection_ended({"_id": "a2", "status": "connected"})
    finally:
        scoped.reset_ended(token)


def test_every_mcp_tool_runs_inside_the_scope(monkeypatch):
    import app.routers.mcp as mcp

    async def fake_resolver(uid, now=None):
        return {"a1"}

    monkeypatch.setattr(mc, "ended_account_ids_now", fake_resolver)
    seen = []

    async def fake_exec(uid, name, args):
        seen.append((name, scoped.ended_in_scope()))
        return {"ok": True}

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(mcp, "execute_tool", fake_exec)
    monkeypatch.setattr(mcp, "check_mcp_allowance", noop)
    monkeypatch.setattr(mcp, "_write_audit", noop)
    for name, scope in mcp.TOOL_SCOPES.items():
        principal = {"uid": "u", "scopes": {scope}}
        if name in mcp.TIP_TOOL_NAMES and not mcp.tips_tools_enabled():
            continue
        asyncio.run(mcp._handle_tools_call(principal, {"name": name, "arguments": {}}))
    ran = {n for n, _ in seen}
    expected = {n for n in mcp.TOOL_SCOPES if not (n in mcp.TIP_TOOL_NAMES and not mcp.tips_tools_enabled())}
    assert ran == expected and len(ran) >= 20
    assert all(s == frozenset({"a1"}) for _, s in seen)
    assert scoped.ended_in_scope() == frozenset()  # released after each call


# ---------------------------------------------------------------- part 2 --
def _rebind(client):
    """Point every app module's collection handles at a per-test client (same
    idea as test_scenarios._rebind_collections) but keep the F40 scoped
    classes, so the real scoping runs. Returns a restore callable."""
    from app.core.config import MONGO_DB
    from app.db.guard import TEST_DB_NAME_RE
    assert TEST_DB_NAME_RE.match(MONGO_DB)
    new_db = client[MONGO_DB]
    original_db = dbc.db
    originals = {k: v for k, v in vars(dbc).items() if k.endswith("_col") and isinstance(v, AsyncIOMotorCollection)}
    new = {}
    for k, o in originals.items():
        if isinstance(o, AccountScopedCollection):
            new[id(o)] = AccountScopedCollection(new_db, o.name, field=o._scope_field)
        elif isinstance(o, CashflowCacheCollection):
            new[id(o)] = CashflowCacheCollection(new_db, o.name)
        elif isinstance(o, DerivedCacheCollection):
            new[id(o)] = DerivedCacheCollection(new_db, o.name)
        else:
            new[id(o)] = new_db[o.name]
    back = {id(n): o for k, o in originals.items() for n in [new[id(o)]]}

    def swap(mapping, db_from, db_to):
        # Re-scan every time: modules first imported DURING the test bound the new handles.
        mods = [m for n, m in list(sys.modules.items()) if m is not None and (n == "app" or n.startswith("app."))]
        for mod in mods:
            for attr, value in list(vars(mod).items()):
                if value is db_from:
                    setattr(mod, attr, db_to)
                elif id(value) in mapping and isinstance(value, AsyncIOMotorCollection):
                    setattr(mod, attr, mapping[id(value)])
                elif type(value) in (tuple, list) and any(id(x) in mapping for x in value):
                    setattr(mod, attr, type(value)(mapping.get(id(x), x) for x in value))

    swap(new, original_db, new_db)

    def restore():
        swap(back, new_db, original_db)

    return restore


@pytest.fixture
def world():
    from app.db.guard import make_guarded_client_class
    from app.core.config import MONGO_URI
    global _LOOP
    client = make_guarded_client_class()(MONGO_URI, serverSelectionTimeoutMS=2000)
    _LOOP = asyncio.new_event_loop()
    restore = _rebind(client)
    yield client
    restore()
    client.close()
    _LOOP.close()
    _LOOP = None


_LOOP = None


def _run(coro):
    # One loop per test: Motor binds a client to the first loop that uses it.
    return _LOOP.run_until_complete(coro)


def _tool(uid, name, args=None):
    import app.routers.mcp as mcp
    from app.services.penny_tools import execute_tool

    async def go():
        return await mc.run_scoped(uid, execute_tool, uid, name, args or {})
    return _run(go())


def _seed(uid, *, ended_status="connected"):
    """Four bank accounts on four consents plus one offline account:
    live, withdrawn, lapsed by expiry (still 'connected' at sync), expired status."""
    t = uuid4().hex[:6]
    ids = {k: f"{k}-{t}" for k in ("live", "withdrawn", "lapsed", "expired", "offline")}
    now = datetime.utcnow()  # naive-ok: stored naive UTC

    async def go():
        for k, st, exp in (("live", "authorized", now + timedelta(days=60)),
                           ("withdrawn", "revoked", now + timedelta(days=60)),
                           ("lapsed", "authorized", now - timedelta(minutes=5)),
                           ("expired", "authorized", now + timedelta(days=60))):
            await dbc.finexer_consents_col.insert_one({"_id": f"c-{ids[k]}", "user_id": uid, "status": st, "expiry_date": exp, "last_synced": now - timedelta(hours=1)})
            await dbc.accounts_col.insert_one({
                "_id": ids[k], "user_id": uid, "name": f"{k.title()} Current", "type": "TRANSACTION",
                "subtype": "CURRENT", "balance": 100.0, "currency": "GBP", "provider": "Finexer",
                "status": "expired" if k == "expired" else "connected", "connection_id": f"c-{ids[k]}",
            })
            await dbc.transactions_col.insert_one({
                "_id": f"t-{ids[k]}", "user_id": uid, "account_id": ids[k], "date": now - timedelta(days=2),
                "amount": 40.0, "currency": "GBP", "description": f"SHOP {k}", "merchant_name": f"Shop {k}",
                "category": "Shopping", "custom_category": None, "transaction_type": "debit",
            })
        await dbc.manual_accounts_col.insert_one({
            "_id": ids["offline"], "user_id": uid, "name": "Offline Pot", "type": "savings", "balance": 50.0, "currency": "GBP",
        })
    _run(go())
    return ids


def test_get_accounts_lists_only_live_and_user_entered(world):
    uid = f"f40-{uuid4().hex[:8]}@example.test"
    ids = _seed(uid)
    out = _tool(uid, "get_accounts")
    got = {a["id"] for a in out["accounts"]}
    assert ids["live"] in got and ids["offline"] in got
    for k in ("withdrawn", "lapsed", "expired"):
        assert ids[k] not in got
    # Outside the connector (no scope) the app's own view is unchanged.
    plain = _run(__import__("app.routers.accounts", fromlist=["x"]).get_accounts(user={"email": uid}))
    assert {a.id for a in plain} >= {ids["live"], ids["lapsed"], ids["withdrawn"], ids["expired"]}


def test_account_activity_and_category_spend_exclude_ended_accounts(world):
    uid = f"f40-{uuid4().hex[:8]}@example.test"
    ids = _seed(uid)
    for k in ("withdrawn", "lapsed", "expired"):
        out = _tool(uid, "get_account_activity", {"account_id_or_name": ids[k]})
        assert "SHOP" not in str(out), (k, out)
    live = _tool(uid, "get_account_activity", {"account_id_or_name": ids["live"]})
    assert "Shop live" in str(live) or "SHOP live" in str(live)
    spend = _tool(uid, "get_category_spend", {"category": "Shopping", "months": 1})
    text = str(spend)
    for k in ("withdrawn", "lapsed", "expired"):
        assert f"Shop {k}" not in text and f"SHOP {k}" not in text
    # 40 from the live account only (not 160): totals recompute without ended accounts.
    assert "160" not in text


def test_stored_summaries_are_bypassed_only_while_an_account_is_ended(world, monkeypatch):
    import app.services.penny_tools as pt
    monkeypatch.setattr(pt, "tips_tools_enabled", lambda: True)
    uid = f"f40-{uuid4().hex[:8]}@example.test"

    async def seed_insight():
        await dbc.savings_insights_col.insert_one({
            "_id": f"i-{uid}", "user_id": uid, "insight_id": "ins1", "title": "Stored", "category": "x",
            "score": 1, "body": "b",
        })
    _run(seed_insight())
    # No ended account: the stored summary is served as before.
    before = _tool(uid, "get_insights")
    assert before.get("insights"), before
    ids = _seed(uid)
    after = _tool(uid, "get_insights")
    assert not after.get("insights"), after


def test_response_cache_is_not_served_or_polluted_while_an_account_is_ended(world):
    from app.services import response_cache
    uid = f"f40-{uuid4().hex[:8]}@example.test"

    async def go():
        v = await response_cache.snapshot(uid)
        await response_cache.aput("debt_plan", uid, {"total": 999}, version=v)
        assert await response_cache.aget("debt_plan", uid) == {"total": 999}
        token = scoped.set_ended({"a1"})
        try:
            assert await response_cache.aget("debt_plan", uid) is None
            await response_cache.aput("debt_plan", uid, {"total": 1}, version=v)
        finally:
            scoped.reset_ended(token)
        return await response_cache.aget("debt_plan", uid)

    assert _run(go()) == {"total": 999}  # the scoped write never replaced the app's entry


def test_left_to_spend_and_upcoming_drop_ended_accounts(world):
    from app.routers.analytics import PATTERNS_VERSION
    uid = f"f40-{uuid4().hex[:8]}@example.test"
    ids = _seed(uid)

    async def prep():
        await dbc.preferences_col.insert_one({"user_id": uid, "pay_period_config": {"type": "calendar_month"}})
        await dbc.cashflow_cache_col.insert_one({
            "_id": uid, "patterns_version": PATTERNS_VERSION, "bnpl_commitments": [],
            "recurring_spend": [], "recurring_income": [], "avg_daily_spend": 0,
        })
    _run(prep())
    plain = _tool_unscoped(uid, "get_safe_to_spend")
    via_mcp = _tool(uid, "get_safe_to_spend")
    # The app's own figure still pools the withdrawn and lapsed accounts it has not
    # flagged (unchanged); the connector's figure is the live account alone.
    assert plain["safe_to_spend_cash"]["raw"] == 300.0
    assert via_mcp["safe_to_spend_cash"]["raw"] == 100.0
    assert via_mcp["safe_to_spend"]["raw"] == 100.0


def _tool_unscoped(uid, name, args=None):
    from app.services.penny_tools import execute_tool
    return _run(execute_tool(uid, name, args or {}))


def test_cashflow_cache_filters_ended_series_drops_blobs_and_is_not_polluted(world):
    uid = f"f40-{uuid4().hex[:8]}@example.test"
    ids = _seed(uid)

    async def go():
        await dbc.cashflow_cache_col.insert_one({
            "_id": uid, "bnpl_commitments": [], "avg_daily_spend": 0,
            "recurring_spend": [
                {"key": "Gym", "avg_amount": 20, "account_id": ids["lapsed"]},
                {"key": "Rent", "avg_amount": 500, "account_id": ids["live"]},
                {"key": "Manual bill", "avg_amount": 5},
            ],
            "monthly_cf": {"data": {"income": 9999}, "computed_at": datetime.utcnow(), "version": 1},
            "total_baselines": {"90": {"x": 1}},
        })
        async with mc.mcp_scope(uid):
            inside = await dbc.cashflow_cache_col.find_one({"_id": uid})
            await dbc.cashflow_cache_col.update_one({"_id": uid}, {"$set": {"monthly_cf": {"data": {"income": 1}}}})
        outside = await dbc.cashflow_cache_col.find_one({"_id": uid})
        return inside, outside

    inside, outside = _run(go())
    assert [s["key"] for s in inside["recurring_spend"]] == ["Rent", "Manual bill"]
    assert "monthly_cf" not in inside and "total_baselines" not in inside
    assert len(outside["recurring_spend"]) == 3 and outside["monthly_cf"]["data"] == {"income": 9999}


def test_recurring_payments_tool_omits_ended_accounts_series(world):
    from app.routers.analytics import PATTERNS_VERSION
    uid = f"f40-{uuid4().hex[:8]}@example.test"
    ids = _seed(uid)

    async def prep():
        await dbc.preferences_col.insert_one({"user_id": uid, "pay_period_config": {"type": "calendar_month"}})
        await dbc.cashflow_cache_col.insert_one({
            "_id": uid, "patterns_version": PATTERNS_VERSION, "bnpl_commitments": [], "recurring_income": [],
            "avg_daily_spend": 0,
            "recurring_spend": [
                {"key": "GYM ENDED", "avg_amount": 20.0, "avg_interval": 30, "next_date": "2026-12-20",
                 "account_id": ids["lapsed"], "account_name": "Lapsed Current", "category": "Fitness"},
                {"key": "RENT LIVE", "avg_amount": 500.0, "avg_interval": 30, "next_date": "2026-12-20",
                 "account_id": ids["live"], "account_name": "Live Current", "category": "Rent"},
            ],
        })
    _run(prep())
    plain = str(_tool_unscoped(uid, "get_recurring_payments"))
    text = str(_tool(uid, "get_recurring_payments"))
    assert "GYM ENDED" in plain and "RENT LIVE" in plain  # the series exist for the app
    assert "GYM ENDED" not in text and "RENT LIVE" in text
