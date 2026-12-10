"""G537 payment check. Synthetic data only; the model is always mocked."""
import asyncio
import json
from datetime import date, datetime, timezone

import pytest

import app.services.payment_check as pc
from app.services import recurring_judge
from tests.test_pending_observed import _FakeCursor, _match

UID = "tester@example.test"
TODAY = date(2026, 12, 10)


class Col:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in docs or []]

    def find(self, query=None, projection=None):
        return _FakeCursor([d for d in self.docs if _match(d, query or {})])

    async def find_one(self, query=None, projection=None):
        for d in self.docs:
            if _match(d, query or {}):
                return d
        return None

    async def insert_one(self, doc):
        from pymongo.errors import DuplicateKeyError
        if any(d.get("_id") == doc["_id"] for d in self.docs):
            raise DuplicateKeyError("dup")
        self.docs.append(dict(doc))

    async def delete_one(self, filt):
        for d in self.docs:
            if _match(d, filt):
                self.docs.remove(d)
                return

    async def update_one(self, filt, update, upsert=False):
        target = next((d for d in self.docs if _match(d, filt)), None)
        if target is None:
            if not upsert:
                return
            target = {k: v for k, v in filt.items() if not isinstance(v, dict)}
            self.docs.append(target)
        for k, v in (update.get("$set") or {}).items():
            target[k] = v
        for k, v in (update.get("$inc") or {}).items():
            target[k] = target.get(k, 0) + v
        for k, v in (update.get("$addToSet") or {}).items():
            target.setdefault(k, [])
            if v not in target[k]:
                target[k].append(v)
        for k, v in (update.get("$pull") or {}).items():
            target[k] = [x for x in target.get(k, []) if x != v]


def _acct(aid, **kw):
    base = {"_id": aid, "user_id": UID, "name": aid, "currency": "GBP", "status": "connected", "include_in_safe_to_spend": True}
    return {**base, **kw}


def _row(rid, day, amount, desc, merchant="", account="barc", category="Transfer"):
    return {"_id": rid, "user_id": UID, "account_id": account, "date": datetime(2026, 12, day, 9, 0, tzinfo=timezone.utc),
            "amount": amount, "transaction_type": "debit", "description": desc, "merchant_name": merchant,
            "category": category, "currency": "GBP"}


def _statement_bill(card_id, amount, due="2026-12-10", close="2026-11-25"):
    return {"name": f"card-statement:{card_id}:{close}", "display_name": f"{card_id} payment", "amount": amount,
            "expected_date": due, "days_away": 0, "account_id": "barc", "is_credit_card": False, "category": "Debt",
            "kind": "movement", "is_card_repayment": True, "card_dest_account_id": card_id,
            "amount_basis": "statement_estimate", "pending": True, "occurrence_id": due, "original_date": None}


def _bill(name, amount, due="2026-12-09", category="Bills"):
    return {"name": name, "display_name": name, "amount": amount, "expected_date": due, "days_away": 0,
            "account_id": "barc", "is_credit_card": False, "category": category, "kind": "commitment",
            "pending": True, "occurrence_id": due, "original_date": None}


def PAIR(b, p, conf, reason="A fair match."):
    return json.dumps({"pairs": [{"bill": b, "payment": p, "confidence": conf, "reason": reason}]})


NONE = '{"pairs": []}'


