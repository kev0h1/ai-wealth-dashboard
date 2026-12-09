"""G528: spend by weekday, transfer review, Grow ladder, receipts and the security_and_data explain topic."""
import asyncio
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.routers.accounts as accounts_module
import app.routers.analytics as analytics_module
import app.routers.grow as grow_module
import app.routers.mcp as mcp_module
import app.services.categories as categories_module
import app.services.spend_verdict as spend_verdict_module
from app.services import penny_app_reads as reads
from app.services.penny_tools import TOOL_SCHEMAS, execute_tool
from app.services.spend_verdict import bucket_transactions

UID = "g528-user"
ROOT = Path(__file__).resolve().parents[2]


def _t(d, amount, category="Groceries", debit=True, own_move=False):
    return {"date": d, "category": category, "amount": amount, "debit": debit, "description": "x",
            "merchant_name": "", "merchant_key": "", "id": f"{d}-{amount}-{category}", "account_id": "a1",
            "own_move": own_move, "card_repayment": False}


TXNS = [
    _t(date(2026, 11, 2), 10.10),                 # Monday
    _t(date(2026, 11, 9), 5.05),                  # Monday
    _t(date(2026, 11, 6), 40.00, "Eating Out"),   # Friday
    _t(date(2026, 11, 7), 20.25, "Eating Out"),   # Saturday
    _t(date(2026, 11, 7), 5.00, "Eating Out", debit=False),  # Saturday refund
    _t(date(2026, 11, 3), 500.00, "Salary", debit=False),    # income, excluded
    _t(date(2026, 11, 4), 99.00, "Groceries", own_move=True),  # own move, excluded
]


def _world(monkeypatch):
    async def fake_load(uid, start, end):
        return TXNS

    async def fake_kinds(uid):
        return {"Salary": "income"}

    async def fake_verdict(uid, offset=0):
        return {"period": {"start": "2026-11-02", "end": "2026-11-15"}}

    monkeypatch.setattr(spend_verdict_module, "_load_period_txns", fake_load)
    monkeypatch.setattr(categories_module, "get_category_kinds", fake_kinds)
    monkeypatch.setattr(spend_verdict_module, "compute_spend_verdict", fake_verdict)
    monkeypatch.setattr(reads.timeutil, "user_today", lambda: date(2026, 11, 12))


def test_weekday_totals_reconcile_with_the_spend_definition(monkeypatch):
    _world(monkeypatch)
    res = asyncio.run(execute_tool(UID, "get_spend_by_weekday", {}))
    assert res["period"]["kind"] == "pay_period" and "2 Nov" in res["period"]["label"]
    by = {r["weekday"]: r for r in res["weekdays"]}
    assert by["Monday"]["spent"]["raw"] == 15.15 and by["Monday"]["payments_count"] == 2
    assert by["Saturday"]["spent"]["raw"] == 15.25  # refund netted
    assert by["Friday"]["spent"]["raw"] == 40.0
    # the period is clamped to today (12 Nov): two Mondays, Tuesday 3,10 etc.
    assert by["Monday"]["days_in_period"] == 2
    assert res["highest_by_total"] == "Friday"
    cat_agg, _, _ = bucket_transactions(TXNS, {"Salary": "income"})
    engine_total = sum(r["spent"] for r in cat_agg.values())
    assert sum(r["spent"]["raw"] for r in res["weekdays"]) == pytest.approx(engine_total, abs=0.01)
    assert res["total"]["raw"] == pytest.approx(engine_total, abs=0.01)
    assert res["payments_count"] == sum(len(r["debit_txns"]) for r in cat_agg.values())


def test_weekday_months_window_is_labelled(monkeypatch):
    _world(monkeypatch)
    res = asyncio.run(execute_tool(UID, "get_spend_by_weekday", {"months": 3}))
    assert res["period"]["kind"] == "rolling_months" and res["period"]["months"] == 3


