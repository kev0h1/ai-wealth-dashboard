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
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), True, TODAY)) == "ok"
    assert w.decision(bill)["verdict"] == "paid" and any(d.get("kind") == "alias" for d in w.checks.docs)
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert kept == [] and paid[0]["looks_paid"] is True
    # an answered check cannot be answered twice
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), True, TODAY)) == "missing"


def test_check_answered_no_records_an_exclusion_and_is_not_reoffered(monkeypatch):
    w = World(monkeypatch, [_row("t-1", 9, 33.0, "SOME PAYMENT REF 77", "Acme")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.6)]
    w.run([bill])
    assert asyncio.run(pc.answer_check(UID, pc.bill_key(bill), False, TODAY)) == "ok"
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
    assert asyncio.run(pc.answer_check("someone-else@example.test", pc.bill_key(bill), True, TODAY)) == "missing"
    assert asyncio.run(pc.answer_check(UID, "no-such-bill", True, TODAY)) == "missing"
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


def _check_world(monkeypatch, rows=None, bills=None):
    w = World(monkeypatch, rows if rows is not None else [_row("t-1", 9, 33.0, "ACME UTILITIES REF 77", "Acme Utilities", category="Bills")])
    bill = _bill("SEVERN TRENT", 30.0)
    w.queue = [PAIR("b1", "p1", 0.6, "33.00 left on 9 Dec; the bill was 30.00")]
    w.run(bills or [bill])
    assert w.decision(bill)["verdict"] == "check"
    return w, bill


def _second_check(w, bill):
    """A stale second open check on the same payment (e.g. raised before the first was answered)."""
    second = _bill("SECOND SUPPLIER", 31.0, due="2026-12-09")
    first = w.decision(bill)
    w.checks.docs.append({**first, "_id": pc._decision_id(UID, pc.bill_key(second)), "bill_key": pc.bill_key(second),
                          "bill_name": second["name"], "bill_amount": 31.0})
    w.live = [dict(bill), dict(second)]
    return second


def _yes(bill):
    return asyncio.run(pc.answer_check(UID, pc.bill_key(bill), True, TODAY))


def test_yes_is_refused_when_tier_1_or_2_took_the_payment_after_the_check(monkeypatch):
    w, bill = _check_world(monkeypatch)
    other = _bill("ACME UTILITIES", 33.0, due="2026-12-09")        # an exact-amount bill: tier 1 takes the payment
    w.queue = []
    w.run([bill, other])
    assert w.decision(other)["verdict"] == "paid" and w.decision(other)["txn_id"] == "t-1"
    assert _yes(bill) == "stale"
    assert w.decision(bill)["verdict"] == "stale"
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [bill], []))
    assert paid == [] and kept == [bill]                            # still due, nothing changed


def test_yes_is_refused_when_another_bills_yes_took_the_payment(monkeypatch):
    w, bill = _check_world(monkeypatch)
    second = _second_check(w, bill)
    assert _yes(bill) == "ok"
    assert _yes(second) == "stale"
    assert len([d for d in w.checks.docs if d.get("verdict") == "paid"]) == 1


def test_yes_is_refused_when_the_live_bill_was_edited_out_of_tolerance(monkeypatch):
    w, bill = _check_world(monkeypatch)
    w.live = [{**bill, "amount": 400.0}]
    assert _yes(bill) == "stale"
    assert w.decision(bill)["verdict"] == "stale"
    w2, bill2 = _check_world(monkeypatch)
    w2.live = [{**bill2, "expected_date": "2026-12-31"}]            # the due date moved far from the payment
    assert _yes(bill2) == "stale"


def test_yes_is_refused_when_the_bill_is_gone_or_the_payment_is_claimed_by_a_rule(monkeypatch):
    w, bill = _check_world(monkeypatch)
    w.live = []
    assert _yes(bill) == "stale"
    w2, bill2 = _check_world(monkeypatch)
    w2.terms.docs[1]["payment_match"] = {"kind": "contains", "text": "ACME UTILITIES"}   # another card's rule now names it
    assert _yes(bill2) == "stale"


def test_concurrent_yeses_for_two_bills_exactly_one_succeeds(monkeypatch):
    w, bill = _check_world(monkeypatch)
    second = _second_check(w, bill)

    async def both():
        return await asyncio.gather(pc.answer_check(UID, pc.bill_key(bill), True, TODAY),
                                    pc.answer_check(UID, pc.bill_key(second), True, TODAY))
    results = asyncio.run(both())
    assert sorted(results) == ["ok", "stale"]
    claims = [d for d in w.checks.docs if d.get("kind") == "claim"]
    assert len(claims) == 1


def test_not_this_one_releases_the_claim(monkeypatch):
    w, bill = _check_world(monkeypatch)
    assert _yes(bill) == "ok"
    assert asyncio.run(pc.not_this_one(UID, pc.bill_key(bill))) is True
    assert not [d for d in w.checks.docs if d.get("kind") == "claim"]


def test_an_unanswered_check_changes_no_walk_input(monkeypatch):
    # The read path hands back every bill unchanged apart from the extra suggestion key,
    # and nothing joins the occurrence dates or the paid list, so every walk, shortfall,
    # move and the payday plan (all built from kept bills) read the same list as before.
    w, bill = _check_world(monkeypatch)
    other = _bill("OTHER", 12.0)
    occ: list = []
    before = [dict(bill), dict(other)]
    kept, paid = asyncio.run(pc.apply_payment_check(UID, [dict(b) for b in before], occ))
    assert paid == [] and occ == []
    assert [{k: v for k, v in b.items() if k != "payment_suggestion"} for b in kept] == before
