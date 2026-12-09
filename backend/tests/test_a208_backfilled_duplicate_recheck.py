"""A208: field backfills recheck only their affected A207 transaction groups."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

import app.services.finexer_sync as fs
from app.services import txn_dedupe as td


ACC = "natwest"
UID = "a208@example.test"


def row(_id, *, bank=None, balance=None, seen=1, currency="GBP", category="Income"):
    out = {
        "_id": _id, "account_id": ACC, "user_id": UID,
        "date": datetime(2026, 11, 27, 10), "amount": 655.0,
        "currency": currency, "transaction_type": "credit", "category": category,
        "description": "PAYMENT", "first_seen": datetime(2026, 11, seen),
    }
    if bank is not None:
        out["bank_txn_id"] = bank
    if balance is not None:
        out["running_balance"] = balance
    return out


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, _limit):
        return [dict(row) for row in self.rows]


class Store:
    def __init__(self, rows):
        self.rows = {row["_id"]: dict(row) for row in rows}

    def find(self, query, projection=None):
        def matches(row):
            for key, expected in query.items():
                actual = row.get(key)
                if isinstance(expected, dict):
                    if "$gte" in expected and actual < expected["$gte"]:
                        return False
                    if "$lt" in expected and actual >= expected["$lt"]:
                        return False
                    if "$in" in expected and actual not in expected["$in"]:
                        return False
                elif actual != expected:
                    return False
            return True

        rows = [row for row in self.rows.values() if matches(row)]
        if projection:
            rows = [{key: value for key, value in row.items() if projection.get(key)} for row in rows]
        return Cursor(rows)

    async def find_one_and_update(self, query, update, *, upsert, projection, return_document):
        previous = self.rows[query["_id"]].copy()
        self.rows[query["_id"]].update(update["$set"])
        return {key: value for key, value in previous.items() if projection.get(key)}

    async def update_one(self, query, update):
        row = self.rows[query["_id"]]
        if query.get("duplicate_of", {}).get("$exists") is False and row.get("duplicate_of") is not None:
            return SimpleNamespace(modified_count=0)
        row.update(update.get("$set") or {})
        return SimpleNamespace(modified_count=1)


def run_recheck(store, rows):
    groups = {fs._backfill_group(row) for row in rows}
    listing = [{"id": row["_id"], "amount": row["amount"], "currency": row["currency"],
                "timestamp": row["date"].isoformat() + "Z", "type": "credit", "status": "booked"}
               for row in rows]
    return asyncio.run(fs._recheck_backfilled_groups(ACC, UID, "consent", listing, groups))


def test_backfilled_transfer_and_income_pair_marks_equal_id_and_balance(monkeypatch):
    transfer = row("transfer", bank="bank-27", balance=1200.0, category="Transfer")
    income = row("income", bank="bank-27", balance=1200.0, seen=2, category="Income")
    store = Store([transfer, income])
    stale = []
    async def mark(user_id):
        stale.append(user_id)
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)

    assert run_recheck(store, [transfer, income]) == 1
    assert store.rows["income"]["duplicate_of"] == "transfer"
    assert store.rows["income"]["duplicate_reason"] == "running_balance"
    assert stale == [UID]
    assert run_recheck(store, [transfer, income]) == 0


def test_same_bank_id_with_unequal_known_balances_stays_distinct(monkeypatch):
    first = row("first", bank="same-id", balance=1200.0)
    second = row("second", bank="same-id", balance=1855.0, seen=2)
    store = Store([first, second])
    async def mark(_user_id):
        return None
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)

    assert run_recheck(store, [first, second]) == 0
    assert "duplicate_of" not in store.rows["first"] and "duplicate_of" not in store.rows["second"]


def test_id_only_backfill_marks_without_running_balance(monkeypatch):
    first = row("first", bank="same-id")
    second = row("second", bank="same-id", seen=2)
    store = Store([first, second])
    async def mark(_user_id):
        return None
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)

    assert run_recheck(store, [first, second]) == 1
    assert store.rows["second"]["duplicate_reason"] == "bank_txn_id"


def test_null_balance_row_cannot_bridge_two_known_unequal_balances():
    unknown = row("unknown", bank="same-id")
    first = row("first", bank="same-id", balance=1200.0, seen=2)
    second = row("second", bank="same-id", balance=1855.0, seen=3)

    assert td.analyse_account([unknown, first, second])["plan"] == [("unknown", "first", "bank_txn_id")]
    # One ambiguous older row can match at most one known balance; the other
    # known balance remains a genuine transaction.


def test_null_keeper_cannot_bridge_reference_and_bank_id_children_with_different_balances():
    reference = "17C1F17E5A2B4C3D9E8F7A6B5C4D3E2F"
    unknown = dict(row("unknown", bank="same-id"), description=reference)
    by_reference = dict(row("reference", balance=1200.0, seen=2), description=reference)
    by_id = row("bank-id", bank="same-id", balance=1855.0, seen=3)

    assert td.analyse_account([unknown, by_reference, by_id])["plan"] == [
        ("unknown", "reference", "reference"),
    ]


def test_recheck_never_crosses_currency_even_when_other_fields_match(monkeypatch):
    gbp_old = row("gbp-old", bank="same-id", balance=1200.0)
    gbp_new = row("gbp-new", bank="same-id", balance=1200.0, seen=2)
    eur = row("eur", bank="same-id", balance=1200.0, seen=3, currency="EUR")
    store = Store([gbp_old, gbp_new, eur])
    async def mark(_user_id):
        return None
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)

    assert run_recheck(store, [gbp_old, gbp_new]) == 1
    assert store.rows["gbp-new"]["duplicate_of"] == "gbp-old"
    assert "duplicate_of" not in store.rows["eur"]


def test_flagged_known_balance_keeps_retry_from_bridging_a_new_distinct_row():
    keeper = row("keeper", bank="same-id")
    flagged = dict(row("flagged", bank="same-id", balance=1200.0, seen=2),
                   duplicate_of="keeper", duplicate_reason="bank_txn_id")
    later = row("later", bank="same-id", balance=1855.0, seen=3)

    assert td.analyse_account([keeper, flagged, later])["plan"] == []



def test_equal_balance_wins_over_an_older_id_only_candidate():
    id_only = row("id-only", bank="same-id")
    balanced = row("balanced", bank="different-id", balance=1200.0, seen=2)
    copy = row("copy", bank="same-id", balance=1200.0, seen=3)

    assert td.plan_duplicates([id_only, balanced, copy]) == [("balanced", "copy", "running_balance")]


@pytest.mark.parametrize("walk", ["full", "filtered", "interrupted"])
def test_booked_walk_rechecks_a_field_backfill(monkeypatch, walk):
    transfer = dict(row("transfer", category="Transfer"), custom_category="Transfer")
    income = row("income", seen=2)
    store = Store([transfer, income])
    stale = []
    calls = []

    async def mark(user_id):
        stale.append(user_id)

    async def get(_client, url, params=None, *, counter):
        calls.append(url)
        if len(calls) > 1:
            raise OSError("transaction listing interrupted")
        payload = {
            "data": [
                {"id": item["_id"], "date": "2026-11-27T10:00:00Z", "amount": 655.0,
                 "currency": "GBP", "type": "credit", "status": "booked",
                 "description": "PAYMENT", "balance": 1200.0, "metadata": {"id": "stamped-bank-id"}}
                for item in (transfer, income)
            ],
            "paging": {"next": "/next"} if walk == "interrupted" else {},
        }
        return SimpleNamespace(status_code=200, json=lambda: payload)

    update = store.update_one
    attempts = []

    async def mark_duplicate(query, change):
        attempts.append(query["_id"])
        if len(attempts) == 1:
            raise OSError("temporary database write failure")
        return await update(query, change)

    monkeypatch.setattr(fs, "_get", get)
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)
    monkeypatch.setattr(store, "update_one", mark_duplicate)

    run = fs._walk_transactions(
        None, ACC, UID, None, None, consent_id="consent",
        params={"sync_event": "sample"} if walk == "filtered" else None,
    )
    if walk == "interrupted":
        with pytest.raises(OSError, match="transaction listing interrupted"):
            asyncio.run(run)
    else:
        assert asyncio.run(run)["ok"] is True

    assert store.rows["transfer"]["running_balance"] == 1200.0
    assert store.rows["transfer"]["custom_category"] == "Transfer"
    assert store.rows["income"]["bank_txn_id"] == "stamped-bank-id"
    assert store.rows["income"]["duplicate_of"] == "transfer"
    assert store.rows["income"]["duplicate_reason"] == "running_balance"
    assert attempts == ["income", "income"]
    assert stale == [UID]


def _dec7_pair():
    def credit(_id, seen):
        return {
            "_id": _id, "account_id": ACC, "user_id": UID,
            "date": datetime(2026, 12, 7, 9), "amount": 107.06, "currency": "GBP",
            "transaction_type": "credit", "category": "Income", "description": "PAYMENT",
            "first_seen": datetime(2026, 12, seen),
        }
    return credit("first", 7), credit("second", 8)


def _run_dec7_sync(monkeypatch, balances):
    first, second = _dec7_pair()
    store = Store([first, second])
    stale = []

    async def mark(user_id):
        stale.append(user_id)

    async def get(_client, url, params=None, *, counter):
        payload = {
            "data": [
                {"id": item["_id"], "date": "2026-12-07T09:00:00Z", "amount": 107.06,
                 "currency": "GBP", "type": "credit", "status": "booked",
                 "description": "PAYMENT", "balance": balances[item["_id"]],
                 "metadata": {"id": "nw-107-06"}}
                for item in (first, second)
            ],
            "paging": {},
        }
        return SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(fs, "_get", get)
    monkeypatch.setattr(fs, "transactions_col", store)
    monkeypatch.setattr(fs, "mark_stale", mark)
    assert "bank_txn_id" not in store.rows["first"] and "running_balance" not in store.rows["first"]
    result = asyncio.run(fs._walk_transactions(None, ACC, UID, None, None, consent_id="consent"))
    assert result["ok"] is True
    return store, stale


def test_dec7_two_income_credits_backfilled_equal_are_marked_duplicate_not_deleted(monkeypatch):
    store, stale = _run_dec7_sync(monkeypatch, {"first": 2500.0, "second": 2500.0})

    assert set(store.rows) == {"first", "second"}
    assert store.rows["first"]["bank_txn_id"] == store.rows["second"]["bank_txn_id"] == "nw-107-06"
    assert store.rows["second"]["duplicate_of"] == "first"
    assert store.rows["second"]["duplicate_reason"] == "running_balance"
    assert "duplicate_of" not in store.rows["first"]
    assert stale == [UID]


def test_dec7_two_income_credits_backfilled_with_different_balances_stay_genuine(monkeypatch):
    store, _stale = _run_dec7_sync(monkeypatch, {"first": 2500.0, "second": 2607.06})

    assert set(store.rows) == {"first", "second"}
    assert store.rows["first"]["running_balance"] != store.rows["second"]["running_balance"]
    assert "duplicate_of" not in store.rows["first"] and "duplicate_of" not in store.rows["second"]
