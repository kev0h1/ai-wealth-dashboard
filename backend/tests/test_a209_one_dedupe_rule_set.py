"""A209: ONE duplicate rule set (app/services/txn_dedupe.py) behind every path.

The same synthetic rows go through (1) ingest (find_existing_match, then the
A207 count rule), (2) the A208 post-sync recheck and (3) the clean-up script,
and each path must reach the identical decision. Also proves the signature
dedupe inside analytics._detect_recurring is NOT redundant (it is kept).
"""
import asyncio
import copy
from datetime import date, datetime
from types import SimpleNamespace

import pytest

import app.db.collections as dbc
import app.services.finexer_sync as fs
import app.services.derived_caches as dc
from app.services import txn_dedupe as td

ACC = "acct"
UID = "a209@example.test"
DAY = datetime(2026, 11, 27, 10)


def mk(_id, seen, *, bank=None, bal=None, desc="PAYMENT"):
    d = {"_id": _id, "account_id": ACC, "user_id": UID, "date": DAY, "amount": 50.0, "currency": "GBP",
         "transaction_type": "credit", "description": desc, "first_seen": datetime(2026, 11, seen)}
    if bank is not None:
        d["bank_txn_id"] = bank
    if bal is not None:
        d["running_balance"] = bal
    return d


# (label, rows in first-seen order, Finexer's own count or None, expected duplicate ids)
SCENARIOS = [
    ("equal balance is a duplicate", [mk("a", 1, bal=100.0), mk("b", 2, bal=100.0)], None, {"b"}),
    ("different balance is genuine even with one bank id",
     [mk("a", 1, bank="x", bal=100.0), mk("b", 2, bank="x", bal=90.0)], None, set()),
    ("bank id with null balances is a duplicate", [mk("a", 1, bank="x"), mk("b", 2, bank="x")], None, {"b"}),
    ("different bank ids, nothing else: leave both", [mk("a", 1, bank="x"), mk("b", 2, bank="y")], None, set()),
    ("balance wins over an interleaved genuine row",
     [mk("a", 1, bal=100.0), mk("b", 2, bal=90.0), mk("c", 3, bal=100.0)], None, {"c"}),
    ("no ids, no balance: leave both and log", [mk("a", 1), mk("b", 2)], None, set()),
    ("Finexer lists fewer than stored: newest beyond the count is marked",
     [mk("a", 1), mk("b", 2), mk("c", 3)], 2, {"c"}),
    ("Finexer count equals stored: genuine, nothing marked", [mk("a", 1), mk("b", 2)], 2, set()),
]


class Cur:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, _n):
        return [copy.deepcopy(r) for r in self.rows]


class Store:
    def __init__(self, rows=()):
        self.rows = {r["_id"]: copy.deepcopy(r) for r in rows}

    @staticmethod
    def _ok(row, query):
        for k, v in query.items():
            actual = row.get(k)
            if isinstance(v, dict):
                if "$gte" in v and not actual >= v["$gte"]:
                    return False
                if "$lt" in v and not actual < v["$lt"]:
                    return False
                if "$in" in v and actual not in v["$in"]:
                    return False
                if "$nin" in v and actual in v["$nin"]:
                    return False
                if "$exists" in v and (k in row) != v["$exists"]:
                    return False
            elif actual != v:
                return False
        return True

    def find(self, query, projection=None):
        rows = [r for r in self.rows.values() if self._ok(r, query)]
        if projection:
            rows = [{k: v for k, v in r.items() if projection.get(k)} for r in rows]
        return Cur(rows)

    async def find_one(self, query):
        return next((copy.deepcopy(r) for r in self.rows.values() if self._ok(r, query)), None)

    async def distinct(self, key, query=None):
        return sorted({r[key] for r in self.rows.values() if self._ok(r, query or {})})

    async def update_one(self, query, update):
        row = self.rows.get(query["_id"])
        if row is None or not self._ok(row, query):
            return SimpleNamespace(modified_count=0)
        row.update(update.get("$set") or {})
        for k, v in (update.get("$addToSet") or {}).items():
            row.setdefault(k, [])
            if v not in row[k]:
                row[k].append(v)
        return SimpleNamespace(modified_count=1)

    def duplicates(self):
        return {i for i, r in self.rows.items() if r.get("duplicate_of")}


def raw_listing(n):
    return [{"id": f"f{i}", "amount": 50.0, "currency": "GBP", "timestamp": DAY.isoformat() + "Z",
             "type": "credit", "status": "booked"} for i in range(n)]


