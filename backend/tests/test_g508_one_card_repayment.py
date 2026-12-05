"""G508: one card repayment is never deducted twice.

Per card and period the repayment that counts is the first that exists: plan,
statement bill, planned one-off attributed to the card, learned prediction.
Synthetic data in the shape Kevin saw on production (2026-12-05): a one-off
"Amex pay off", a statement bill for the BA-style card, and a learned
"American Express 32000" series with no card link. The same pipeline order as
`_build_cashflow_response` is composed here from the real functions.
"""
from datetime import date

from app.services import card_repayment_plans as crp
from app.services.card_attribution import (
    attribute_card_bills,
    replace_learned_by_oneoffs,
    resolve_card,
)
from app.services.card_statements import apply_statement_bills

TODAY = date(2026, 12, 5)
END = date(2026, 12, 31)

BA = {"_id": "ba", "name": "British Airways American Express C", "provider": "amex",
      "type": "credit_card", "subtype": "CREDIT_CARD", "balance": -2845.39}
CORP = {"_id": "corp", "name": "Corporate Amex", "provider": "amex",
        "type": "credit_card", "subtype": "CREDIT_CARD", "balance": -708.93}
PAYER = {"_id": "cash", "name": "Everyday", "provider": "barclays", "type": "bank",
         "subtype": "TRANSACTION", "balance": 1000, "include_in_safe_to_spend": True}
ACCOUNTS = {"ba": BA, "corp": CORP, "cash": PAYER}


def _statement(card="ba", due="2026-12-09", remaining=2845.39):
    return {"statement_close": "2026-11-15", "statement_start": "2026-10-16", "payment_due": due,
            "next_payment_due": "2027-01-09", "payment_remaining": remaining,
            "payment_account_id": "cash", "payment_method": "full", "status": "estimated"}


def _oneoff(name="Amex pay off", amount=708.93, day="2026-12-09", **extra):
    return {"name": name, "amount": amount, "expected_date": day, "account_id": "cash", "category": "Planned",
            "kind": "expense", "planned": True, "planned_id": "p1", **extra}


def _learned(name="American Express 32000", amount=2280.33, day="2026-12-11", **extra):
    return {"name": name, "amount": amount, "expected_date": day, "account_id": "cash",
            "category": "Transfer", "kind": "movement", **extra}


def _pipeline(bills, statements=None, plans=()):
    """The order `_build_cashflow_response` applies the replacement rules."""
    bills = attribute_card_bills(bills, [BA, CORP])
    if statements:
        bills, _ = apply_statement_bills(bills, statements, ACCOUNTS, TODAY, END)
    if plans:
        bills, _ = crp.replace_planned_card_bills(bills, set(plans), statements or None)
    bills, _ = replace_learned_by_oneoffs(bills)
    return bills


def _total(bills):
    return round(sum(b["amount"] for b in bills), 2)


def test_name_resolution_unique_ambiguous_and_distinguishing_word():
    only_ba = [BA]
    assert resolve_card("American Express 32000", only_ba)[:2] == ("ba", "unique")
    cid, status, ids = resolve_card("Amex pay off", [BA, CORP])
    assert (cid, status, sorted(ids)) == (None, "ambiguous", ["ba", "corp"])
    assert resolve_card("Corporate Amex pay off", [BA, CORP])[:2] == ("corp", "unique")
    assert resolve_card("Tesco", [BA, CORP])[1] == "none"


def test_a_card_owing_less_than_the_payment_is_not_a_candidate():
    # 2,280.33 cannot repay a card that owes 708.93, so the series is BA's.
    assert resolve_card("American Express 32000", [BA, CORP], amount=2280.33)[:2] == ("ba", "unique")


def test_production_shape_counts_the_ba_repayment_once():
    bills = [_oneoff(), _learned()]
    out = _pipeline(bills, {"ba": _statement()})
    amounts = sorted(b["amount"] for b in out)
    # The statement bill (2,845.39) is the only BA repayment; the 32000 series is replaced.
    assert 2280.33 not in amounts
    assert amounts.count(2845.39) == 1
    # The ambiguous "Amex pay off" one-off is left alone (counted once as its own row).
    assert amounts.count(708.93) == 1
    assert _total(out) == round(2845.39 + 708.93, 2)
    one_off = next(b for b in out if b.get("planned"))
    assert one_off["card_attribution"] == "ambiguous" and sorted(one_off["card_candidates"]) == ["ba", "corp"]


