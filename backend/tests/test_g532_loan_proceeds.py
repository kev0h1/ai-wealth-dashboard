"""G532: a confirmed loan drawdown credit is Loan proceeds, not Income."""
from datetime import date

from app.services import money_shape
from app.services.categories import BUILTIN_CATEGORY_KINDS, LOAN_PROCEEDS_CATEGORY, MOVEMENT
from app.services.categorisation import (
    classify_ft, loan_drawdown_evidence, rule_categorise_directed,
)
from app.services.spend_verdict import bucket_transactions, build_financing_rows, build_income_rows
from app.services.spending import MOVED, classify_flow

KINDS = dict(BUILTIN_CATEGORY_KINDS)
IDENT = {"name_tokens": ["kevin", "maingi"], "own_keys": {}, "own_ids": set(), "loan_lenders": frozenset()}


def test_builtin_is_movement_and_not_transfer():
    assert LOAN_PROCEEDS_CATEGORY == "Loan proceeds"
    assert BUILTIN_CATEGORY_KINDS["Loan proceeds"] == MOVEMENT
    assert LOAN_PROCEEDS_CATEGORY != "Transfer"


def test_reported_drawdown_form_qualifies_on_every_path():
    assert rule_categorise_directed("", "BARCLAYLOAN FT", is_credit=True) == "Loan proceeds"
    assert rule_categorise_directed("BARCLAYLOAN", "29NOV BARCLAYLOAN FT", is_credit=True) == "Loan proceeds"
    assert classify_ft("BARCLAYLOAN FT", 25000.0, IDENT) == "Loan proceeds"
    # structural replay with no profile name still files it the same way
    assert classify_ft("BARCLAYLOAN FT", 25000.0, {**IDENT, "name_tokens": []}) == "Loan proceeds"


def test_non_qualifying_credits_stay_as_before():
    # FT alone, a plain Income FT, a broad lender name and a large credit alone
    assert classify_ft("J SMITH FT", 25000.0, IDENT) == "Income"
    assert loan_drawdown_evidence("", "SOME PAYER FT", is_credit=True) is None
    assert rule_categorise_directed("", "BARCLAYS BANK PLC", is_credit=True) != "Loan proceeds"
    assert rule_categorise_directed("", "BARCLAYS LOAN PAYMENT", is_credit=True) != "Loan proceeds"
    assert rule_categorise_directed("", "ACME LTD SALARY 25000", is_credit=True) != "Loan proceeds"
    assert classify_ft("KEVIN MAINGI FT", 25000.0, IDENT) == "Income"


def test_debits_and_lender_refunds_are_unaffected():
    assert rule_categorise_directed("", "BARCLAYLOAN FT", is_credit=False) != "Loan proceeds"
    assert classify_ft("BARCLAYLOAN FT", -200.0, IDENT) == "Other"
    for text in ("BARCLAYLOAN REFUND FT", "BARCLAYLOAN REVERSAL", "BARCLAYLOAN INTEREST REBATE", "BARCLAYLOAN INSTALMENT RETURNED"):
        assert loan_drawdown_evidence("", text, is_credit=True) is None, text


def test_linked_loan_needs_lender_word_and_loan_word():
    lenders = frozenset({"zopa"})
    assert loan_drawdown_evidence("", "ZOPA LOAN 12345", is_credit=True, loan_lenders=lenders) == "linked_loan"
    assert rule_categorise_directed("", "ZOPA LOAN 12345", is_credit=True, identity={"loan_lenders": lenders}) == "Loan proceeds"
    assert loan_drawdown_evidence("", "ZOPA PAYMENT", is_credit=True, loan_lenders=lenders) is None  # no loan word
    assert loan_drawdown_evidence("", "ACME LOAN", is_credit=True, loan_lenders=lenders) is None  # not the lender
    assert loan_drawdown_evidence("", "ZOPA LOAN 12345", is_credit=True, loan_lenders=frozenset()) is None  # no linked loan
    assert loan_drawdown_evidence("", "ZOPA LOAN REFUND", is_credit=True, loan_lenders=lenders) is None


def test_flow_is_financing_not_income_not_own_account():
    f = classify_flow(KINDS, "Loan proceeds", is_debit=False)
    assert (f.kind, f.reason) == (MOVED, "loan_proceeds")
    assert f.signed(25000) == 0.0
    assert classify_flow(KINDS, "Transfer", is_debit=False).reason == "movement"
    # a Debt debit (instalment) still counts as spend
    assert classify_flow(KINDS, "Debt", is_debit=True).reason == "loan_repayment"


def _t(i, cat, amount, debit, d="2026-11-17", acc="a1"):
    return {"id": i, "category": cat, "amount": amount, "debit": debit, "date": date.fromisoformat(d),
            "description": f"row {i}", "merchant_name": "", "merchant_key": "", "account_id": acc}