class World:
    """Two Amex cards (the BA card and a Corporate card) paid from one Barclays account."""

    def __init__(self, monkeypatch, rows, bills=None, rule_text="32000"):
        self.checks = Col()
        self.terms = Col([
            {"user_id": UID, "account_id": "ba", "payment_account_id": "barc", "payment_match": {"kind": "contains", "text": rule_text}},
            {"user_id": UID, "account_id": "corp", "payment_account_id": "barc", "payment_match": None},
        ])
        self.accounts = Col([
            _acct("barc", provider="barclays", type="BANK", subtype="TRANSACTION", balance=6000.0),
            _acct("ba", provider="amex", type="CREDIT", subtype="CREDIT_CARD", balance=-3756.0, account_number="1007", name="BA Amex"),
            _acct("corp", provider="amex", type="CREDIT", subtype="CREDIT_CARD", balance=-708.93, account_number="0009", name="Corporate Amex"),
        ])
        self.txns = Col(rows)
        self.cache = Col([{"_id": UID, "recurring_spend": []}])
        for mod, name, col in ((pc, "payment_checks_col", self.checks), (pc, "card_terms_col", self.terms),
                               (pc, "accounts_col", self.accounts), (pc, "transactions_col", self.txns),
                               (pc, "cashflow_cache_col", self.cache)):
            monkeypatch.setattr(mod, name, col)
        self.calls: list[str] = []
        self.reply = PAIR("b1", "p1", 0.95, "Same issuer and card number, the amount is close.")
        self.queue: list[str] = []

        async def fake_model(uid, prompt):
            self.calls.append(prompt)
            return self.queue.pop(0) if self.queue else self.reply
        monkeypatch.setattr(pc, "_call_model", fake_model)
        monkeypatch.setattr(pc, "OPENROUTER_API_KEY", "test-key")
        monkeypatch.setattr(recurring_judge, "_model_calls_allowed", True)

        self.live: list[dict] = []

        async def live_bills(uid):
            return [dict(b) for b in self.live]
        monkeypatch.setattr(pc, "_live_bills", live_bills)

        async def noop(uid):
            return None
        monkeypatch.setattr(pc.response_cache, "ainvalidate", noop)

    def run(self, bills, **kw):
        self.live = [dict(b) for b in bills]
        return asyncio.run(pc.check_bills(UID, bills, TODAY, **kw))

    def decision(self, bill):
        return next((d for d in self.checks.docs if d.get("bill_key") == pc.bill_key(bill)), None)


BA_PAYMENT = ("t-ba", 10, 3260.59, "AMERICAN EXPRESS 3799-111111-41007 DDR", "American Express")
CORP_PAYMENT = ("t-corp", 9, 708.93, "AMERICAN EXPRESS 3799-222222-90009 DDR", "American Express")


def test_kevins_ba_payment_10_dec_is_settled_by_the_model_and_taught_to_the_rule(monkeypatch):
    # The BA statement (an estimate of 3,756.00) was paid 3,260.59 on 10 Dec under a card
    # number the saved rule ("32000") does not name. Not exact, not within 1%: tier 3.
    w = World(monkeypatch, [_row(*BA_PAYMENT[:4], merchant=BA_PAYMENT[4])])
    bill = _statement_bill("ba", 3756.0)
    out = w.run([bill])
    d = w.decision(bill)
    assert out["paid"] == 1 and out["model_calls"] == 1
    assert d["verdict"] == "paid" and d["tier"] == 3 and d["txn_id"] == "t-ba"
    assert len(w.calls) == 1 and "379911111141007" not in w.calls[0]   # the card number never goes to the model
    rule = w.terms.docs[0]["payment_match"]
    assert rule["text"] == "32000" and rule["also"] == ["41007"]        # taught the new form
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert kept == [] and paid[0]["looks_paid"] is True
    assert paid[0]["payment_check"]["amount"] == 3260.59 and paid[0]["payment_check"]["date"] == "2026-12-10"


def test_corporate_708_93_on_9_dec_is_tier_1_with_no_model_call(monkeypatch):
    w = World(monkeypatch, [_row(*CORP_PAYMENT[:4], merchant=CORP_PAYMENT[4])])
    bill = _statement_bill("corp", 708.93, due="2026-12-09", close="2026-11-25")
    out = w.run([bill])
    assert out == {"paid": 1, "check": 0, "model_calls": 0, "checked": 1, "owed": False}
    d = w.decision(bill)
    assert d["tier"] == 1 and d["txn_id"] == "t-corp"
    assert w.terms.docs[1]["payment_match"] == {"kind": "contains", "text": "90009"}   # a card with no rule gets one


