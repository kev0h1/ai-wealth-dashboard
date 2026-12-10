"""G538 reconciliation pass at sync. Synthetic data only; the model is always mocked."""
import asyncio
import json

import app.services.payment_check as pc
from tests.test_g537_payment_check import (BA_PAYMENT, NONE, PAIR, TODAY, UID, World, _bill, _row, _statement_bill)

BA_BILL_DUE = "2026-12-09"


def _ba_world(monkeypatch, rows=None):
    return World(monkeypatch, rows if rows is not None else [_row(*BA_PAYMENT[:4], merchant=BA_PAYMENT[4])])


def test_kevins_ba_10_dec_pair_is_confident_verified_and_looks_paid(monkeypatch):
    w = _ba_world(monkeypatch)
    bill = _statement_bill("ba", 3260.59, due=BA_BILL_DUE)
    bill["amount"] = 3200.0     # an estimate: not exact, not within 1%, so no deterministic tier
    w.queue = [PAIR("b1", "p1", 0.93, "3,260.59 left Barclays on 10 Dec; the BA Amex bill was 3,200.00 due 9 Dec")]
    out = w.run([bill])
    d = w.decision(bill)
    assert out["paid"] == 1 and out["check"] == 0 and out["model_calls"] == 1
    assert d["verdict"] == "paid" and d["tier"] == 3 and d["txn_id"] == "t-ba" and d["confidence"] == 0.93
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert kept == [] and paid[0]["looks_paid"] is True and paid[0]["payment_check"]["date"] == "2026-12-10"
    assert asyncio.run(pc.not_this_one(UID, pc.bill_key(bill))) is True     # reuses G537's undo


def test_a_plausible_pair_is_only_a_check_then_yes_means_paid_and_no_means_excluded(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "ACME UTILITIES REF 77", "Acme Utilities", category="Bills")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.65, "33.00 left on 9 Dec; the bill was 30.00 due 9 Dec")]
    out = w.run([bill])
    assert out["paid"] == 0 and out["check"] == 1
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert paid == [] and len(kept) == 1                       # still due: no figure changes
    assert {k: v for k, v in kept[0].items() if k != "payment_suggestion"} == bill
    assert kept[0]["payment_suggestion"]["amount"] == 33.0 and kept[0]["payment_suggestion"]["date"] == "2026-12-09"
    # yes: counts as paid and teaches an alias
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), True, TODAY)) is True
    assert w.decision(bill)["verdict"] == "paid" and any(d.get("kind") == "alias" for d in w.checks.docs)
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert kept == [] and paid[0]["looks_paid"] is True
    # an answered check cannot be answered twice
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), True, TODAY)) is False


def test_check_answered_no_records_an_exclusion_and_is_not_reoffered(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.6)]
    w.run([bill])
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), False, TODAY)) is True
    d = w.decision(bill)
    assert d["verdict"] == "rejected" and d["excluded_txn_ids"] == ["t-1"]
    calls = len(w.calls)
    out = w.run([bill])
    assert out["paid"] == 0 and out["check"] == 0 and len(w.calls) == calls
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert paid == [] and kept == [bill]


def test_the_answer_is_scoped_to_the_callers_own_open_check(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.6)]
    w.run([bill])
    assert asyncio.run(pc.answer_check("someone-else@example.test", pc.bill_key(bill), True, TODAY)) is False
    assert asyncio.run(pc.answer_check(UID, "no-such-bill", True, TODAY)) is False
    assert w.decision(bill)["verdict"] == "check"


def test_hard_checks_reject_a_wrong_account_amount_or_date(monkeypatch):
    w = World(monkeypatch, [])
    bill = _bill("SEVERN TRENT", 30.0)
    due = [bill]
    ctx = asyncio.run(pc._load_context(UID, due, TODAY))
    good = _row("g", 9, 31.0, "WATER", "Water")
    assert pc.verify_pair(bill, good, ctx, TODAY)
    assert not pc.verify_pair(bill, {**good, "account_id": "other"}, ctx, TODAY)          # wrong account
    assert not pc.verify_pair(bill, _row("a", 9, 90.0, "WATER", "Water"), ctx, TODAY)     # wrong amount
    assert not pc.verify_pair(bill, _row("d", 1, 31.0, "WATER", "Water"), ctx, TODAY)     # before the window
    assert not pc.verify_pair(bill, good, ctx, TODAY, {"g"})                               # already used