def test_spend_income_excludes_drawdown_and_shows_source():
    txns = [_t("pay", "Income", 2000.0, False, "2026-11-13"), _t("loan", "Loan proceeds", 25000.0, False),
            _t("inst", "Debt", 200.0, True, "2026-11-18")]
    cat_agg, moved, income_total = bucket_transactions(txns, KINDS)
    assert income_total == 2000.0
    assert sum(r["spent"] for r in cat_agg.values()) == 200.0
    assert [r["id"] for r in build_income_rows(txns, KINDS, date(2026, 11, 1))] == ["pay"]
    rows = build_financing_rows(txns, KINDS)
    assert [(r["id"], r["amount"]) for r in rows] == [("loan", 25000.0)]
    assert rows[0]["description"] == "row loan"


def test_money_shape_take_home_excludes_drawdown():
    txns = [
        {"_id": "pay", "category": "Income", "amount": 2000.0, "is_debit": False, "date": "2026-11-13", "account_id": "a1"},
        {"_id": "loan", "category": "Loan proceeds", "amount": 25000.0, "is_debit": False, "date": "2026-11-17", "account_id": "a1"},
        {"_id": "inst", "category": "Debt", "amount": 200.0, "is_debit": True, "date": "2026-11-18", "account_id": "a1"},
    ]
    out = money_shape.bucket_period(txns, KINDS, set(), date(2026, 11, 1), date(2026, 11, 30))
    assert out["take_home"] == 2000.0
    assert out["moved"] == 0.0


def test_recurring_income_evidence_ignores_drawdown():
    from datetime import datetime
    from app.services.income_evidence import select_income_evidence

    def credit(cat, label, day):
        return {"merchant_name": label, "description": label, "account_id": "a1", "transaction_type": "credit",
                "category": cat, "date": datetime(2026, 10, day), "amount": 25000}

    # the same lender credit twice a month apart is NOT a recurring income candidate
    rows = [credit("Loan proceeds", "BARCLAYLOAN FT", 1), credit("Loan proceeds", "BARCLAYLOAN FT", 29)]
    assert select_income_evidence(rows).credits == []


def test_monthly_cashflow_income_and_surplus_inputs_exclude_drawdown(monkeypatch):
    import asyncio
    from datetime import datetime
    from app.services import cashflow

    now = datetime.now()

    class _Cur:
        def __init__(self, rows): self.rows = rows
        async def to_list(self, _n): return list(self.rows)

    class _Col:
        def __init__(self, rows): self.rows = rows
        def find(self, q, _proj=None):
            return _Cur([r for r in self.rows
                         if r["transaction_type"] == q["transaction_type"]
                         and ("category" not in q or r["category"] == q["category"])])

    rows = [
        {"_id": "p", "transaction_type": "credit", "category": "Income", "amount": 2000.0, "date": now},
        {"_id": "l", "transaction_type": "credit", "category": "Loan proceeds", "amount": 25000.0, "date": now},
        {"_id": "i", "transaction_type": "debit", "category": "Debt", "amount": 200.0, "date": now},
    ]
    monkeypatch.setattr(cashflow, "transactions_col", _Col(rows))
    monkeypatch.setattr(cashflow, "yapily_transactions_col", _Col([]))

    async def kinds(_uid):
        return KINDS

    class _Ctx:
        def is_own_move(self, _id): return False

    async def ctx(*_a, **_k):
        return _Ctx()

    monkeypatch.setattr(cashflow, "get_category_kinds", kinds)
    monkeypatch.setattr(cashflow, "build_spending_context", ctx)
    out = asyncio.run(cashflow.monthly_cashflow("u", datetime(2000, 1, 1)))
    assert out["income"] == 2000.0
    assert "Loan proceeds" not in out["cat"]
    assert out["spending"] == 0.0 and out["debt"] == 200.0


def test_recurring_detection_and_income_filters_drop_drawdown():
    from datetime import datetime
    from app.routers.analytics import _detect_recurring
    from app.services.categories import NOT_INCOME_CREDIT_CATEGORIES

    assert {"Transfer", "Loan proceeds"} <= NOT_INCOME_CREDIT_CATEGORIES
    rows = [{"merchant_name": "BARCLAYLOAN", "description": "BARCLAYLOAN FT", "account_id": "a1",
             "transaction_type": "credit", "category": "Loan proceeds", "date": datetime(2026, m, 1), "amount": 5000.0}
            for m in (8, 9, 10, 11)]
    import datetime as _dt
    assert _detect_recurring(rows, today=_dt.date(2026, 11, 20), is_income=True) == []
    # the same series filed as Income would have been a candidate (the filter is what removes it)
    rows_income = [{**r, "category": "Income"} for r in rows]
    assert _detect_recurring(rows_income, today=_dt.date(2026, 11, 20), is_income=True) != []


def test_bulk_and_statement_paths_pass_identity():
    import inspect
    from app.services import categorisation
    from app.routers import statements
    assert "identity=_p3_identity" in inspect.getsource(categorisation.apply_rules_bulk)
    assert "identity=identity" in inspect.getsource(statements)