def test_tier_2_one_debit_within_one_percent_needs_no_model(monkeypatch):
    w = World(monkeypatch, [_row("t-w", 9, 30.15, "SEVERN TRENT WATER", "Severn Trent", category="Bills")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.run([bill])
    d = w.decision(bill)
    assert d["verdict"] == "paid" and d["tier"] == 2 and w.calls == []


def test_tier_2_is_refused_for_an_unrelated_payee(monkeypatch):
    w = World(monkeypatch, [_row("t-x", 9, 30.15, "CORNER SHOP LONDON", "Corner Shop", category="Shopping")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [NONE]
    w.run([bill])
    assert w.decision(bill) is None   # not tier 2: it reaches the model, which proposed nothing
    assert len(w.calls) == 1


def test_tier_3_none_confident_changes_nothing_and_is_cached(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.3, "Could be, could not.")]
    out = w.run([bill])
    assert out["paid"] == 0 and out["check"] == 0 and w.decision(bill) is None
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert paid == [] and kept == [bill]
    w.run([bill])                       # same candidates: no second call
    assert len(w.calls) == 1
    w.txns.docs.append(_row("t-2", 10, 31.0, "ANOTHER PAYMENT 88", "Other"))   # a new candidate appears
    w.run([bill])
    assert len(w.calls) == 2


@pytest.mark.parametrize("reply", [
    "not json at all",
    PAIR("b1", "p9", 0.99, "x"),                                   # a payment id that was not offered
    PAIR("b7", "p1", 0.99, "x"),                                   # a bill id that was not offered
    PAIR("b1", "p1", 1.7, "x"),                                    # out-of-range confidence
    '{"pairs": [{"bill": "b1", "payment": "p1", "confidence": 0.99, "reason": "x", "extra": 1}]}',
    '{"confidence": 0.99}',
])
def test_invalid_model_replies_change_nothing(monkeypatch, reply):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [reply]
    out = w.run([bill])
    assert out["paid"] == 0 and w.decision(bill) is None


def test_daily_cap_limits_calls_per_user(monkeypatch):
    monkeypatch.setattr(pc, "DAILY_CAP", 1)
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme"), _row("t-2", 9, 12.5, "OTHER THING 5", "Other")])
    a, b = _bill("A BILL", 30.0), _bill("B BILL", 12.0)
    w.queue = [NONE] * 2
    out = w.run([a, b])
    assert out["model_calls"] == 1 and len(w.calls) == 1


def test_not_this_one_excludes_the_payment_undoes_learning_and_is_never_reasked(monkeypatch):
    w = World(monkeypatch, [_row(*BA_PAYMENT[:4], merchant=BA_PAYMENT[4])])
    bill = _statement_bill("ba", 3756.0)
    w.run([bill])
    assert w.terms.docs[0]["payment_match"]["also"] == ["41007"]
    assert asyncio.run(pc.not_this_one(UID, pc.bill_key(bill))) is True
    assert w.terms.docs[0]["payment_match"] == {"kind": "contains", "text": "32000"}   # back as it was
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert paid == [] and kept == [bill]
    calls = len(w.calls)
    out = w.run([bill])                 # the payment is excluded: no candidate, no call, no change
    assert out["paid"] == 0 and len(w.calls) == calls
    assert w.decision(bill)["excluded_txn_ids"] == ["t-ba"]
    assert asyncio.run(pc.not_this_one(UID, pc.bill_key(bill))) is False


def test_another_cards_pan_tail_is_excluded_and_never_reaches_the_model(monkeypatch):
    # The BA bill is 700.00; the only payment near it carries the Corporate card's number.
    w = World(monkeypatch, [_row(*CORP_PAYMENT[:4], merchant=CORP_PAYMENT[4])])
    bill = _statement_bill("ba", 700.0)
    out = w.run([bill])
    assert out["paid"] == 0 and w.calls == [] and w.decision(bill) is None


def test_one_payment_never_satisfies_two_bills(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 50.0, "ELECTRIC CO", "Electric Co", category="Bills")])
    a, b = _bill("ELECTRIC CO", 50.0), _bill("ELECTRIC CO TWO", 50.0, due="2026-12-10")
    out = w.run([a, b])
    assert out["paid"] == 0 and w.calls == []      # contested: neither gets it, the model never sees it


def test_a_payment_an_earlier_decision_used_is_not_offered_to_another_bill(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 50.0, "ELECTRIC CO", "Electric Co", category="Bills")])
    a = _bill("ELECTRIC CO", 50.0)
    w.run([a])
    assert w.decision(a)["verdict"] == "paid"
    b = _bill("OTHER SUPPLIER", 50.0, due="2026-12-10")
    out = w.run([b])
    assert out["paid"] == 0 and w.decision(b) is None


