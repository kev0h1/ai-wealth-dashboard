"""G531: card repayment evidence is kept apart from the display category.

Kevin's shape: a Barclays debit "AMERICAN EXPRESS ... DDR" is recognised as a card
repayment; the destination card is identified only if exactly one Amex card fits.
Two cards of one issuer, or a card that is off-feed, leave the destination unassigned.
Evidence never flips a Transfer to Debt by itself, and the Spend credit fallback never
pairs across currencies. Synthetic names and figures, no model call."""
from datetime import datetime, timedelta

import app.services.card_repayment as cr
import app.services.own_account_transfers as oat
from app.services.spending import SpendingContext, card_accounts_from_docs, find_card_repayment_ids, txn_flow

from test_g442_ai_transfer_judgement import KINDS, UID, _arun, _row, mongo_env

D0 = datetime(2026, 10, 1)
BARC = {"_id": "barc", "user_id": UID, "name": "Everyday", "provider": "Barclays", "type": "current", "currency": "GBP"}
AX1 = {"_id": "ax1", "user_id": UID, "name": "Amex Gold", "provider": "amex", "type": "credit_card", "currency": "GBP"}
AX2 = {"_id": "ax2", "user_id": UID, "name": "Amex Platinum", "provider": "amex", "type": "credit_card", "currency": "GBP"}
AXEUR = {"_id": "axe", "user_id": UID, "name": "Amex Euro", "provider": "amex", "type": "credit_card", "currency": "EUR"}
DDR = "AMERICAN EXPRESS 3764 DDR"


def _accts(*a):
    return {x["_id"]: x for x in a}


def _by_issuer(accounts):
    out = {}
    for i, a in accounts.items():
        k = cr.card_issuer_key(a)
        if k:
            out.setdefault(k, []).append(i)
    return out


def _ddr(id_="d1", text=DDR, amount=75.53, **extra):
    return _row(id_, "debit", amount, "barc", D0, text, bank_code="DD", category="Transfer", **extra)


def _evidence(row, *cards):
    accounts = _accts(BARC, *cards)
    return cr.card_repayment_evidence(row, accounts, _by_issuer(accounts))


def test_one_amex_card_is_recognised_and_identified():
    ev = _evidence(_ddr(), AX1)
    assert ev["issuer"] == "american_express" and ev["card_account_id"] == "ax1" and ev["identified"] is True


def test_two_amex_cards_recognised_destination_unassigned():
    ev = _evidence(_ddr(), AX1, AX2)
    assert ev and ev["issuer"] == "american_express" and ev["card_account_id"] is None and ev["identified"] is False


def test_off_feed_card_recognised_destination_unassigned():
    ev = _evidence(_ddr())  # no Amex card on file at all
    assert ev and ev["card_account_id"] is None and ev["source"] == "direct_debit"


def test_printed_tail_identifies_one_of_two_cards():
    ax1 = {**AX1, "account_number": "3764"}
    ev = _evidence(_ddr(text="AMEX 3764"), ax1, AX2)
    assert ev["card_account_id"] == "ax1"


def test_currency_mismatch_does_not_identify_the_card():
    ev = _evidence(_ddr(), AXEUR)  # GBP debit, only card is EUR
    assert ev and ev["card_account_id"] is None
    assert _evidence(_ddr(), AXEUR, AX1)["card_account_id"] == "ax1"


def test_ordinary_transfer_and_non_evidence_rows_have_no_evidence():
    assert _evidence(_ddr(text="TRANSFER TO SAVINGS"), AX1) is None
    assert _evidence(_ddr(text="AMEX LOAN DDR"), AX1) is None
    assert _evidence(_row("p", "debit", 9.0, "barc", D0, "AMERICAN EXPRESS PURCHASE", bank_code="POS"), AX1) is None


def test_card_account_source_is_never_a_repayment():
    row = _row("k", "debit", 20.0, "ax1", D0, DDR, bank_code="DD")
    assert _evidence(row, AX1) is None


def _reconcile(monkeypatch, rows, accounts):
    async def run():
        async with mongo_env(monkeypatch, rows, accounts=accounts) as cols:
            await oat.reconcile_own_account_transfers(UID)
            return {r["_id"]: r async for r in cols["transactions"].find({})}
    return _arun(run())


def test_reconcile_stores_evidence_without_changing_a_transfer_label(monkeypatch):
    docs = _reconcile(monkeypatch, [_ddr()], [BARC, AX1, AX2])
    row = docs["d1"]
    assert row["category"] == "Transfer"  # no bare Transfer to Debt flip
    assert "card_repayment_rule" not in row
    ev = row["card_repayment_evidence"]
    assert ev["issuer"] == "american_express" and ev["card_account_id"] is None and ev["identified"] is False


