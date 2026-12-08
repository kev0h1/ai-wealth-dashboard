"""G520: what_if_payday, the read-only hypothetical pay date."""
import asyncio
import re
from datetime import timedelta

import pytest

import app.routers.mcp as mcp_module
from app.services.penny_tools import TOOL_SCHEMAS, execute_tool
from test_pooled_walk import TODAY, UID, _wire

# Fixture: today 12 Oct 2026 (Monday), confirmed payday day 10 = 22 Oct, Salary 2000 on that day.
# Counted bills: Rent 2, Move to Joint 3 (pooled transfer, dropped from the pooled walk), Gym 5,
# Coffee club 5, Council tax 10 (on payday).


def run(d, monkeypatch, **kw):
    _wire(monkeypatch, **kw)
    return asyncio.run(execute_tool(UID, "what_if_payday", {"date": d}))


def iso(days):
    return (TODAY + timedelta(days=days)).isoformat()


def names(rows):
    return [r["name"] for r in rows]


def test_earlier_payday_moves_bills_after_it(monkeypatch):
    res = run(iso(4), monkeypatch)  # Friday 16 Oct
    assert names(res["bills_before"]) == ["Rent", "Move to Joint"]
    assert "Gym" in names(res["bills_on_or_after"]) and "Council tax" in names(res["bills_on_or_after"])
    assert names(res["moved_into_this_period"]) == []
    assert sorted(names(res["moved_into_next_period"])) == ["Amex charge", "Coffee club", "Gym"]
    first = res["bills_before"][0]
    assert first["expected_date"] == iso(2) and first["weekday"] == "Wednesday" and first["days_away"] == 2
    assert res["if_pay_lands_on"]["weekday"] == "Friday" and res["if_pay_lands_on"]["days_away"] == 4
    assert res["current_expected_payday"]["date"] == iso(10)
    assert res["expected_pay"]["raw"] == 2000.0


def test_low_point_is_recomputed(monkeypatch):
    early = run(iso(4), monkeypatch)["lowest_expected_balance"]
    cur = early["current_prediction"]["raw"]
    assert early["if_pay_lands_then"]["raw"] > cur  # fewer bills fall before pay
    assert early["change"]["raw"] == pytest.approx(early["if_pay_lands_then"]["raw"] - cur)
    same = run(iso(10), monkeypatch)["lowest_expected_balance"]
    assert same["change"]["raw"] == 0 and same["if_pay_lands_then"]["raw"] == cur


def test_later_payday_pulls_a_bill_into_this_period(monkeypatch):
    res = run(iso(12), monkeypatch)
    assert "Council tax" in names(res["bills_before"])
    assert names(res["moved_into_this_period"]) == ["Council tax"]
    assert res["lowest_expected_balance"]["change"]["raw"] <= 0


def test_shortfall_reported_when_an_account_runs_short(monkeypatch):
    bills = None
    from test_pooled_walk import _bill, _bills
    bills = _bills() + [_bill("Big bill", 5000.0, 3)]
    res = run(iso(6), monkeypatch, bills=bills)
    assert res["accounts_short"]["if_pay_lands_then"]
    assert "run short" in res["summary"]


@pytest.mark.parametrize("bad", ["", "nonsense", iso(0), iso(-3), iso(36), iso(90)])
def test_out_of_range_or_malformed_dates_are_refused(monkeypatch, bad):
    res = run(bad, monkeypatch)
    assert set(res) == {"error"} and res["error"]


def test_copy_is_hedged_and_advice_free(monkeypatch):
    res = run(iso(4), monkeypatch)
    text = res["summary"]
    assert text.startswith("If your pay")
    assert "not promises" in text and "nothing in the app has changed" in text
    assert "—" not in text and "–" not in text
    assert not re.search(r"\bshould\b|\brecommend|\badvise", text.lower())
    assert res["hypothetical"] is True and res["changes_nothing"] is True


def test_nothing_is_written(monkeypatch):
    import app.routers.analytics as analytics
    writes = []

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            if name in {"insert_one", "update_one", "replace_one", "delete_one", "delete_many", "update_many",
                        "bulk_write", "insert_many", "find_one_and_update"}:
                def boom(*a, **k):
                    writes.append(name)
                    raise AssertionError(f"write {name}")
                return boom
            return getattr(self.inner, name)

    import app.services.data_version as dv
    _wire(monkeypatch)
    monkeypatch.setattr(analytics, "preferences_col", Spy(analytics.preferences_col))
    monkeypatch.setattr(analytics, "cashflow_cache_col", Spy(analytics.cashflow_cache_col))
    bumps = []
    for fn in ("bump", "bump_data_version", "invalidate"):
        if hasattr(dv, fn):
            monkeypatch.setattr(dv, fn, lambda *a, _f=fn, **k: bumps.append(_f))
    res = asyncio.run(execute_tool(UID, "what_if_payday", {"date": iso(4)}))
    assert "error" not in res and not writes and not bumps


def test_registered_for_penny_but_not_the_connector():
    assert "what_if_payday" in {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert "what_if_payday" not in {t["function"]["name"] for t in mcp_module.MCP_TOOLS}
    assert "what_if_payday" not in mcp_module.TOOL_SCOPES


def test_edit_follow_up_names_the_existing_propose_tool(monkeypatch):
    res = run(iso(4), monkeypatch)
    edit = res["edit_expected_pay_date"]
    assert edit["tool"] == "propose_edit_occurrence" and edit["new_date"] == iso(4) and edit["scope"] == "one"