def test_a_model_pair_that_fails_the_amount_check_is_never_applied(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    small, big = _bill("SEVERN TRENT", 30.0), _bill("BIG BILL", 500.0)
    w.queue = [PAIR("b2", "p1", 0.99, "Looks right")]   # b2 is the 500.00 bill: a wrong amount
    out = w.run([small, big])
    assert out["paid"] == 0 and out["check"] == 0 and w.decision(big) is None


def test_one_payment_proposed_for_two_equal_bills_applies_to_neither(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 52.0, "SOME PAYMENT REF 77", "Acme")])
    a, b = _bill("FIRST BILL", 50.0), _bill("SECOND BILL", 50.0, due="2026-12-09")
    w.queue = [json.dumps({"pairs": [
        {"bill": "b1", "payment": "p1", "confidence": 0.9, "reason": "x"},
        {"bill": "b2", "payment": "p1", "confidence": 0.9, "reason": "x"}]})]
    out = w.run([a, b])
    assert out["paid"] == 0 and out["check"] == 0


def test_two_same_issuer_cards_and_a_pan_less_payment_never_auto_apply(monkeypatch):
    # Two Amex cards, one payment with no card number: at most "Check this", never paid.
    w = World(monkeypatch, [_row("t-x", 10, 3260.59, "REWARD CARD PAYMENT", "", category="Debt")])
    ba = _statement_bill("ba", 3200.0, due=BA_BILL_DUE)
    corp = _statement_bill("corp", 700.0, due=BA_BILL_DUE)
    w.queue = [PAIR("b1", "p1", 0.97, "3,260.59 left on 10 Dec; the card bill was about 3,200.00")]
    out = w.run([ba, corp])
    assert out["paid"] == 0 and out["check"] == 1
    assert w.decision(ba)["verdict"] == "check"
    assert w.terms.docs[0]["payment_match"] == {"kind": "contains", "text": "32000"}   # nothing learned
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [ba, corp], []))
    assert paid == [] and len(kept) == 2                                             # both stay reserved


def test_one_call_per_account_not_per_bill_and_the_cache_makes_no_second_call(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme"), _row("t-2", 9, 13.0, "OTHER THING 5", "Other")])
    a, b = _bill("A BILL", 30.0), _bill("B BILL", 12.0)
    w.queue = [NONE]
    out = w.run([a, b])
    assert out["model_calls"] == 1 and len(w.calls) == 1
    assert "b2" in w.calls[0] and "p2" in w.calls[0]
    w.run([a, b])
    assert len(w.calls) == 1                                        # same set: cached
    w.txns.docs.append(_row("t-3", 10, 31.0, "NEW PAYMENT 9", "New"))
    w.queue = [NONE]
    w.run([a, b])
    assert len(w.calls) == 2                                        # a new payment is a new set


def test_the_daily_cap_is_shared_and_counts_one_call_per_account(monkeypatch):
    assert pc.DAILY_CAP == 6
    monkeypatch.setattr(pc, "DAILY_CAP", 1)
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    w.queue = [NONE, NONE]
    assert w.run([_bill("A BILL", 30.0)])["model_calls"] == 1
    w.txns.docs.append(_row("t-2", 10, 31.0, "NEW PAYMENT 9", "New"))
    assert w.run([_bill("A BILL", 30.0)])["model_calls"] == 0       # the cap holds


def test_nothing_is_asked_when_no_payment_could_pass_the_hard_checks(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 900.0, "BIG PURCHASE", "Shop")])
    out = w.run([_bill("A BILL", 30.0)])
    assert out["model_calls"] == 0 and w.calls == []
