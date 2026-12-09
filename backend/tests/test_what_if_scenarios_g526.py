"""G526: what_if_pay_amount, what_if_bill_change, what_if_instalments (read-only, same engine as G520)."""
import asyncio
import re
from datetime import timedelta

import pytest

import app.routers.mcp as mcp_module
from app.services.penny_tools import TOOL_SCHEMAS, execute_tool
from test_pooled_walk import TODAY, UID, _bill, _bills, _wire

# Fixture (see test_what_if_payday_g520): today 12 Oct 2026, payday day 10 (22 Oct), Salary 2000.
NAMES = ("what_if_pay_amount", "what_if_bill_change", "what_if_instalments")


def run(tool, args, monkeypatch, **kw):
    _wire(monkeypatch, **kw)
    return asyncio.run(execute_tool(UID, tool, args))


def iso(days):
    return (TODAY + timedelta(days=days)).isoformat()


def assert_copy(text):
    assert "—" not in text and "–" not in text
    assert not re.search(r"\bshould\b|\brecommend|\badvise|\binvest", text.lower())
    assert "not promises" in text and "nothing in the app has changed" in text


# 1. pay amount

def test_pay_change_leaves_low_point_but_moves_next_period(monkeypatch):
    res = run("what_if_pay_amount", {"change": -200}, monkeypatch)
    assert "error" not in res
    assert res["if_pay_is"]["raw"] == 1800.0 and res["difference"]["raw"] == -200.0
    assert res["lowest_expected_balance"]["change"]["raw"] == 0
    assert res["balance_expected_on_payday"]["change"]["raw"] == pytest.approx(-200.0)
    nxt = res["next_period_lowest_expected_balance"]
    assert nxt is None or nxt["change"]["raw"] <= 0
    assert res["summary"].startswith("If your pay is")
    assert_copy(res["summary"])
    assert res["hypothetical"] is True and res["changes_nothing"] is True


def test_pay_amount_absolute_equals_change(monkeypatch):
    a = run("what_if_pay_amount", {"amount": 1800}, monkeypatch)
    b = run("what_if_pay_amount", {"change": -200}, monkeypatch)
    assert a["balance_expected_on_payday"] == b["balance_expected_on_payday"]


@pytest.mark.parametrize("args", [{}, {"amount": 1, "change": 1}, {"amount": "x"}, {"amount": -5},
                                  {"amount": float("inf")}, {"amount": 5e9}, {"change": True}])
def test_pay_amount_bad_input_refused(monkeypatch, args):
    res = run("what_if_pay_amount", args, monkeypatch)
    assert set(res) == {"error"} and res["error"]


def test_pay_amount_big_cut_can_flag_short_next_period(monkeypatch):
    res = run("what_if_pay_amount", {"amount": 0}, monkeypatch)
    assert res["balance_expected_on_payday"]["change"]["raw"] == pytest.approx(-2000.0)


# 2. bill change

def test_bill_moved_across_payday(monkeypatch):
    res = run("what_if_bill_change", {"bill": "Rent", "new_date": iso(12)}, monkeypatch)
    assert "error" not in res and res["crosses_payday"] is True
    assert res["bills_crossing_payday"][0]["name"] == "Rent"
    assert res["current"]["side_of_payday"] == "before" and res["if_so_bill"]["side_of_payday"] == "on or after"
    low = res["lowest_expected_balance"]
    assert low["if_so"]["raw"] > low["current_prediction"]["raw"]
    assert res["summary"].startswith("If your Rent")
    assert_copy(res["summary"])


def test_bill_amount_change_lowers_low_point(monkeypatch):
    res = run("what_if_bill_change", {"bill": "gym", "new_amount": 130}, monkeypatch)
    assert res["crosses_payday"] is False
    assert res["lowest_expected_balance"]["change"]["raw"] == pytest.approx(-100.0)


def test_bill_shortfall_reported(monkeypatch):
    res = run("what_if_bill_change", {"bill": "Rent", "new_amount": 5000}, monkeypatch)
    now = {r["account"] for r in res["accounts_short"]["if_so"]}
    assert "Main" in now and "Main" not in {r["account"] for r in res["accounts_short"]["current_prediction"]}
    assert "run short" in res["summary"]


@pytest.mark.parametrize("args", [
    {"bill": "Nonexistent"}, {"bill": "Rent"}, {"bill": ""}, {"bill": "Rent", "new_date": "nope"},
    {"bill": "Rent", "new_date": iso(-1)}, {"bill": "Rent", "new_date": iso(90)},
    {"bill": "Rent", "new_amount": -3}, {"bill": "Rent", "new_amount": "x"},
    {"bill": "Rent", "new_date": iso(5), "occurrence_date": iso(40)},
])
def test_bill_change_refusals(monkeypatch, args):
    res = run("what_if_bill_change", args, monkeypatch)
    assert set(res) == {"error"} and res["error"]


def test_bill_ambiguous_name_refused(monkeypatch):
    bills = _bills() + [_bill("Rent top-up", 10.0, 6)]
    res = run("what_if_bill_change", {"bill": "ren", "new_amount": 5}, monkeypatch, bills=bills)
    assert "error" in res and "Rent" in res["error"]


