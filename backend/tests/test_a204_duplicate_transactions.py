"""A204: Finexer re-issued transaction ids for the same account. Synthetic data
only, shaped like the reported case (a re-pull under new ids, one row with a
changed description but the same payment reference).

Covers the shared rule (app/services/txn_dedupe.py), the ingest alias match, the
read-side guard on transactions_col, the clean-up script (dry run default,
apply, idempotent, never deletes, refuses without MONGO_DB), the /ops/inspect
fixes, and an H140-style hand-computed scenario against the disposable
wealth_test_* database showing income and out are not inflated.
"""
import asyncio
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

import app.db.collections as dbc
import app.services.finexer_sync as fs
import app.services.own_account_transfers as oat
from app.db.scoped import AccountScopedCollection, DedupedTransactionsCollection, include_duplicates
from app.services import txn_dedupe as td
from tests.test_a183_counterparty import FakeAccounts, OWN, UID

REF = "17C1F17E5A2B4C3D9E8F7A6B5C4D3E2F"  # a long bank payment reference
REF2 = "9Z8Y7X6W5V4U3T2S1R0Q"
ACC = "cur"


def row(_id, amount=11.0, day=5, ttype="debit", desc="CARD PAYMENT", seen=1, bank=None, **extra):
    d = {"_id": _id, "account_id": ACC, "user_id": UID, "date": datetime(2026, 11, day), "amount": amount,
         "transaction_type": ttype, "description": desc, "first_seen": datetime(2026, 11, seen)}
    if bank:
        d["bank_txn_id"] = bank
    d.update(extra)
    return d


# ---- the rule ----------------------------------------------------------------

def test_reference_tokens_need_length_and_a_digit():
    assert td.reference_tokens(f"FASTER PAYMENT {REF} ACME") == {REF}
    assert td.reference_tokens("SOMETHINGVERYLONGBUTALLLETTERS") == set()
    assert td.reference_tokens("ref 12345") == set()
    assert td.reference_tokens("CARD 4111111111111111 SHOP") == set()  # a bare number is no reference
    assert td.reference_tokens(None, 5) == set()


def test_rule_bank_id_matches_at_any_date_and_different_ids_never_do():
    a, b = row("old", bank="b1"), row("new", day=20, bank="b1")
    assert td.same_transaction(a, b) == "bank_txn_id"
    assert td.same_transaction(row("x", desc=REF, bank="b1"), row("y", desc=REF, bank="b2")) is None


def test_rule_fallback_needs_reference_day_amount_direction():
    a = row("old", desc=f"BP {REF} ACME")
    assert td.same_transaction(a, row("new", desc=f"changed text {REF}")) == "reference"
    assert td.same_transaction(a, row("n", desc=f"BP {REF}", day=6)) is None
    assert td.same_transaction(a, row("n", desc=f"BP {REF}", amount=12.0)) is None
    assert td.same_transaction(a, row("n", desc=f"BP {REF}", ttype="credit")) is None
    assert td.same_transaction(a, row("n", desc=f"BP {REF[::-1]}")) is None


def test_genuine_same_day_same_amount_without_reference_is_never_merged():
    rows = [row("c1", 3.5, desc="COFFEE SHOP"), row("c2", 3.5, desc="COFFEE SHOP", seen=2),
            row("c3", 3.5, desc="COFFEE SHOP", seen=3, bank="b9")]
    assert td.plan_duplicates(rows) == []


def test_plan_keeps_oldest_marks_newer_and_is_idempotent():
    old = [row("a1", 5668.09, 30, bank="bk1", seen=1), row("a2", 9.96, 2, bank="bk2", seen=1),
           row("a3", 11.0, 5, desc=f"BP {REF} ACME", seen=1)]
    new = [row("n1", 5668.09, 30, bank="bk1", seen=26), row("n2", 9.96, 2, bank="bk2", seen=26),
           row("n3", 11.0, 5, desc=f"BP changed {REF}", seen=26),
           row("n4", 4.0, 7, desc="UNIQUE", seen=26)]
    plan = td.plan_duplicates(old + new)
    assert sorted((k, d) for k, d, _ in plan) == [("a1", "n1"), ("a2", "n2"), ("a3", "n3")]
    marked = [dict(r, duplicate_of=next(k for k, d, _ in plan if d == r["_id"])) if r["_id"] in {d for _, d, _ in plan} else r
              for r in old + new]
    assert td.plan_duplicates(marked) == []


