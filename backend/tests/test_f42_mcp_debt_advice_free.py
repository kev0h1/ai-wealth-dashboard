"""F42: MCP debt output carries facts only; Penny in-app keeps scenarios."""
import asyncio

from app.routers import mcp
from app.services import penny_tools
from app.services.mcp_mask import mask_output

REMOVED = {
    "scenario_b", "extra_to_clear", "transfer_routes", "refinance_options",
    "interest_saved", "net_saving", "break_even_weeks", "months_sooner",
}

PLAN = {
    "status": "ok",
    "totals": {"debt": 1200, "debt_free_month": "2027-09",
               "monthly_interest_now": 10, "potential_monthly_interest": 20,
               "verdict": "on_course"},
    "cards": [{
        "name": "Card A", "debt": 1200, "payoff_month": "2027-09",
        "monthly_interest_now": 10, "potential_monthly_interest": 20,
        "classification": "promo", "movement": {"monthly": 100, "basis": "x", "periods_used": 3},
        "rate_schedule": [{"from": "2026-01", "until": "2027-01", "apr_pct": 0,
                           "source": "user", "kind": "purchases"}],
    }],
    "scenario_b": {"months_sooner": 2, "interest_saved": 55, "debt_free_month": "2027-07", "note": "n"},
    "extra_to_clear": {"amount": 50, "debt_free_month": "2027-01", "horizon_months": 6},
    "refinance_options": [{"source_name": "A", "destination_name": "B", "transferable": 500,
                           "fee": 15, "interest_saved": 40, "net_saving": 25,
                           "window_months": 12, "break_even_weeks": 4}],
}


def _keys(node, acc):
    if isinstance(node, dict):
        for k, v in node.items():
            acc.add(k)
            _keys(v, acc)
    elif isinstance(node, list):
        for v in node:
            _keys(v, acc)
    return acc


def _run(monkeypatch):
    async def fake(uid):
        return PLAN
    monkeypatch.setattr(penny_tools, "get_debt_plan_cached", fake)
    return asyncio.run(penny_tools._exec_get_debt_position("u"))


def test_penny_in_app_unchanged(monkeypatch):
    raw = _run(monkeypatch)
    keys = _keys(raw, set())
    assert {"scenario_b", "extra_to_clear", "transfer_routes", "interest_saved",
            "net_saving", "break_even_weeks", "months_sooner"} <= keys


def test_mcp_debt_has_no_advice_fields_and_keeps_facts(monkeypatch):
    masked = mask_output("get_debt_position", _run(monkeypatch))
    keys = _keys(masked, set())
    assert not (keys & REMOVED)
    for kept in ("total_debt", "debt", "payoff_month", "monthly_interest_now",
                 "potential_monthly_interest", "rate_schedule", "until", "apr_pct"):
        assert kept in keys


def test_any_tool_drops_advice_keys_at_depth():
    out = mask_output("get_insights", {"insights": [{"x": {"interest_saved": "£1", "net_saving": 2, "ok": 1}}]})
    assert out == {"insights": [{"x": {"ok": 1}}]}


def test_server_instruction_not_advice():
    text = mcp.MCP_SERVER_INSTRUCTIONS
    assert "facts about the user's own data, not financial advice" in text
    assert "—" not in text
