"""G525: get_debt_position carries stored card statement facts per card.
Credit limit, statement balance, due date and the minimum come from stored data
only; an unknown limit or minimum is null and flagged, never estimated. No database."""
import asyncio
from datetime import date, timedelta

import app.db.collections as dbc
import app.services.card_statements as card_statements
import app.services.penny_tools as penny_tools
from app.core import timeutil
from app.services.mcp_mask import mask_output


class _Cur:
    def __init__(self, docs): self.docs = docs
    def __aiter__(self):
        async def gen():
            for d in self.docs:
                yield d
        return gen()


class _Col:
    def __init__(self, docs): self.docs = docs
    def find(self, *_a, **_k): return _Cur(self.docs)


TODAY = date(2026, 12, 9)
DUE = (TODAY + timedelta(days=9)).isoformat()


def _world(monkeypatch, *, account, terms=None, bill=None):
    plan = {"status": "ok", "totals": {}, "cards": [{
        "account_id": "card1", "name": "Example Card", "debt": 680.0, "movement": {}, "rate_schedule": [],
    }]}

    async def cached(uid):
        return plan

    async def bills(uid, **kw):
        return {"card1": bill} if bill else {}
    monkeypatch.setattr(penny_tools, "get_debt_plan_cached", cached)
    monkeypatch.setattr(dbc, "accounts_col", _Col([{"_id": "card1", **account}]))
    monkeypatch.setattr(penny_tools, "card_terms_col", _Col([{"account_id": "card1", **(terms or {})}]))
    monkeypatch.setattr(card_statements, "load_statement_bills", bills)
    monkeypatch.setattr(timeutil, "user_today", lambda *a, **k: TODAY)


def _run():
    return asyncio.run(penny_tools._exec_get_debt_position("u"))["cards"][0]["statement"]


BILL = {"statement_close": "2026-12-01", "payment_due": DUE, "estimated_bill": 390.0}
DATES = {"statement_close_day": 1, "payment_due_day": 18}


def test_card_with_a_limit_reports_limit_and_utilisation(monkeypatch):
    _world(monkeypatch, account={"credit_limit": 2000.0, "balance": -680.0}, terms=DATES, bill=BILL)
    st = _run()
    assert st["limit_known"] is True and st["credit_limit"]["raw"] == 2000.0
    assert st["utilisation_pct"] == 34.0
    assert st["statement_balance"]["raw"] == 390.0
    assert "estimated" in st["statement_balance_basis"]
    assert "hedge" in st


def test_card_with_no_limit_returns_null_and_invents_none(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms=DATES, bill=BILL)
    st = _run()
    assert st["credit_limit"] is None and st["utilisation_pct"] is None
    assert st["limit_known"] is False and "never guess" in st["limit_note"]
    _world(monkeypatch, account={"credit_limit": 0, "balance": -680.0})
    assert _run()["credit_limit"] is None


def test_unknown_minimum_is_null_and_flagged(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms={**DATES, "payment_method": "fixed",
           "fixed_payment_amount": 100.0, "min_payment_note": "about 2% of the balance"}, bill=BILL)
    st = _run()
    assert st["minimum_payment"] is None and st["minimum_known"] is False
    assert "never estimate" in st["minimum_note"]
    assert "100" not in str(st["minimum_payment"])


def test_recorded_minimum_is_known(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms={**DATES, "minimum_payment": 24.0}, bill=BILL)
    st = _run()
    assert st["minimum_known"] is True and st["minimum_payment"]["raw"] == 24.0
    assert st["minimum_source"] == "card_terms" and "minimum_note" not in st
    _world(monkeypatch, account={"balance": -680.0, "minimum_payment": 25.0}, bill=BILL)
    assert _run()["minimum_source"] == "issuer"


def test_statement_due_date_has_iso_weekday_and_days_away(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms=DATES, bill=BILL)
    due = _run()["payment_due"]
    assert due["date"] == DUE and due["days_away"] == 9
    assert due["weekday"] == date.fromisoformat(DUE).strftime("%A")


def test_user_entered_statement_is_labelled(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms=DATES, bill={**BILL, "user_entered": True})
    assert _run()["statement_balance_basis"] == "entered by the user"


def test_no_statement_dates_leaves_nulls(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0})
    st = _run()
    assert st["statement_balance"] is None and st["payment_due"] is None and st["statement_close"] is None


def test_mcp_mask_keeps_card_statement_facts_and_no_identifiers(monkeypatch):
    _world(monkeypatch, account={"credit_limit": 2000.0, "balance": -680.0}, terms=DATES, bill=BILL)
    raw = asyncio.run(penny_tools._exec_get_debt_position("u"))
    raw["cards"][0]["statement"]["sort_code"] = "00-00-00"
    masked = mask_output("get_debt_position", raw)
    st = masked["cards"][0]["statement"]
    assert "sort_code" not in st
    for k in ("credit_limit", "utilisation_pct", "statement_balance", "payment_due", "minimum_known"):
        assert k in st
    assert st["payment_due"]["date"] == DUE


def test_failed_statement_read_is_flagged_not_silent(monkeypatch):
    _world(monkeypatch, account={"balance": -680.0}, terms=DATES, bill=BILL)

    async def boom(uid, **kw):
        raise RuntimeError("x")
    monkeypatch.setattr(card_statements, "load_statement_bills", boom)
    st = _run()
    assert st["statement_balance"] is None and "never guess" in st["statement_unavailable"]