def test_siblings_first_seen_together_and_second_copies_are_not_merged():
    same_walk = [row("s1", 20.0, desc=f"X {REF}", seen=3), row("s2", 20.0, desc=f"X {REF}", seen=3)]
    assert td.plan_duplicates(same_walk) == []
    kept_once = [row("k", 20.0, desc=f"X {REF}", seen=1), row("c1", 20.0, desc=f"X {REF}", seen=26),
                 row("c2", 20.0, desc=f"X {REF}", seen=26)]
    assert [(k, d) for k, d, _ in td.plan_duplicates(kept_once)] == [("k", "c1")]  # claim-once
    # a second run after c1 was marked must not go on to mark c2
    kept_once[1].update(duplicate_of="k", duplicate_reason="reference")
    assert td.plan_duplicates(kept_once) == []
    # a kept row that ingest already aliased is claimed too
    aliased = [row("k", 20.0, desc=f"X {REF}", seen=1, finexer_aliases=["z"]), row("c1", 20.0, desc=f"X {REF}", seen=26)]
    assert td.plan_duplicates(aliased) == []


def test_plan_pairs_two_genuine_identical_rows_one_to_one():
    """Two real identical payments, each re-issued once: both survive."""
    old = [row("a", 20.0, desc=f"X {REF}"), row("b", 20.0, desc="X " + REF2, seen=1)]
    new = [row("a2", 20.0, desc=f"X {REF}", seen=26), row("b2", 20.0, desc="X " + REF2, seen=26)]
    plan = td.plan_duplicates(old + new)
    assert sorted((k, d) for k, d, _ in plan) == [("a", "a2"), ("b", "b2")]


# ---- ingest ------------------------------------------------------------------

class Cur:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, n):
        return [dict(d) for d in self.docs[: n or len(self.docs)]]


def _match(d, q):
    for k, v in q.items():
        val = d.get(k)
        if isinstance(v, dict):
            if "$in" in v and not ((val in v["$in"]) if not isinstance(val, list) else any(x in v["$in"] for x in val)):
                return False
            if "$nin" in v and val in v["$nin"]:
                return False
            if "$gte" in v and not val >= v["$gte"]:
                return False
            if "$lt" in v and not val < v["$lt"]:
                return False
        elif val != v:
            return False
    return True


class Store:
    def __init__(self, docs=()):
        self.docs = {d["_id"]: dict(d) for d in docs}

    def find(self, q, projection=None):
        return Cur([d for d in self.docs.values() if not d.get("duplicate_of") and _match(d, q)]
                   if not q.get("_id", {}).get("$in") and "finexer_aliases" not in q else
                   [d for d in self.docs.values() if _match(d, q)])

    async def update_one(self, flt, upd):
        d = self.docs[flt["_id"]]
        for k, v in (upd.get("$addToSet") or {}).items():
            d.setdefault(k, [])
            if v not in d[k]:
                d[k].append(v)
        d.update(upd.get("$set") or {})

    async def find_one_and_update(self, flt, update, upsert=False, projection=None, return_document=None):
        before = self.docs.get(flt["_id"])
        doc = dict(before or {})
        doc.update(update["$set"])
        if before is None:
            doc.update(update.get("$setOnInsert") or {})
        self.docs[flt["_id"]] = doc
        return dict(before) if before else None


def fx(id_, amount, ts="2026-11-05T09:30:00Z", desc="CARD", bank=None, **extra):
    t = {"id": id_, "amount": amount, "timestamp": ts, "description": desc, "type": "debit" if amount < 0 else "credit",
         "status": "booked", "metadata": {"id": bank} if bank else {}}
    t.update(extra)
    return t


def _ingest(store, txns, monkeypatch):
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(oat, "accounts_col", FakeAccounts(OWN))
    return asyncio.run(fs._upsert_finexer_walk(txns, ACC, UID, None, {"changed": False}))


def test_repull_with_new_ids_inserts_nothing_and_records_aliases(monkeypatch):
    store = Store()
    first = [fx("t1", -5668.09, "2026-10-30T10:00:00Z", bank="bk1"), fx("t2", -9.96, "2026-11-02T10:00:00Z", bank="bk2")]
    _ingest(store, first, monkeypatch)
    store.docs["t1"]["custom_category"] = "Bills"
    again = [fx("n1", -5668.09, "2026-10-30T10:00:00Z", bank="bk1"), fx("n2", -9.96, "2026-11-02T10:00:00Z", bank="bk2")]
    new, _ = _ingest(store, again, monkeypatch)
    _ingest(store, again, monkeypatch)  # a second sync: aliased ids are skipped
    assert sorted(store.docs) == ["t1", "t2"] and new == []
    assert store.docs["t1"]["finexer_aliases"] == ["n1"] and store.docs["t1"]["custom_category"] == "Bills"