def test_weekday_failure_is_a_designed_error(monkeypatch):
    _world(monkeypatch)

    async def boom(uid, start, end):
        raise RuntimeError("secret")
    monkeypatch.setattr(spend_verdict_module, "_load_period_txns", boom)
    assert asyncio.run(execute_tool(UID, "get_spend_by_weekday", {})) == {"error": "weekday spend lookup failed"}


def test_transfer_review_lists_only_the_sheets_candidates(monkeypatch):
    state = {
        "pairs": [{
            "pair_key": "k", "date_diff_days": 0,
            "credit": {"id": "c1", "account_id": "a2", "date": "2026-11-05", "amount": 250.0, "description": "FROM CURRENT", "merchant_name": None},
            "debit": {"id": "d1", "account_id": "a1", "date": "2026-11-05", "amount": 250.0, "description": "TO SAVINGS", "merchant_name": None},
            "series": {"count": 3}, "ai_reason": "The wording differs, so I could not be sure.",
        }],
        "separate_items": [],
        "flagged": [{"_id": "f1", "merchant_name": "J Smith", "description": "J SMITH", "amount": 100.0, "date": "2026-11-01",
                     "currency": "GBP", "account_id": "a1", "transaction_type": "debit", "_series_key": "s1",
                     "_effective_category": "Shopping", "_evidence": {"kind": "name"}}],
    }

    async def fake_state(uid):
        return state

    async def fake_accounts(user):
        return [SimpleNamespace(id="a1", name="Current"), SimpleNamespace(id="a2", name="Savings")]

    monkeypatch.setattr(analytics_module, "get_review_state", fake_state)
    monkeypatch.setattr(accounts_module, "get_accounts", fake_accounts)
    res = asyncio.run(execute_tool(UID, "get_transfer_review", {}))
    assert res["waiting_count"] == 2
    pair = res["possible_same_transfers"][0]
    assert pair["from_account"] == "Current" and pair["to_account"] == "Savings" and pair["occurrences"] == 3
    assert pair["reason"] == "The wording differs, so I could not be sure."
    own = res["own_transfers_in_spending"][0]
    assert own["filed_as"] == "Shopping" and "matches yours" in own["reason"]
    assert "Review transfers" in res["where"] and "cannot confirm" in res["note"]


def test_transfer_review_empty(monkeypatch):
    async def fake_state(uid):
        return {"pairs": [], "separate_items": [], "flagged": []}

    async def fake_accounts(user):
        return []
    monkeypatch.setattr(analytics_module, "get_review_state", fake_state)
    monkeypatch.setattr(accounts_module, "get_accounts", fake_accounts)
    res = asyncio.run(execute_tool(UID, "get_transfer_review", {}))
    assert res["waiting_count"] == 0 and res["note"].startswith("Nothing is waiting")


def _ladder(monkeypatch, short=False):
    async def fake_grow(user):
        return {
            "ladder": [
                {"key": "essentials", "title": "Essentials", "state": "done", "detail": "Covered", "options": ["x"]},
                {"key": "starter_buffer", "title": "Starter buffer", "state": "active", "detail": "Building", "options": ["y"]},
                {"key": "full_fund", "title": "Full emergency fund", "state": "locked", "detail": "Later", "options": []},
            ],
            "period_gate": {"short": short, "to_cover": 42.5 if short else 0.0, "period_end": "2026-11-29"},
        }
    monkeypatch.setattr(grow_module, "grow_view", fake_grow)


def test_grow_ladder_states_come_from_the_grow_source(monkeypatch):
    _ladder(monkeypatch, short=True)
    res = asyncio.run(execute_tool(UID, "get_grow_ladder", {}))
    assert [(r["key"], r["state"]) for r in res["rungs"]] == [
        ("essentials", "done"), ("starter_buffer", "active"), ("full_fund", "locked")]
    assert res["active_rung"] == "Starter buffer"
    assert "options" not in res["rungs"][0]
    assert res["period_gate"]["short"] is True and res["period_gate"]["to_cover"]["formatted"] == "£42.50"


