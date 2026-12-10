"""A209: ONE duplicate rule set (app/services/txn_dedupe.py) behind every path.

The same synthetic rows go through (1) ingest (find_existing_match, then the
A207 count rule), (2) the A208 post-sync recheck and (3) the clean-up script,
and each path must reach the identical decision. Also covers the narrow signature
fallback and distinct-day cadence in analytics._detect_recurring.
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


def _gym(months, **extra):
    return [{"date": datetime(2026, m, 5), "amount": -12.0, "account_id": "a", "description": "GYM", "merchant_name": "GYM",
             "transaction_type": "debit", "category": "Subscriptions", **extra} for m in months]


def _series(rows):
    from app.routers.analytics import _detect_recurring
    return _detect_recurring(rows, today=date(2026, 11, 20))


def test_monthly_plus_genuine_twin_keeps_the_series_and_next_date():
    """Distinct bank ids / balances prove a twin genuine: it is its own occurrence
    with its own amount, but cadence uses distinct days so the series and its
    next date are unchanged. The predicted per-occurrence amount is a mean of
    payments, never a sum, so it does not double."""
    base = _gym((7, 8, 9, 10), running_balance=500.0)
    solo = _series(base)
    assert len(solo) == 1
    twin = dict(base[3], running_balance=488.0, bank_txn_id="b2")
    out = _series(base + [twin])
    assert len(out) == 1
    assert out[0]["next_date"] == solo[0]["next_date"] and out[0]["avg_interval"] == solo[0]["avg_interval"]
    assert out[0]["occurrences"] == 5 and out[0]["avg_amount"] == solo[0]["avg_amount"] == 12.0
    # a twin with a slightly different amount keeps its own amount: the recent mean moves by a third of the gap
    odd = _series(base + [dict(twin, amount=-12.5)])
    assert len(odd) == 1 and odd[0]["avg_amount"] == pytest.approx((12 + 12 + 12.5) / 3, abs=0.01)


def test_monthly_plus_undecided_copy_is_collapsed_not_double_counted():
    base = _gym((7, 8, 9, 10))
    solo = _series(base)
    out = _series(base + [dict(base[3])])  # same everything, no ids or balances: rule 4, undecided
    assert len(out) == 1 and out[0]["occurrences"] == 4 and out[0]["next_date"] == solo[0]["next_date"]
    same_balance = _series(_gym((7, 8, 9, 10), running_balance=500.0) + [dict(base[3], running_balance=500.0)])
    assert same_balance[0]["occurrences"] == 4


def test_yapily_copies_are_collapsed():
    """Yapily rows live in a collection with no duplicate_of and no ids/balances."""
    base = _gym((7, 8, 9, 10), source="yapily")
    out = _series(base + [dict(base[2], description="gym  ")])  # normalised description matches
    assert len(out) == 1 and out[0]["occurrences"] == 4


def test_narrow_copy_signature_never_merges_provably_genuine_rows():
    from app.routers.analytics import _same_payment_copy as same
    a = _gym((10,))[0]
    assert same(a, dict(a))
    assert not same(dict(a, bank_txn_id="x"), dict(a, bank_txn_id="y"))
    assert not same(dict(a, running_balance=1.0), dict(a, running_balance=2.0))
    assert not same(a, dict(a, amount=-13.0)) and not same(a, dict(a, account_id="b"))
    assert not same(a, dict(a, date=datetime(2026, 10, 6))) and not same(a, dict(a, description="OTHER"))


def test_proven_duplicates_are_still_excluded_from_recurring_detection():
    """True duplicates never reach _detect_recurring: the shared rules mark them
    duplicate_of and every transactions_col read hides marked rows."""
    from app.db.scoped import DedupedTransactionsCollection
    from app.routers.analytics import _detect_recurring
    assert isinstance(dbc.transactions_col, DedupedTransactionsCollection)  # the real read path hides marked rows
    assert DedupedTransactionsCollection._live(None) == {"duplicate_of": {"$exists": False}}
    stored = [dict(mk(f"s{m}", 1, bal=float(100 + m)), date=datetime(2026, m, 5), amount=12.0, transaction_type="debit")
              for m in (7, 8, 9, 10)]
    stored.append(dict(stored[3], _id="s10-copy", first_seen=datetime(2026, 11, 2)))  # re-pulled copy, equal balance
    plan = td.analyse_account(stored)["plan"]
    assert plan == [("s10", "s10-copy", "running_balance")]
    hidden = {d for _, d, _ in plan}
    visible = [r for r in stored if r["_id"] not in hidden]
    as_txn = lambda rows: [{"date": r["date"], "amount": -12.0, "account_id": "a", "description": "GYM", "merchant_name": "GYM",  # noqa: E731
                            "transaction_type": "debit", "category": "Subscriptions"} for r in rows]
    assert _detect_recurring(as_txn(visible), today=date(2026, 11, 20)) == _detect_recurring(as_txn(stored[:4]), today=date(2026, 11, 20))
    assert _detect_recurring(as_txn(visible), today=date(2026, 11, 20))[0]["occurrences"] == 4