def test_reconcile_ordinary_transfer_stays_transfer_with_no_evidence(monkeypatch):
    docs = _reconcile(monkeypatch, [_ddr("t1", "TRANSFER TO PAYEE")], [BARC, AX1])
    assert docs["t1"]["category"] == "Transfer" and "card_repayment_evidence" not in docs["t1"]


def test_reconcile_unsets_stale_evidence(monkeypatch):
    stale = {"issuer": "american_express", "card_account_id": None, "identified": False,
             "source": "direct_debit", "version": 1}
    docs = _reconcile(monkeypatch, [_ddr("t1", "NOTHING CARD RELATED", card_repayment_evidence=stale)], [BARC, AX1])
    assert "card_repayment_evidence" not in docs["t1"]


def test_reconcile_one_card_held_files_debt_as_before(monkeypatch):
    docs = _reconcile(monkeypatch, [_ddr("t1", "AMERICAN EXPRESS DDR")], [BARC, AX1])
    assert docs["t1"]["category"] == "Debt" and docs["t1"]["card_repayment_evidence"]["card_account_id"] == "ax1"


# ── Spend ───────────────────────────────────────────────────────────────────

def _debt(id_="d1", amount=75.53, text="AMERICAN EXPRESS DDR", **extra):
    return _row(id_, "debit", amount, "barc", D0, text, category="Debt", **extra)


def _credit(id_, account, days=0, amount=75.53, currency="GBP"):
    return _row(id_, "credit", amount, account, D0 + timedelta(days=days), "PAYMENT RECEIVED", category="Transfer", currency=currency)


def test_spend_counts_recognised_debt_ddr_as_repayment_even_with_two_cards_and_no_credit():
    cards = card_accounts_from_docs([AX1, AX2])
    assert find_card_repayment_ids([_debt(bank_code="DD")], KINDS, cards) == {"d1"}
    assert find_card_repayment_ids([_debt(card_repayment_evidence={"issuer": "american_express"})], KINDS, []) == {"d1"}
    # off-feed (no card accounts at all) is still recognised from the narrative
    assert find_card_repayment_ids([_debt(bank_code="DD")], KINDS, []) == {"d1"}


def test_spend_loan_instalment_without_evidence_still_counts():
    cards = card_accounts_from_docs([AX1])
    row = _debt(text="PERSONAL LOAN INSTALMENT")
    assert find_card_repayment_ids([row], KINDS, cards) == set()
    ctx = SpendingContext.from_docs([row], KINDS, None, cards)
    assert txn_flow(row, ctx).counts_as_spend


def test_spend_credit_fallback_never_pairs_across_currencies():
    cards = card_accounts_from_docs([AXEUR])
    docs = [_debt(text="PAYMENT"), _credit("c1", "axe", 1, currency="EUR")]
    assert find_card_repayment_ids(docs, KINDS, cards) == set()
    same = [_debt(text="PAYMENT"), _credit("c1", "axe", 1, currency="GBP")]
    assert find_card_repayment_ids(same, KINDS, cards) == {"d1"}


def test_spend_credit_fallback_skips_ties_between_cards():
    cards = card_accounts_from_docs([AX1, AX2])
    tie = [_debt(text="PAYMENT"), _credit("c1", "ax1", 1), _credit("c2", "ax2", 1)]
    assert find_card_repayment_ids(tie, KINDS, cards) == set()
    nearer = [_debt(text="PAYMENT"), _credit("c1", "ax1", 1), _credit("c2", "ax2", 3)]
    assert find_card_repayment_ids(nearer, KINDS, cards) == {"d1"}


# ── Card attribution ────────────────────────────────────────────────────────

def test_attribution_ddr_series_resolves_one_card_but_two_cards_stay_ambiguous():
    from app.services.card_attribution import attribute_card_bills

    def bill(**e):
        return {"name": "AMERICAN EXPRESS DDR", "category": "Debt", "amount": 75.53, **e}

    one = attribute_card_bills([bill()], [{**AX1, "balance": -300.0}])
    assert one[0]["card_dest_account_id"] == "ax1"
    two = attribute_card_bills([bill()], [{**AX1, "balance": -300.0}, {**AX2, "balance": -300.0}])
    assert two[0].get("card_dest_account_id") is None and two[0]["card_attribution"] == "ambiguous"
    # a EUR bill does not resolve to a GBP-only card set
    eur = attribute_card_bills([bill(currency="EUR")], [{**AX1, "balance": -300.0}])
    assert eur[0].get("card_dest_account_id") is None