def listing_entry(n):
    groups, ids = fs.listing_groups(raw_listing(n))
    return [{"consent_id": "c1", "groups": groups, "ids": ids}]


def path_ingest(rows, count, monkeypatch):
    """Rows arrive one at a time; a match is skipped, the rest are stored. The
    A207 count rule then runs on the walk's full listing."""
    store = Store()

    async def go():
        for r in rows:
            kept = await td.find_existing_match(store, ACC, r, r["_id"], [])
            if kept is not None:
                continue
            store.rows[r["_id"]] = copy.deepcopy(r)
        skipped = {r["_id"] for r in rows} - set(store.rows)
        monkeypatch.setattr(fs, "transactions_col", store)
        if count is not None:
            await fs._apply_count_rule(ACC, "c1", raw_listing(count), datetime(2026, 1, 1))
        return skipped | store.duplicates()

    return asyncio.run(go())


def path_recheck(rows, count, monkeypatch):
    store = Store(rows)

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", noop)
    groups = {fs._backfill_group(r) for r in rows}
    asyncio.run(fs._recheck_backfilled_groups(ACC, UID, "c1", raw_listing(count) if count is not None else None, groups))
    return store.duplicates()


def path_script(rows, count, monkeypatch):
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts"
    sys.path.insert(0, str(script))
    try:
        import a204_mark_duplicate_transactions as cleanup
    finally:
        sys.path.remove(str(script))
    store = Store(rows)

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(dbc, "transactions_col", store)
    monkeypatch.setattr(dbc, "accounts_col", Store([{"_id": ACC, "user_id": UID}]))
    monkeypatch.setattr(dc, "mark_stale", noop)

    async def provider(_uid, _acc):
        return listing_entry(count) if count is not None else []

    asyncio.run(cleanup.run(True, UID, None, provider))
    return store.duplicates()


@pytest.mark.parametrize("label,rows,count,expected", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_same_input_gives_identical_decisions_on_all_three_paths(label, rows, count, expected, monkeypatch):
    ingest = path_ingest(rows, count, monkeypatch)
    recheck = path_recheck(rows, count, monkeypatch)
    script = path_script(rows, count, monkeypatch)
    assert ingest == recheck == script == expected


def test_no_genuine_transaction_is_ever_merged_by_any_path(monkeypatch):
    """The G541 invariant, local form: rows whose running balances differ are
    never marked by any path, whatever ids, references or counts say."""
    rows = [mk("g1", 1, bank="x", bal=10.0, desc="PAY 17C1F17E5A2B4C3D9E8F"), mk("g2", 2, bank="x", bal=20.0, desc="PAY 17C1F17E5A2B4C3D9E8F"),
            mk("g3", 3, bank="x", bal=30.0, desc="PAY 17C1F17E5A2B4C3D9E8F")]
    for path in (path_ingest, path_recheck, path_script):
        assert path(rows, 1, monkeypatch) == set()


def test_one_marking_write_and_one_pure_ingest_decision_exist():
    import inspect
    for fn in (fs._apply_count_rule, fs._recheck_backfilled_groups):
        assert "mark_duplicates" in inspect.getsource(fn) and "duplicate_of" not in inspect.getsource(fn)
    assert "duplicate_of" not in inspect.getsource(__import__("sys").modules["app.services.finexer_sync"]._upsert_finexer_walk)


def test_detect_recurring_signature_dedupe_is_not_redundant():
    """What it catches: same (date, amount, account) rows in one merchant
    bucket, including GENUINE ones the shared rules must leave alone (differing
    running balances) and undecided ones (rule 4). duplicate_of filtering only
    hides proven duplicates, so these still reach _detect_recurring and would
    give zero-day intervals; the signature dedupe stays."""
    genuine = [mk("g1", 1, bal=100.0), mk("g2", 2, bal=90.0)]
    undecided = [mk("u1", 1), mk("u2", 2)]
    for rows in (genuine, undecided):
        assert td.analyse_account(rows)["plan"] == []  # consolidated rules mark neither
    from app.routers.analytics import _detect_recurring
    base = [{"date": datetime(2026, m, 5), "amount": -12.0, "account_id": "a", "description": "GYM", "merchant_name": "GYM",
             "transaction_type": "debit", "category": "Subscriptions"} for m in (7, 8, 9, 10)]
    twin = [dict(t) for t in base]  # same-day same-amount rows no rule above merges
    out = _detect_recurring(base + twin, today=date(2026, 11, 20))
    solo = _detect_recurring(base, today=date(2026, 11, 20))
    assert solo and out == solo  # the twins are collapsed, so cadence is unchanged
