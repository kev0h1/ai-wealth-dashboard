"""A207: duplicates decided by the bank's running balance first, then Finexer's
own count per consent, otherwise both rows are left and logged. Synthetic data
and a fake Finexer client only (no network, never the real database).
"""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import app.db.collections as dbc
import app.services.finexer_sync as fs
from app.db.scoped import include_duplicates
from app.services import txn_dedupe as td
from tests.test_a204_duplicate_transactions import ACC, Store, fx, row, _ingest, _totals
from tests.test_a183_counterparty import UID


def r(_id, amount, rb=None, hour=10, day=12, seen=None, **extra):
    d = row(_id, amount, day, **extra)
    d["date"] = datetime(2026, 11, day, hour)
    if rb is not None:
        d["running_balance"] = rb
    if seen is not None:
        d["first_seen"] = seen
    return d


def test_genuine_20_pair_an_hour_apart_with_different_balances_is_never_merged():
    a, b = r("p1", 20.0, 500.0, 10), r("p2", 20.0, 480.0, 11, seen=datetime(2026, 11, 12, 12))
    res = td.analyse_account([a, b])
    assert res["plan"] == [] and res["near_misses"][0]["ids"] == ["p1", "p2"]
    # a balance disagreement beats a shared bank id and a shared reference
    assert td.same_transaction(dict(a, bank_txn_id="x"), dict(b, bank_txn_id="x")) is None
    ref = "17C1F17E5A2B4C3D9E8F7A6B5C4D3E2F"
    assert td.same_transaction(dict(a, description=ref), dict(b, description=ref)) is None
    # rule 1: equal balances decide even when the bank ids differ; with a null balance different ids stay distinct
    assert td.same_transaction(dict(a, bank_txn_id="x"), dict(b, running_balance=500.0, bank_txn_id="y")) == "running_balance"
    assert td.same_transaction(dict(a, bank_txn_id="x", running_balance=None), dict(b, bank_txn_id="y", running_balance=None)) is None


def test_repulled_salary_with_equal_balance_is_merged_and_kept_row_is_oldest():
    old = r("sal", 3000.0, 4200.0, 9, day=1, seen=datetime(2026, 11, 1), transaction_type="credit")
    new = r("sal2", 3000.0, 4200.0, 9, day=1, seen=datetime(2026, 11, 26), transaction_type="credit")
    res = td.analyse_account([new, old])
    assert res["plan"] == [("sal", "sal2", "running_balance")]
    assert td.analyse_account([old, dict(new, duplicate_of="sal")])["plan"] == []  # idempotent


def test_24_nov_682_pair_first_seen_1235_and_1835_same_day():
    g1 = r("g1", 682.0, None, 9, day=24, seen=datetime(2026, 11, 24, 12, 35), consent_id="c-old")
    g2 = r("g2", 682.0, None, 9, day=24, seen=datetime(2026, 11, 24, 18, 35), consent_id="c-new")
    key = td.group_key(g1)
    # rule 3 without a count: both stay, logged
    res = td.analyse_account([g1, g2])
    assert res["plan"] == [] and res["undecided"][0]["ids"] == ["g1", "g2"]
    # rule 2: Finexer lists ONE under each live consent; the newest consent's row is kept
    listing = [{"consent_id": "c-new", "groups": {key: 1}, "ids": {"g2"}},
               {"consent_id": "c-old", "groups": {key: 1}, "ids": {"g1"}}]
    assert td.analyse_account([g1, g2], listing)["plan"] == [("g2", "g1", "finexer_count")]
    # the same pair with equal bank balances is rule 1 (oldest kept)
    assert td.analyse_account([dict(g1, running_balance=900.0), dict(g2, running_balance=900.0)])["plan"] == [("g1", "g2", "running_balance")]
    # a count of two means both are genuine
    both = [{"consent_id": "c-new", "groups": {key: 2}, "ids": {"g2"}}]
    assert td.analyse_account([g1, g2], both)["plan"] == []