def test_two_amex_cards_with_nothing_distinguishing_replaces_nothing():
    # Both cards could owe 2,280.33 here, so the series stays and is flagged.
    rich_corp = {**CORP, "balance": -3000}
    bills = attribute_card_bills([_learned()], [BA, rich_corp])
    assert bills[0].get("card_dest_account_id") is None
    assert bills[0]["card_attribution"] == "ambiguous"
    applied, _ = apply_statement_bills(bills, {"ba": _statement()}, ACCOUNTS, TODAY, END)
    assert any(b["name"] == "American Express 32000" for b in applied)


def test_one_off_attributed_to_a_card_replaces_its_learned_series_in_the_same_cycle():
    solo = attribute_card_bills([_oneoff("Corporate Amex pay off"), _learned(amount=300.0)], [CORP])
    kept, dropped = replace_learned_by_oneoffs(solo)
    assert [b["name"] for b in dropped] == ["American Express 32000"]
    assert [b["name"] for b in kept] == ["Corporate Amex pay off"]


def test_one_off_far_from_the_learned_series_is_a_different_cycle():
    solo = attribute_card_bills([_oneoff("Corporate Amex pay off", day="2026-12-09"),
                                 _learned(amount=300.0, day="2027-01-20")], [CORP])
    kept, dropped = replace_learned_by_oneoffs(solo)
    assert dropped == [] and len(kept) == 2


def test_statement_bill_replaces_an_attributed_one_off_in_its_cycle():
    bills = [_oneoff("British Airways Amex repayment", amount=500.0)]
    out = _pipeline(bills, {"ba": _statement()})
    assert [b["amount"] for b in out] == [2845.39]


def test_plan_over_statement_over_one_off_over_learned_counts_one_row():
    bills = [_oneoff("British Airways Amex repayment", amount=500.0), _learned(name="American Express 32000")]
    bills = attribute_card_bills(bills, [BA])
    stmt = {"ba": _statement()}
    after_statement, _ = apply_statement_bills(bills, stmt, ACCOUNTS, TODAY, END)
    assert [b["amount"] for b in after_statement] == [2845.39]
    # The plan then replaces the statement bill, the one-off and the learned series: nothing double counts.
    kept, dropped = crp.replace_planned_card_bills(bills + after_statement, {"ba"}, stmt)
    assert kept == []
    assert len(dropped) == len(bills + after_statement)


def test_plan_drops_an_attributed_one_off_but_not_an_unattributed_one():
    attributed = {**_oneoff(), "card_dest_account_id": "ba"}
    plain = _oneoff("Dentist")
    kept, dropped = crp.replace_planned_card_bills([attributed, plain], {"ba"})
    assert kept == [plain] and dropped == [attributed]


def test_unknown_amount_statement_keeps_the_one_off_not_a_second_provisional_row():
    stmt = {"ba": {**_statement(), "status": "amount_unknown", "payment_remaining": None}}
    bills = attribute_card_bills([_oneoff("British Airways Amex repayment", amount=500.0), _learned()], [BA])
    applied, _ = apply_statement_bills(bills, stmt, ACCOUNTS, TODAY, END)
    assert [b["amount"] for b in applied] == [500.0]


def test_an_issuer_name_alone_is_not_a_card_payment():
    nat_card = {"_id": "nat", "name": "NatWest Credit Card", "provider": "natwest", "type": "credit_card",
                "subtype": "CREDIT_CARD", "balance": -900}
    mortgage = _oneoff("NatWest mortgage payment", amount=700.0)
    savings = _learned(name="NatWest Savings", amount=200.0)
    payoff = _oneoff("NatWest card pay off", amount=300.0)
    series = _learned(name="NatWest card 12345", amount=250.0)
    out = attribute_card_bills([mortgage, savings, payoff, series], [nat_card])
    assert out[0].get("card_dest_account_id") is None
    assert out[1].get("card_dest_account_id") is None and not out[1].get("is_card_repayment")
    assert out[2]["card_dest_account_id"] == "nat"
    assert out[3]["card_dest_account_id"] == "nat" and out[3]["is_card_repayment"] is True


NAT = {"_id": "nat", "name": "NatWest Credit Card", "provider": "natwest", "type": "credit_card",
       "subtype": "CREDIT_CARD", "balance": -900}

ADVERSARIAL = ["NatWest loan clear", "NatWest overdraft clear", "NatWest mortgage clear",
               "Mortgage pay off NatWest", "Clear NatWest car loan", "Amex mortgage repay",
               "NatWest ISA clear", "NatWest rent repay", "Barclaycard HP clear"]


