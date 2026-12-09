"""G529: card repayment debits settle the corresponding planned payment."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

import app.services.planned as planned

UID = "fixture-g529@example.test"
DAY = datetime(2026, 12, 9)


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, _length):
        return list(self.docs)


class _Collection:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, _projection=None):
        def matches(doc):
            for key, expected in query.items():
                value = doc.get(key)
                if isinstance(expected, dict):
                    if "$gte" in expected and value < expected["$gte"]:
                        return False
                    if "$lt" in expected and value >= expected["$lt"]:
                        return False
                elif value != expected:
                    return False
            return True
        return _Cursor([doc for doc in self.docs if matches(doc)])

    async def distinct(self, key, query):
        return [doc[key] for doc in self.docs if doc.get("user_id") == query["user_id"]
                and doc.get("status") == query["status"] and doc.get(key) is not None]

    async def update_one(self, query, update):
        for doc in self.docs:
            if all(doc.get(key) == value for key, value in query.items()):
                doc.update(update["$set"])
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)


def _plan(id_, name, amount=120.0, **extra):
    return {"_id": id_, "user_id": UID, "name": name, "amount": amount,
            "date": DAY, "created_at": datetime(2026, 12, 2), "status": "planned", **extra}


def _debit(id_, text, amount=120.0, **extra):
    return {"_id": id_, "user_id": UID, "transaction_type": "debit", "amount": amount,
            "date": DAY, "account_id": "bank", "description": text, "category": "Transfer", **extra}


def _accounts():
    return [
        {"_id": "bank", "user_id": UID, "type": "current", "provider": "Barclays"},
        {"_id": "amex", "user_id": UID, "type": "credit_card", "provider": "amex", "name": "Amex 1234",
         "balance": 0},
        {"_id": "other", "user_id": UID, "type": "credit_card", "provider": "natwest", "name": "NatWest Card 5678",
         "sort_code": "11-22-33", "account_number": "00001111"},
    ]


def _settle(monkeypatch, plans, txns, accounts=None, changed=True):
    plan_col = _Collection(plans)
    monkeypatch.setattr(planned, "planned_expenses_col", plan_col)
    monkeypatch.setattr(planned, "transactions_col", _Collection(txns))
    monkeypatch.setattr(planned, "yapily_transactions_col", _Collection([]))
    monkeypatch.setattr(planned, "accounts_col", _Collection(accounts or _accounts()))
    monkeypatch.setattr(planned, "yapily_accounts_col", _Collection([]))
    async def invalidate(_uid):
        pass

    monkeypatch.setattr(planned.response_cache, "ainvalidate", invalidate)
    monkeypatch.setattr(planned.timeutil, "user_today", lambda: DAY.date())
    assert asyncio.run(planned.settle_planned_expenses(UID)) is changed
    return plans


def test_legacy_amex_plan_settles_on_a_transfer_categorised_direct_debit(monkeypatch):
    plans = _settle(
        monkeypatch,
        [_plan("p1", "Amex pay off", amount=708.93)],
        [_debit("d1", "AMERICAN EXPRESS 1111-222222-33333 DDR", amount=708.93)],
    )

    assert plans[0]["status"] == "settled"
    assert plans[0]["matched_txn_id"] == "d1"


def test_legacy_plan_can_match_a_card_direct_debit_without_a_connected_card(monkeypatch):
    plans = _settle(
        monkeypatch,
        [_plan("p1", "Amex pay off")],
        [
            _debit("wrong-rail", "AMERICAN EXPRESS CARD"),
            _debit("wrong-issuer", "BARCLAYCARD DDR"),
            _debit("right", "AMERICAN EXPRESS 1111-222222-33333 DDR"),
        ],
        accounts=[_accounts()[0]],
    )

    assert plans[0]["matched_txn_id"] == "right"


def test_attributed_plan_only_settles_on_its_own_card_repayment(monkeypatch):
    plans = _settle(
        monkeypatch,
        [_plan("p1", "Card payment", card_dest_account_id="other")],
        [
            _debit("wrong", "AMERICAN EXPRESS DIRECT DEBIT"),
            _debit("right", "NATWEST DIRECT DEBIT", custom_category="Transfer"),
        ],
    )

    assert plans[0]["status"] == "settled"
    assert plans[0]["matched_txn_id"] == "right"


def test_card_plan_rejects_ordinary_transfer_credit_and_reused_debit(monkeypatch):
    plans = _settle(
        monkeypatch,
        [
            _plan("p1", "Card payment", card_dest_account_id="other"),
            _plan("p2", "Second card payment", card_dest_account_id="other"),
        ],
        [
            _debit("ordinary", "TRANSFER TO SAVINGS"),
            {**_debit("credit", "NATWEST DIRECT DEBIT"), "transaction_type": "credit"},
            _debit("repayment", "NATWEST DIRECT DEBIT", own_transfer_match={
                "card_repayment": {"issuer": "natwest", "card_account_id": "other"},
            }),
        ],
    )

    assert plans[0]["status"] == "settled"
    assert plans[0]["matched_txn_id"] == "repayment"
    assert plans[1]["status"] == "planned"


def test_card_plan_accepts_exact_bank_counterparty_evidence(monkeypatch):
    plans = _settle(
        monkeypatch,
        [_plan("p1", "Card payment", card_dest_account_id="other")],
        [_debit("d1", "BANK PAYMENT", party_sort_code="112233", party_number="00001111")],
    )

    assert plans[0]["status"] == "settled"
    assert plans[0]["matched_txn_id"] == "d1"


def test_saved_card_repayment_stamp_is_exact_card_evidence():
    accounts = {str(account["_id"]): account for account in _accounts()}
    row = _debit("d1", "UNRELATED", own_transfer_match={
        "card_repayment": {"issuer": "natwest", "card_account_id": "other"},
    })

    assert planned._card_repayment_destination(row, accounts, {"natwest": ["other"]}) == ("other", None)


def test_missing_selected_or_ambiguous_legacy_card_never_falls_back_to_amount_only(monkeypatch):
    accounts = _accounts() + [
        {"_id": "amex-two", "user_id": UID, "type": "credit_card", "provider": "amex", "name": "Amex 9999"},
    ]
    plans = _settle(
        monkeypatch,
        [
            _plan("missing", "Card payment", card_dest_account_id="deleted-card"),
            _plan("ambiguous", "Amex pay off"),
        ],
        [_debit("unrelated", "GROCERIES", category="Groceries")],
        accounts,
        changed=False,
    )

    assert [plan["status"] for plan in plans] == ["planned", "planned"]


@pytest.mark.parametrize("text", ["TRANSFER TO SAVINGS", "STANDING ORDER RENT", "FASTER PAYMENT HOLIDAY FUND"])
def test_ordinary_transfer_never_settles_a_non_card_planned_expense(monkeypatch, text):
    plans = _settle(
        monkeypatch,
        [_plan("rent", "Rent"), _plan("holiday", "Holiday deposit")],
        [_debit("own-move", text)],
        changed=False,
    )

    assert [plan["status"] for plan in plans] == ["planned", "planned"]
    assert all("matched_txn_id" not in plan for plan in plans)


def test_non_card_planned_expense_still_settles_on_a_real_spend_debit(monkeypatch):
    plans = _settle(
        monkeypatch,
        [_plan("rent", "Rent")],
        [_debit("own-move", "TRANSFER TO SAVINGS"), _debit("real", "LANDLORD RENT", category="Housing")],
    )

    assert plans[0]["status"] == "settled"
    assert plans[0]["matched_txn_id"] == "real"