def test_goldman_5668_one_copy_predating_first_seen_merges_on_balance():
    a = r("gs1", 5668.09, 12000.5, 9, day=30)
    a["date"] = datetime(2026, 10, 30, 9)
    a.pop("first_seen")  # a row stored before first_seen existed
    b = dict(a, _id="gs2", first_seen=datetime(2026, 11, 26))
    res = td.analyse_account([a, b])
    assert res["plan"] == [("gs2", "gs1", "running_balance")]  # the row with first_seen sorts oldest; no row is deleted


def test_null_balance_beyond_finexers_count_marks_extras_and_never_a_balanced_row():
    rows = [r("a", 7.0, None, seen=datetime(2026, 11, 1), consent_id="old"),
            r("b", 7.0, None, seen=datetime(2026, 11, 2), consent_id="new"),
            r("c", 7.0, 90.0, seen=datetime(2026, 11, 3), consent_id="new")]
    key = td.group_key(rows[0])
    listing = [{"consent_id": "new", "groups": {key: 2}, "ids": {"b", "c"}}, {"consent_id": "old", "groups": {key: 2}, "ids": {"a"}}]
    assert td.analyse_account(rows, listing)["plan"] == [("b", "a", "finexer_count")]  # a balanced row is never marked


def test_null_and_no_count_leaves_both_and_logs(monkeypatch, caplog):
    store = Store()
    _ingest(store, [fx("t1", -4.0, desc="PARK")], monkeypatch)
    _ingest(store, [fx("t2", -4.0, desc="PARK")], monkeypatch)
    assert sorted(store.docs) == ["t1", "t2"]
    assert td.analyse_account(list(store.docs.values()))["undecided"]


def test_ingest_equal_balance_is_aliased_different_balance_inserts(monkeypatch):
    store = Store()
    _ingest(store, [fx("s1", 3000.0, "2026-11-01T09:00:00Z", desc="PAYROLL", balance=4200.0),
                    fx("c1", -20.0, "2026-11-12T10:00:00Z", desc="SHOP", balance=500.0)], monkeypatch)
    _ingest(store, [fx("s2", 3000.0, "2026-11-01T09:00:00Z", desc="PAYROLL", balance=4200.0),
                    fx("c2", -20.0, "2026-11-12T11:00:00Z", desc="SHOP", balance=480.0)], monkeypatch)
    assert sorted(store.docs) == ["c1", "c2", "s1"]
    assert store.docs["s1"]["finexer_aliases"] == ["s2"]


def test_ingest_count_rule_uses_the_walk_listing_and_only_fresh_groups(monkeypatch):
    start = datetime(2026, 11, 24, 18, 0)
    old = r("g1", 682.0, None, 9, day=24, seen=datetime(2026, 11, 24, 12, 35))
    new = r("g2", 682.0, None, 9, day=24, seen=datetime(2026, 11, 24, 18, 35), consent_id="c-new")
    stale_old = r("h1", 9.0, None, 9, day=3, seen=datetime(2026, 11, 3))
    stale_dup = r("h2", 9.0, None, 9, day=3, seen=datetime(2026, 11, 4))
    store = Store([old, new, stale_old, stale_dup])
    store.update_calls = []
    orig = store.update_one

    async def upd(flt, u):
        store.update_calls.append(flt["_id"])
        await orig(flt, u)
        return SimpleNamespace(modified_count=1)
    store.update_one = upd
    monkeypatch.setattr(fs, "transactions_col", store)
    listing = [{"id": "g2", "amount": -682.0, "timestamp": "2026-11-24T09:00:00Z", "type": "debit", "status": "booked"},
               {"id": "h1", "amount": -9.0, "timestamp": "2026-11-03T09:00:00Z", "type": "debit", "status": "booked"}]
    assert asyncio.run(fs._apply_count_rule(ACC, "c-new", listing, start)) == 1
    assert store.docs["g1"]["duplicate_of"] == "g2" and "duplicate_of" not in store.docs["h2"]  # older ones wait for the script