def test_non_card_debt_words_are_never_attributed():
    for name in ADVERSARIAL:
        out = attribute_card_bills([_oneoff(name, amount=300.0)], [NAT, BA, {**CORP, "provider": "barclaycard"}])
        assert out[0].get("card_dest_account_id") is None, name


def test_bare_current_account_issuer_is_not_a_card_but_a_card_term_is():
    for name in ("NatWest", "NatWest pay off", "NatWest clear"):
        assert attribute_card_bills([_learned(name=name, amount=200.0)], [NAT])[0].get("card_dest_account_id") is None
        assert attribute_card_bills([_oneoff(name, amount=200.0)], [NAT])[0].get("card_dest_account_id") is None
    assert attribute_card_bills([_oneoff("NatWest card pay off", amount=200.0)], [NAT])[0]["card_dest_account_id"] == "nat"
    # Kevin's production name still resolves, because American Express only issues cards.
    assert attribute_card_bills([_learned()], [BA, CORP])[0]["card_dest_account_id"] == "ba"


def test_a_300_loan_one_off_survives_a_natwest_statement_bill():
    loan = _oneoff("NatWest loan clear", amount=300.0, day="2026-12-09")
    bills = attribute_card_bills([loan], [NAT])
    stmt = {"nat": {**_statement(), "payment_remaining": 450.0}}
    accounts = {**ACCOUNTS, "nat": NAT}
    applied, _ = apply_statement_bills(bills, stmt, accounts, TODAY, END)
    assert sorted(b["amount"] for b in applied) == [300.0, 450.0]


def test_planned_create_stores_only_the_callers_own_card(monkeypatch):
    import asyncio

    import pytest
    from fastapi import HTTPException

    import app.routers.planned as planned

    class Cur:
        def __init__(self, docs): self.docs = docs
        async def to_list(self, _): return self.docs

    class Accts:
        def find(self, q): return Cur([d for d in [BA] if q.get("user_id") == "me"])
        async def find_one(self, *a, **k): return {"_id": "cash"}

    class Planned:
        docs = []
        async def insert_one(self, doc):
            self.docs.append(doc)
            return type("R", (), {"inserted_id": "x"})()

    async def snap(uid): return {"status": "ok", "safe_to_spend": 1, "state": "ok"}
    async def inval(uid): return None
    import app.routers.analytics as analytics
    monkeypatch.setattr(planned, "accounts_col", Accts())
    monkeypatch.setattr(planned, "planned_expenses_col", Planned())
    monkeypatch.setattr(analytics, "get_cached_safe_to_spend", snap)
    monkeypatch.setattr(planned.response_cache, "ainvalidate", inval)
    monkeypatch.setattr(planned.timeutil, "user_today", lambda *_: TODAY)
    body = {"name": "Card", "amount": 100, "date": "2026-12-20"}

    res = asyncio.run(planned.create_planned_expense({**body, "card_dest_account_id": "ba"}, {"email": "me"}))
    assert res["planned"]["card_dest_account_id"] == "ba"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(planned.create_planned_expense({**body, "card_dest_account_id": "ba"}, {"email": "someone-else"}))
    assert exc.value.status_code == 404


def test_post_planned_uses_the_same_guards(monkeypatch):
    import asyncio

    import app.routers.analytics as analytics
    import app.routers.planned as planned

    nat_ba = [NAT, BA]

    class Cur:
        async def to_list(self, _): return nat_ba

    class Accts:
        def find(self, q): return Cur()
        async def find_one(self, *a, **k): return {"_id": "cash"}

    class Planned:
        docs = []
        async def insert_one(self, doc):
            self.docs.append(doc)
            return type("R", (), {"inserted_id": "x"})()

    async def snap(uid): return {"status": "ok", "safe_to_spend": 1, "state": "ok"}
    async def inval(uid): return None
    monkeypatch.setattr(planned, "accounts_col", Accts())
    monkeypatch.setattr(planned, "planned_expenses_col", Planned())
    monkeypatch.setattr(analytics, "get_cached_safe_to_spend", snap)
    monkeypatch.setattr(planned.response_cache, "ainvalidate", inval)
    monkeypatch.setattr(planned.timeutil, "user_today", lambda *_: TODAY)
    for name, expect in [("NatWest loan clear", None), ("Amex mortgage repay", None), ("Amex repay mum", None),
                         ("NatWest credit union repay", None), ("NatWest card pay off", "nat"),
                         ("American Express pay off", "ba")]:
        res = asyncio.run(planned.create_planned_expense({"name": name, "amount": 300, "date": "2026-12-20"}, {"email": "me"}))
        assert res["planned"]["card_dest_account_id"] == expect, name