def test_a_row_claimed_by_another_cards_rule_is_excluded(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 10, 3260.59, "AMERICAN EXPRESS 3799-333333-55555 DDR", "American Express")])
    w.terms.docs[1]["payment_match"] = {"kind": "contains", "text": "55555"}      # the Corporate card's own rule names it
    bill = _statement_bill("ba", 3756.0)
    out = w.run([bill])
    assert out["paid"] == 0 and w.calls == []


def test_learning_into_an_alias_makes_next_month_tier_1(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 4, 33.0, "ACME UTILITIES DD REF 77", "Acme Utilities", category="Bills")])
    bill = _bill("SEVERN TRENT", 30.0, due="2026-12-05")
    w.run([bill])                                         # tier 3 picks it and teaches the alias
    assert w.decision(bill)["tier"] == 3 and w.checks.docs and any(d.get("kind") == "alias" for d in w.checks.docs)
    calls = len(w.calls)
    w.txns.docs.append(_row("t-2", 9, 33.0, "ACME UTILITIES DD REF 91", "Acme Utilities", category="Bills"))
    nxt = _bill("SEVERN TRENT", 32.0, due="2026-12-09")
    w.run([nxt])
    assert w.decision(nxt)["tier"] == 1 and len(w.calls) == calls      # resolved without the model


def test_the_api_process_never_calls_the_model_and_is_owed_the_work(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    monkeypatch.setattr(recurring_judge, "_model_calls_allowed", False)
    bill = _bill("SEVERN TRENT", 30.0)
    out = w.run([bill])
    assert out["owed"] is True and w.calls == []
    recurring_judge.pop_model_work_pending(UID)


def test_nothing_runs_on_load_the_build_only_reads_stored_decisions(monkeypatch):
    w = World(monkeypatch, [])

    async def boom(*a, **k):
        raise AssertionError("the model must not be called on load")
    monkeypatch.setattr(pc, "_call_model", boom)
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [_bill("SEVERN TRENT", 30.0)], []))
    assert len(kept) == 1 and paid == [] and w.calls == []


def test_the_prompt_asks_for_strict_json_and_masks_long_numbers(monkeypatch):
    w = World(monkeypatch, [_row(*BA_PAYMENT[:4], merchant=BA_PAYMENT[4])])
    bill = _statement_bill("ba", 3756.0)
    prompt = pc.build_prompt([bill], [w.txns.docs[0]])
    assert "STRICT JSON" in prompt and "…" in prompt and "379911111141007" not in prompt
    assert json.loads(json.dumps({"ok": True}))


def test_a_planned_payment_and_a_predicted_bill_are_checked_the_same_way(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 120.0, "RENT PAYMENT LANDLORD", "Landlord", category="Rent")])
    planned = {**_bill("Deposit", 120.0), "planned": True, "planned_id": "plan-1", "occurrence_id": None, "kind": "movement"}
    out = w.run([planned])
    assert out["paid"] == 1 and w.decision(planned)["tier"] == 1


def test_one_payment_never_settles_two_bills_at_tier_3(monkeypatch):
    # Both bills see the same near-amount payment; the model picks it for the first,
    # so it is gone from the second bill's pool and the model is not asked about it again.
    w = World(monkeypatch, [_row("t-1", 9, 52.0, "SOME PAYMENT REF 77", "Acme")])
    a, b = _bill("FIRST BILL", 50.0), _bill("SECOND BILL", 51.0, due="2026-12-10")
    w.queue = [json.dumps({"pairs": [
        {"bill": "b1", "payment": "p1", "confidence": 0.9, "reason": "Close to the first bill."},
        {"bill": "b2", "payment": "p1", "confidence": 0.85, "reason": "Close to the second bill."}]})]
    out = w.run([a, b])
    paid = [d for d in w.checks.docs if d.get("verdict") == "paid"]
    assert out["paid"] == 1 and len(paid) == 1 and len(w.calls) == 1 and paid[0]["bill_name"] == "FIRST BILL"


def test_a_shrunk_candidate_set_is_not_a_new_candidate(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme"), _row("t-2", 9, 34.0, "OTHER PAYMENT 5", "Other")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [NONE]
    w.run([bill])
    w.txns.docs.pop()                    # one candidate falls away: nothing new to ask about
    w.run([bill])
    assert len(w.calls) == 1