class Consents:
    def __init__(self, docs):
        self.docs = {d["_id"]: d for d in docs}

    async def find_one(self, q, projection=None):
        return self.docs.get(q["_id"])


def test_two_live_consents_on_one_account_only_the_newest_ingests(monkeypatch):
    monkeypatch.setattr(fs, "finexer_consents_col", Consents([
        {"_id": "c-old", "status": "authorized", "created_at": datetime(2026, 9, 1)},
        {"_id": "c-new", "status": "authorized", "created_at": datetime(2026, 11, 1)},
        {"_id": "c-dead", "status": "expired", "created_at": datetime(2026, 12, 1)},
    ]))
    fresh = datetime.utcnow()
    run = lambda doc, cid: asyncio.run(fs._superseded_by_newer_consent({"updated_at": fresh, **doc}, cid, fs.finexer_consents_col.docs[cid]))  # noqa: E731
    assert run({"connection_id": "c-new"}, "c-old") is True       # older consent is superseded, skipped
    assert run({"connection_id": "c-old"}, "c-new") is False      # newer takes over
    assert run({"connection_id": "c-new"}, "c-new") is False
    assert run({"connection_id": "c-dead"}, "c-old") is False     # a dead owner never blocks
    assert run({}, "c-old") is False
    # the newer consent has not touched the account for days: it is not serving it, the older keeps ingesting
    stale = {"connection_id": "c-new", "updated_at": datetime(2026, 1, 1)}
    assert asyncio.run(fs._superseded_by_newer_consent(stale, "c-old", fs.finexer_consents_col.docs["c-old"])) is False


def test_listing_for_the_script_never_calls_a_bank_sync_route(monkeypatch):
    urls = []

    class Resp:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    async def fake_get(client, url, params=None, *, counter=None):
        urls.append(url)
        if url == "/bank_accounts":
            return Resp({"data": [{"id": "fx1", "fingerprint": "fp1"}]})
        return Resp({"data": [{"id": "x", "amount": -5, "timestamp": "2026-11-05T10:00:00Z", "type": "debit", "status": "booked"}]})

    class Ctx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Cur:
        def __init__(self, d):
            self.d = d

        async def to_list(self, n):
            return self.d

    fake_col = SimpleNamespace(find=lambda q: Cur([{"_id": "c1", "created_at": datetime(2026, 1, 1)}]))
    monkeypatch.setattr(fs, "finexer_consents_col", fake_col)
    monkeypatch.setattr(fs, "_client", lambda: Ctx())
    monkeypatch.setattr(fs, "_get", fake_get)
    out = asyncio.run(fs.listings_for_local_account("u", {"_id": "acc", "fingerprint": "fp1", "finexer_account_id": "fx1"}))
    assert urls == ["/bank_accounts", "/bank_accounts/fx1/transactions"]
    assert out[0]["consent_id"] == "c1" and list(out[0]["groups"].values()) == [1]
    assert not any("sync" in u or "balance" in u for u in urls)


# ---- H140 style scenario on the disposable database ---------------------------