def test_changed_description_same_reference_is_not_inserted_twice(monkeypatch):
    store = Store()
    _ingest(store, [fx("t3", -11, desc=f"BP {REF} ACME")], monkeypatch)
    _ingest(store, [fx("n3", -11, desc=f"BP revised {REF}")], monkeypatch)
    assert list(store.docs) == ["t3"] and store.docs["t3"]["finexer_aliases"] == ["n3"]


def test_genuine_same_day_same_amount_rows_both_insert(monkeypatch):
    store = Store()
    _ingest(store, [fx("c1", -3.5, desc="COFFEE")], monkeypatch)
    _ingest(store, [fx("c2", -3.5, desc="COFFEE", bank="b2")], monkeypatch)
    _ingest(store, [fx("c3", -3.5, desc=f"COFFEE {REF}", bank="b3"), fx("c4", -3.5, desc=f"COFFEE {REF}", bank="b4")], monkeypatch)
    assert sorted(store.docs) == ["c1", "c2", "c3", "c4"]


def test_two_rows_with_one_reference_in_one_payload_both_insert(monkeypatch):
    store = Store()
    _ingest(store, [fx("p1", -20, desc=f"X {REF}"), fx("p2", -20, desc=f"X {REF}")], monkeypatch)
    assert sorted(store.docs) == ["p1", "p2"]


def test_pending_rows_never_match_and_known_id_still_updates(monkeypatch):
    store = Store()
    _, pending = _ingest(store, [fx("t1", -9, status="pending", desc=f"X {REF}")], monkeypatch)
    assert store.docs == {} and len(pending) == 1
    _ingest(store, [fx("t1", -9, desc=f"X {REF}")], monkeypatch)
    _ingest(store, [fx("t1", -9, desc=f"X {REF} edited")], monkeypatch)
    assert list(store.docs) == ["t1"] and "edited" in store.docs["t1"]["description"]


# ---- read-side guard ----------------------------------------------------------

def test_guard_adds_the_filter_to_every_read_and_include_duplicates_lifts_it(monkeypatch):
    seen = {}
    monkeypatch.setattr(AccountScopedCollection, "find", lambda self, *a, **k: seen.setdefault("find", a))
    monkeypatch.setattr(AccountScopedCollection, "aggregate", lambda self, p, *a, **k: seen.setdefault("agg", p))
    col = dbc.transactions_col
    assert isinstance(col, DedupedTransactionsCollection)
    col.find({"user_id": "u"})
    assert seen["find"][0] == {"$and": [{"user_id": "u"}, {"duplicate_of": {"$exists": False}}]}
    col.aggregate([{"$match": {"user_id": "u"}}])
    assert seen["agg"][0] == {"$match": {"duplicate_of": {"$exists": False}}}
    seen.clear()
    with include_duplicates():
        col.find({"user_id": "u"})
        col.aggregate([{"$match": {}}])
    assert seen["find"][0] == {"user_id": "u"} and seen["agg"] == [{"$match": {}}]
    assert DedupedTransactionsCollection._live(None) == {"duplicate_of": {"$exists": False}}


# ---- real-database scenario + clean-up script (H140 style) ---------------------

