"""G519: Penny's upcoming tool filters dates on the server and returns one
expected-pay figure. Synthetic user, payday the 22nd; today is 2026-12-08."""
import asyncio
from datetime import date

from app.services import penny_tools as pt
from app.services.penny_tools import execute_tool

TODAY = date(2026, 12, 8)

BILLS = [
    {"name": "BA Amex", "display_name": "BA Amex", "amount": 300.0, "expected_date": "2026-12-09", "kind": "movement",
     "card_dest_account_name": "BA Amex", "card_dest_account_bank": "Amex"},
    {"name": "Netflix", "amount": 12.0, "expected_date": "2026-12-11", "kind": "bill"},
    {"name": "Rent", "amount": 900.0, "expected_date": "2026-12-22", "kind": "bill"},
    {"name": "Barclaycard", "amount": 120.0, "expected_date": "2026-12-22", "kind": "movement",
     "card_dest_account_name": "Barclaycard", "card_dest_account_bank": "Barclays"},
    {"name": "Gym", "amount": 30.0, "expected_date": "2026-12-28", "kind": "bill"},
]
INCOME = [
    {"name": "Salary", "amount": 5423.82, "expected_date": "2026-12-22"},
    {"name": "Side gig", "amount": 5243.0, "expected_date": "2026-12-29"},
]


def _setup(monkeypatch, payday_income=5423.82):
    async def load_cache(uid):
        return {"recurring_spend": []}

    async def build(cached, uid=None):
        return {"upcoming_bills": BILLS, "upcoming_income": INCOME}

    async def sts(uid):
        return {"status": "ok", "next_payday": "2026-12-22", "payday_income": payday_income}

    async def inputs(uid):
        return {}

    monkeypatch.setattr(pt, "_load_cashflow_cache", load_cache)
    monkeypatch.setattr(pt, "_build_cashflow_response", build)
    monkeypatch.setattr(pt, "compute_safe_to_spend", sts)
    monkeypatch.setattr(pt, "load_activity_inputs", inputs)
    monkeypatch.setattr(pt, "by_account_with_activity", lambda *a, **k: [])
    monkeypatch.setattr(pt.timeutil, "user_today", lambda: TODAY)


def _call(args):
    return asyncio.run(execute_tool("u", "get_upcoming_bills", args))


def _names(r):
    return [b["name"] for b in r["upcoming_bills"]]


def test_card_payments_on_or_after_22nd_excludes_9_dec(monkeypatch):
    _setup(monkeypatch)
    r = _call({"on_or_after": "2026-12-22", "card_payments_only": True})
    assert _names(r) == ["Barclaycard"]


def test_bills_after_22nd_excludes_11_dec(monkeypatch):
    _setup(monkeypatch)
    r = _call({"on_or_after": "2026-12-22"})
    assert _names(r) == ["Rent", "Barclaycard", "Gym"]
    assert r["filter"]["matched_bills"] == 3


def test_date_boundary_inclusive_and_exclusive(monkeypatch):
    _setup(monkeypatch)
    assert "Rent" in _names(_call({"on_or_after": "2026-12-22"}))
    assert "Rent" not in _names(_call({"before": "2026-12-22"}))
    assert _names(_call({"before": "2026-12-22"})) == ["BA Amex", "Netflix"]


def test_relative_to_payday(monkeypatch):
    _setup(monkeypatch)
    assert _names(_call({"relative_to": "payday", "payday_side": "before"})) == ["BA Amex", "Netflix"]
    assert _names(_call({"relative_to": "payday", "payday_side": "on_or_after"})) == ["Rent", "Barclaycard", "Gym"]


def test_items_carry_iso_date_weekday_days_away(monkeypatch):
    _setup(monkeypatch)
    b = _call({})["upcoming_bills"][0]
    assert b["expected_date"] == "2026-12-09"
    assert b["weekday"] == "Wednesday"
    assert b["days_away"] == 1


def test_single_expected_income_figure(monkeypatch):
    _setup(monkeypatch)
    r = _call({})
    ei = r["expected_income"]
    assert ei["amount"]["raw"] == 5423.82
    assert ei["date"] == "2026-12-22" and ei["weekday"] == "Tuesday"
    # same figure when filtered
    assert _call({"on_or_after": "2026-12-22"})["expected_income"] == ei


def test_expected_income_falls_back_to_credits_on_payday(monkeypatch):
    _setup(monkeypatch, payday_income=0)
    assert _call({})["expected_income"]["amount"]["raw"] == 5423.82


def test_bad_date_is_an_error(monkeypatch):
    _setup(monkeypatch)
    assert "error" in _call({"on_or_after": "22nd"})


def test_mcp_mask_still_drops_key_and_leaks_nothing_new(monkeypatch):
    from app.services import mcp_mask
    _setup(monkeypatch)
    r = _call({"on_or_after": "2026-12-22"})
    for b in r["upcoming_bills"]:
        assert "key" in b
    masked = mcp_mask.mask_output("get_upcoming_bills", r)
    assert masked is not None
    assert "expected_income" in str(masked)
    assert '"key"' not in str(masked) and "'key'" not in str(masked)


def _many(monkeypatch, n_bills, n_income=1):
    _setup(monkeypatch)
    bills = [{"name": f"B{i}", "amount": 1.0, "expected_date": "2026-12-23", "kind": "bill"} for i in range(n_bills)]
    income = [{"name": f"I{i}", "amount": 1.0, "expected_date": "2026-12-23"} for i in range(n_income)]

    async def build(cached, uid=None):
        return {"upcoming_bills": bills, "upcoming_income": income}

    monkeypatch.setattr(pt, "_build_cashflow_response", build)


def test_unfiltered_truncation_flag_and_totals(monkeypatch):
    _many(monkeypatch, 11, 12)
    r = _call({})
    assert r["truncated"] is True and r["bills_total"] == 11 and r["income_total"] == 12
    assert len(r["upcoming_bills"]) == 10 and len(r["upcoming_income"]) == 10


def test_filtered_truncation_flag_and_totals(monkeypatch):
    _many(monkeypatch, 31)
    r = _call({"on_or_after": "2026-12-22"})
    assert r["truncated"] is True and r["bills_total"] == 31
    assert len(r["upcoming_bills"]) == 30


def test_exactly_at_cap_is_not_truncated(monkeypatch):
    _many(monkeypatch, 10, 10)
    r = _call({})
    assert r["truncated"] is False and r["bills_total"] == 10
    _many(monkeypatch, 30)
    r = _call({"on_or_after": "2026-12-22"})
    assert r["truncated"] is False and r["bills_total"] == 30


def test_truncation_fields_survive_mcp_mask_without_identifiers(monkeypatch):
    from app.services import mcp_mask
    _many(monkeypatch, 11)
    masked = mcp_mask.mask_output("get_upcoming_bills", _call({}))
    assert masked["truncated"] is True and masked["bills_total"] == 11