def _rows():
    """Account acc-a, 1 to 30 Nov 2026. Hand computation:
    real: salary credit 3,000.00 (1 Nov); two genuine 20.00 debits an hour apart
    (balances 500.00 and 480.00); Goldman 682.00 (24 Nov, no balance).
    Copies: the salary re-pulled (same balance 4,200.00) and the Goldman row
    seen again at 18:35 (Finexer lists it once).
    Plus one single 4.00 debit, untouched. Correct: income 3,000.00; out
    20 + 20 + 682 + 4 = 726.00 over 4 debits; 5 rows. Naive: income 6,000.00;
    out 20 + 20 + 682 + 682 + 4 = 1,408.00 over 5 debits; 7 rows."""
    base = {"account_id": "acc-a", "currency": "GBP", "category": "Shopping"}
    mk = lambda i, amt, d, h, tt, seen, rb=None, **x: {  # noqa: E731
        **base, "_id": i, "date": datetime(2026, 11, d, h), "amount": amt, "transaction_type": tt, "description": "X" + i[:1],
        "first_seen": seen, **({"running_balance": rb} if rb is not None else {}), **x}
    return [
        mk("sal", 3000.0, 1, 9, "credit", datetime(2026, 11, 1), 4200.0, category="Income"),
        mk("sal2", 3000.0, 1, 9, "credit", datetime(2026, 11, 26), 4200.0, category="Income"),
        mk("p1", 20.0, 12, 10, "debit", datetime(2026, 11, 12, 10), 500.0),
        mk("p2", 20.0, 12, 11, "debit", datetime(2026, 11, 12, 11), 480.0),
        mk("g1", 682.0, 24, 9, "debit", datetime(2026, 11, 24, 12, 35), consent_id="c-old"),
        mk("g2", 682.0, 24, 9, "debit", datetime(2026, 11, 24, 18, 35), consent_id="c-new"),
        mk("u1", 4.0, 20, 9, "debit", datetime(2026, 11, 20)),  # single row, untouched
    ]


def test_scenario_income_and_out_not_inflated_on_the_disposable_database(monkeypatch):
    import importlib.util
    import sys
    from pathlib import Path

    from app.core import timeutil
    from app.core.config import MONGO_DB, MONGO_URI
    from app.db.guard import TEST_DB_NAME_RE, make_guarded_client_class
    from tests import test_scenarios as sc

    assert TEST_DB_NAME_RE.match(MONGO_DB)
    monkeypatch.setattr(timeutil, "user_today", lambda: date(2026, 12, 1))
    path = Path(__file__).resolve().parents[1] / "scripts"
    sys.path.insert(0, str(path))
    try:
        import a204_mark_duplicate_transactions as cleanup
    finally:
        sys.path.remove(str(path))
    key = td.group_key(_rows()[4])

    async def provider(uid, acc):
        return [{"consent_id": "c-new", "groups": {key: 1}, "ids": {"g2"}}]

    async def go():
        client = make_guarded_client_class()(MONGO_URI, maxPoolSize=5, serverSelectionTimeoutMS=8000)
        restore = sc._rebind_collections(client)
        try:
            col = dbc.transactions_col
            from app.services import spend_verdict
            uid = "a207-scenario@example.test"
            await col.delete_many({"user_id": uid})
            await col.insert_many([dict(x, user_id=uid) for x in _rows()])
            before = await spend_verdict._load_period_txns(uid, date(2026, 11, 1), date(2026, 11, 30))
            assert _totals(before) == (6000.0, 1408.0, 7)
            dry = await cleanup.run(False, uid, None, provider)
            assert dry["to_mark_running_balance"] == 1 and dry["to_mark_finexer_count"] == 1 and dry["near_miss_genuine"] == 1
            assert "marked" not in dry and await col.count_documents({}) == 7
            done = await cleanup.run(True, uid, None, provider)
            assert done["marked"] == 2
            again = await cleanup.run(True, uid, None, provider)
            assert "marked" not in again
            with include_duplicates():
                assert await col.count_documents({"user_id": uid}) == 7  # never deleted
                marked = {x["_id"]: x["duplicate_of"] async for x in col.find({"user_id": uid, "duplicate_of": {"$exists": True}})}
            assert marked == {"sal2": "sal", "g1": "g2"}
            after = await spend_verdict._load_period_txns(uid, date(2026, 11, 1), date(2026, 11, 30))
            assert _totals(after) == (3000.0, 726.0, 5)
            await col.delete_many({"user_id": uid})
        finally:
            restore()
            client.close()

    asyncio.run(go())