def _scenario_rows():
    """Account `acc-a`, period 1 to 30 Nov 2026. Hand computation:
    real rows (kept): salary credit 3,000.00 on 1 Nov; Goldman debit 682.00 on
    24 Nov; interest credit 9.96 on 2 Nov; a coffee debit 3.50 twice on 10 Nov
    (two genuine purchases). Re-issued copies (new ids, later first_seen): the
    salary, the 682.00 and the interest, each with the same bank id, plus the
    GBP 11 debit on 5 Nov whose description changed but whose reference is the
    same, kept row and copy.
    Correct totals: income 3,000.00 + 9.96 = 3,009.96; out 682.00 + 3.50 + 3.50
    + 11.00 = 700.00 across 4 debits, 6 rows in all. Naive totals double the
    four re-issued copies: income 6,019.92, out 682 + 11 (twice) + 7 = 1,393.00
    over 10 rows."""
    mk = lambda i, amt, d, tt, desc, seen, bank=None, **x: {  # noqa: E731
        "_id": i, "account_id": "acc-a", "date": datetime(2026, 11, d), "amount": amt, "transaction_type": tt,
        "description": desc, "category": "Income" if tt == "credit" else "Shopping", "currency": "GBP",
        "first_seen": datetime(2026, 11, seen), **({"bank_txn_id": bank} if bank else {}), **x}
    return [
        mk("k-sal", 3000.0, 1, "credit", "ACME PAYROLL", 1, "b-sal"),
        mk("k-int", 9.96, 2, "credit", "INTEREST", 1, "b-int"),
        mk("k-11", 11.0, 5, "debit", f"CARD {REF}", 1),
        mk("k-gs", 682.0, 24, "debit", "GOLDMAN", 1, "b-gs"),
        mk("k-c1", 3.5, 10, "debit", "COFFEE", 1),
        mk("k-c2", 3.5, 10, "debit", "COFFEE", 1),
        mk("n-sal", 3000.0, 1, "credit", "ACME PAYROLL", 26, "b-sal"),
        mk("n-int", 9.96, 2, "credit", "INTEREST", 26, "b-int"),
        mk("n-11", 11.0, 5, "debit", f"CARD changed text {REF}", 26),
        mk("n-gs", 682.0, 24, "debit", "GOLDMAN", 26, "b-gs"),
    ]


def _totals(rows):
    inc = round(sum(r["amount"] for r in rows if not r["debit"]), 2)
    out = round(sum(r["amount"] for r in rows if r["debit"]), 2)
    return inc, out, len(rows)


def test_script_and_readers_on_the_disposable_database(monkeypatch):
    from app.core import timeutil
    from app.core.config import MONGO_DB, MONGO_URI
    from app.db.guard import TEST_DB_NAME_RE, make_guarded_client_class
    from tests import test_scenarios as sc

    assert TEST_DB_NAME_RE.match(MONGO_DB)
    monkeypatch.setattr(timeutil, "user_today", lambda: date(2026, 12, 1))
    script = Path(__file__).resolve().parents[1] / "scripts"
    sys.path.insert(0, str(script))
    try:
        import a204_mark_duplicate_transactions as cleanup
    finally:
        sys.path.remove(str(script))

    async def go():
        client = make_guarded_client_class()(MONGO_URI, maxPoolSize=5, serverSelectionTimeoutMS=8000)
        restore = sc._rebind_collections(client)
        try:
            col = dbc.transactions_col
            assert isinstance(col, DedupedTransactionsCollection)
            from app.services import spend_verdict
            uid = "a204-scenario@example.test"
            await col.delete_many({"user_id": uid})
            rows = [dict(r, user_id=uid) for r in _scenario_rows()]
            await col.insert_many(rows)

            before = await spend_verdict._load_period_txns(uid, date(2026, 11, 1), date(2026, 11, 30))
            assert _totals(before) == (6019.92, 1393.0, 10)  # the inflation this item fixes

            dry = await cleanup.run(False, uid, None)
            assert dry["to_mark_bank_txn_id"] == 3 and dry["to_mark_reference"] == 1 and "marked" not in dry
            assert await col.count_documents({}) == 10  # a dry run wrote nothing

            done = await cleanup.run(True, uid, None)
            assert done["marked"] == 4
            again = await cleanup.run(True, uid, None)
            assert "marked" not in again and not any(k.startswith("to_mark") for k in again)

            with include_duplicates():
                assert await col.count_documents({"user_id": uid}) == 10  # never deleted
                marked = {r["_id"]: r["duplicate_of"] async for r in col.find({"user_id": uid, "duplicate_of": {"$exists": True}})}
            assert marked == {"n-sal": "k-sal", "n-int": "k-int", "n-11": "k-11", "n-gs": "k-gs"}
            assert await col.count_documents({"user_id": uid}) == 6
            assert await col.find_one({"_id": "n-sal"}) is None
            assert len([r async for r in col.aggregate([{"$match": {"user_id": uid}}])]) == 6
            assert await col.distinct("_id", {"user_id": uid}) and "n-gs" not in await col.distinct("_id", {"user_id": uid})

            after = await spend_verdict._load_period_txns(uid, date(2026, 11, 1), date(2026, 11, 30))
            assert _totals(after) == (3009.96, 700.0, 6)
            await col.delete_many({"user_id": uid})
        finally:
            restore()
            client.close()

    asyncio.run(go())


def test_script_refuses_without_mongo_db():
    env = {k: v for k, v in os.environ.items() if k != "MONGO_DB"}
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "scripts" / "a204_mark_duplicate_transactions.py")],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "MONGO_DB" in r.stderr