# 3. instalments

def test_instalments_split_and_sides(monkeypatch):
    res = run("what_if_instalments",
              {"dates": [iso(3), iso(11), iso(18)], "total": 300, "label": "Sofa"}, monkeypatch)
    assert "error" not in res
    assert [i["amount"]["raw"] for i in res["instalments"]] == [100.0, 100.0, 100.0]
    assert [i["side_of_payday"] for i in res["instalments"]] == ["before", "on or after", "on or after"]
    assert len(res["bills_crossing_payday"]) == 2
    assert res["lowest_expected_balance"]["change"]["raw"] == pytest.approx(-100.0)
    assert res["assumptions"] and "No fees" in res["assumptions"]
    assert res["summary"].startswith("If ")
    assert_copy(res["summary"])


def test_instalments_remainder_on_first_and_outside_listed(monkeypatch):
    res = run("what_if_instalments", {"dates": [iso(2), iso(4), iso(80)], "total": 100}, monkeypatch)
    assert [i["amount"]["raw"] for i in res["instalments"]] == [33.34, 33.33]
    assert len(res["instalments_not_covered"]) == 1 and "not counted" in res["summary"]


def test_instalments_named_account_can_run_short(monkeypatch):
    res = run("what_if_instalments", {"dates": [iso(2), iso(3)], "amount_each": 900, "account": "Main"}, monkeypatch)
    assert res["account"] == "Main"
    assert "Main" in {r["account"] for r in res["accounts_short"]["if_so"]}


@pytest.mark.parametrize("args", [
    {"dates": [iso(3)], "total": 100}, {"dates": [iso(3), iso(4)]},
    {"dates": [iso(3), iso(4)], "total": 100, "amount_each": 50},
    {"dates": [iso(3), "bad"], "total": 100}, {"dates": [iso(-2), iso(3)], "total": 100},
    {"dates": [iso(3), iso(4)], "total": 0}, {"dates": [iso(i) for i in range(1, 15)], "total": 100},
    {"dates": [iso(3), iso(4)], "total": 100, "account": "Nope"}, {"dates": "x", "total": 1},
])
def test_instalment_refusals(monkeypatch, args):
    res = run("what_if_instalments", args, monkeypatch)
    assert set(res) == {"error"} and res["error"]


# shared: no writes, bounds, registration, decline wording

CALLS = {
    "what_if_pay_amount": {"change": -200},
    "what_if_bill_change": {"bill": "Rent", "new_date": iso(12)},
    "what_if_instalments": {"dates": [iso(3), iso(11)], "total": 200},
}


@pytest.mark.parametrize("tool", NAMES)
def test_nothing_is_written(monkeypatch, tool):
    import app.routers.analytics as analytics
    import app.services.data_version as dv
    writes = []
    verbs = {"insert_one", "update_one", "replace_one", "delete_one", "delete_many", "update_many",
             "bulk_write", "insert_many", "find_one_and_update"}

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            if name in verbs:
                def boom(*a, **k):
                    writes.append(name)
                    raise AssertionError(f"write {name}")
                return boom
            return getattr(self.inner, name)

    _wire(monkeypatch)
    monkeypatch.setattr(analytics, "preferences_col", Spy(analytics.preferences_col))
    monkeypatch.setattr(analytics, "cashflow_cache_col", Spy(analytics.cashflow_cache_col))
    bumps = []
    for fn in ("bump", "bump_data_version", "invalidate"):
        if hasattr(dv, fn):
            monkeypatch.setattr(dv, fn, lambda *a, _f=fn, **k: bumps.append(_f))
    res = asyncio.run(execute_tool(UID, tool, CALLS[tool]))
    assert "error" not in res and not writes and not bumps


@pytest.mark.parametrize("tool", NAMES)
def test_registered_for_penny_not_the_connector(tool):
    assert tool in {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert tool not in {t["function"]["name"] for t in mcp_module.MCP_TOOLS}
    assert tool not in mcp_module.TOOL_SCOPES


def test_descriptions_decline_combined_life_scenarios_and_advice():
    for t in TOOL_SCHEMAS:
        if t["function"]["name"] in NAMES:
            d = t["function"]["description"]
            assert "only one of these what-ifs at a time" in d and "does not model life events" in d
            assert "no advice" in d and "never suggest investing" in d
            assert "—" not in d


def test_horizon_bound_on_instalments(monkeypatch):
    res = run("what_if_instalments", {"dates": [iso(3), iso(34)], "total": 100}, monkeypatch)
    assert "error" not in res
    assert len(res["instalments"]) + len(res["instalments_not_covered"]) == 2


def test_end_of_window_boundary_is_consistent(monkeypatch):
    # next period ends 1 Nov (day 20): that day belongs to the following period, so it is refused / not covered
    assert "error" in run("what_if_bill_change", {"bill": "Rent", "new_date": iso(20)}, monkeypatch)
    res = run("what_if_instalments", {"dates": [iso(3), iso(20)], "total": 100}, monkeypatch)
    assert len(res["instalments"]) == 1 and len(res["instalments_not_covered"]) == 1