def test_grow_ladder_failure(monkeypatch):
    async def boom(user):
        raise RuntimeError("secret")
    monkeypatch.setattr(grow_module, "grow_view", boom)
    assert asyncio.run(execute_tool(UID, "get_grow_ladder", {})) == {"error": "grow ladder lookup failed"}


DOCS = [
    {"shop": "Tesco", "purchased_at": "2026-11-07", "currency": "GBP", "total": 9.5, "item_count": 2,
     "items": [{"name": "Ariel washing powder", "qty": 1, "line_price": 6.0, "category": "Household"},
               {"name": "Milk", "qty": 2, "line_price": 3.5, "category": "Dairy"}]},
    {"shop": "Aldi", "purchased_at": "2026-10-01", "currency": "GBP", "total": 4.0, "item_count": 1,
     "items": [{"name": "Bread", "qty": 1, "line_price": 4.0, "category": "Bakery"}]},
]


def test_receipts_return_stored_line_items_and_filters():
    res = reads.build_receipts(list(reversed(DOCS)))  # order of input must not matter
    assert res["count"] == 2
    tesco = res["receipts"][0]
    assert tesco["weekday"] == "Saturday" and tesco["total"]["formatted"] == "£9.50"
    assert tesco["items"][0]["name"] == "Ariel washing powder"
    assert reads.build_receipts(DOCS, item="powder")["count"] == 1
    assert reads.build_receipts(DOCS, shop="aldi")["receipts"][0]["shop"] == "Aldi"
    assert reads.build_receipts(DOCS, date_from="2026-11-01")["count"] == 1
    none = reads.build_receipts(DOCS, item="nothing like this")
    assert none["count"] == 0 and none["note"].startswith("No scanned receipt matches")
    assert "not linked to bank transactions" in none["note"]


def test_receipts_executor_is_user_scoped(monkeypatch):
    import app.db.collections as colls
    seen = {}

    class _Cur:
        def sort(self, *a):
            return self

        async def to_list(self, n):
            return DOCS

    class _Col:
        def find(self, q):
            seen["q"] = q
            return _Cur()
    monkeypatch.setattr(colls, "shopping_baskets_col", _Col())
    res = asyncio.run(execute_tool(UID, "get_receipts", {"limit": 1}))
    assert seen["q"] == {"user_id": UID} and res["count"] == 1


def test_explainer_text_is_traceable_to_the_policies():
    from app.services.penny_tools import _exec_explain
    res = asyncio.run(_exec_explain("security_and_data"))
    assert res["text"] == reads.SECURITY_DATA_COPY
    files = {n: (ROOT / n).read_text(encoding="utf-8") for n in ("PRIVACY.md", "SECURITY.md")}
    for source, _section, sentence in reads.SECURITY_DATA_SOURCES:
        assert sentence in files[source], (source, sentence)
    sources = {s for _, _, s in reads.SECURITY_DATA_SOURCES}
    quoted = re.findall(r'"([^"]+)"', reads.SECURITY_DATA_COPY)
    assert quoted
    for q in quoted:
        assert q in sources, q
    # no improvised assurance words outside the quoted policy sentences
    prose = re.sub(r'"[^"]+"', "", reads.SECURITY_DATA_COPY).lower()
    for word in ("guaranteed", "100%", "completely safe", "unhackable", "never be"):
        assert word not in prose


def test_mcp_decisions_are_enforced():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert set(reads.NEW_SCHEMAS[i]["function"]["name"] for i in range(4)) <= names
    for tool in reads.MCP_EXCLUDED:
        assert tool in mcp_module._EXCLUDED_TOOLS and tool not in mcp_module.TOOL_SCOPES
        assert tool not in {t["function"]["name"] for t in mcp_module.MCP_TOOLS}
    for tool, scope in reads.MCP_SCOPES.items():
        assert mcp_module.TOOL_SCOPES[tool] == scope
        assert tool in {t["function"]["name"] for t in mcp_module.MCP_TOOLS}
