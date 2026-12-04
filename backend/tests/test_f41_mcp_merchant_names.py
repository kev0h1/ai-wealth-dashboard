"""F41: MCP merchant names come only from the cleaned merchant name, and the
transaction-row filter drops partial, mixed and single row-shaped entries."""
import json
from pathlib import Path

from app.services import penny_tools
from app.services.mcp_mask import mask_output

CANARY = "CARD PAYMENT TO RAWBANK REF 9981 CANARY-XYZ"


def _mcp(fn, *a):
    tok = penny_tools._MCP_CALL.set(True)
    try:
        return fn(*a)
    finally:
        penny_tools._MCP_CALL.reset(tok)


ROWS = [
    {"merchant_name": "Tesco", "description": CANARY, "amount": 10},
    {"description": CANARY, "amount": 5},
]


def test_in_app_top_merchants_unchanged():
    out = penny_tools._top_merchants(ROWS, 5)
    assert {m["merchant"] for m in out} == {"Tesco", CANARY}
    assert penny_tools._top_merchants([{"amount": 1}], 5)[0]["merchant"] == "Unknown"


def test_mcp_top_merchants_cleaned_name_only():
    out = _mcp(penny_tools._top_merchants, ROWS, 5)
    assert {m["merchant"] for m in out} == {"Tesco", "Other"}
    assert CANARY not in json.dumps(out)


def test_name_fallback_in_app_vs_mcp():
    assert penny_tools._mcp_name(None, "RAW KEY 1") == "RAW KEY 1"
    assert penny_tools._mcp_name("Netflix", "RAW KEY 1") == "Netflix"
    assert _mcp(penny_tools._mcp_name, None, "RAW KEY 1", "Payment") == "Payment"
    assert _mcp(penny_tools._mcp_name, "Netflix", "RAW KEY 1", "Payment") == "Netflix"


def test_mcp_flag_is_reset_and_default_false():
    assert penny_tools._MCP_CALL.get() is False


def test_execute_tool_for_mcp_sets_flag(monkeypatch):
    import asyncio
    seen = {}

    async def fake(uid, name, args):
        seen["flag"] = penny_tools._MCP_CALL.get()
        return {}

    monkeypatch.setattr(penny_tools, "execute_tool", fake)
    asyncio.run(penny_tools.execute_tool_for_mcp("u", "x", {}))
    assert seen["flag"] is True and penny_tools._MCP_CALL.get() is False


def test_masked_output_has_no_canary():
    res = {"top_merchants": _mcp(penny_tools._top_merchants, [{"description": CANARY, "amount": 3}]),
           "top_transactions": [{"description": CANARY, "amount": 1, "date": "2026-01-01"}]}
    assert CANARY not in json.dumps(mask_output("get_category_spend", res))


def _txn(i=0):
    return {"description": f"x{i}", "amount": 1.0, "date": "2026-01-0%d" % (i + 1)}


def test_partial_list_dropped():
    out = mask_output("t", {"rows": [{"label": "ok", "spent": 1}, _txn()], "k": 1})
    assert "rows" not in out and out["k"] == 1


def test_mixed_list_dropped():
    out = mask_output("t", {"rows": [_txn(), {"merchant": "A", "amount": 2, "booking_date": "2026-01-02"}]})
    assert "rows" not in out


def test_single_transaction_dict_dropped():
    out = mask_output("t", {"last": _txn(), "n": 2})
    assert "last" not in out and out["n"] == 2


def test_aggregates_unaffected():
    res = {"top_merchants": [{"merchant": "Tesco", "spent": "£10"}],
           "series": [{"name": "Netflix", "typical_amount": "£10", "next_expected_date": "2026-02-01"}]}
    assert mask_output("t", res) == res


def test_series_keys_dropped_for_connector():
    out = mask_output("get_recurring_payments", {"series": [{"name": "Netflix", "key": "NETFLIX COM 8812"}]})
    assert out == {"series": [{"name": "Netflix"}]}
    out = mask_output("get_upcoming_bills", {"upcoming_bills": [{"name": "Rent", "key": "RAW REF"}]})
    assert out == {"upcoming_bills": [{"name": "Rent"}]}


def test_income_names_in_app_raw_mcp_clean():
    assert penny_tools._mcp_only_name("RAW PAYER 7", "Acme Ltd", "Income") == "RAW PAYER 7"
    assert _mcp(penny_tools._mcp_only_name, "RAW PAYER 7", "Acme Ltd", "Income") == "Acme Ltd"
    assert _mcp(penny_tools._mcp_only_name, "RAW PAYER 7", None, "Income") == "Income"


def test_today_brief_free_text_omitted_over_mcp_only():
    item = {"id": "1", "type": "move", "headline": f"Pay {CANARY}", "body": f"{CANARY} is due",
            "action": {"label": f"Cover {CANARY}", "route": "/upcoming"}}
    in_app = penny_tools._shape_companion_item(item)
    assert in_app["headline"] == f"Pay {CANARY}" and in_app["action"]["label"] == f"Cover {CANARY}"
    over_mcp = _mcp(penny_tools._shape_companion_item, item)
    assert CANARY not in json.dumps(over_mcp)
    assert over_mcp["action"]["route"] == "/upcoming"


def test_unresolved_largest_dropped_for_spend_verdict():
    res = {"unresolved": {"count": 2, "largest": {"display_name": CANARY, "amount": "£5", "date": "2026-01-01"}}}
    out = mask_output("get_spend_verdict", res)
    assert out == {"unresolved": {"count": 2}}


def test_plan_dest_bill_labels_neutral_over_mcp():
    dest = {"name": "Bills", "bills": [{"label": CANARY, "amount": 5}]}
    in_app = penny_tools._shape_plan_dest(dest)
    assert CANARY in json.dumps(in_app)
    assert CANARY not in json.dumps(_mcp(penny_tools._shape_plan_dest, dest))


def test_action_route_query_stripped_over_mcp_only():
    item = {"id": "1", "type": "move", "action": {"label": "x", "route": "/upcoming?day=2026-01-02&bill=RAW%20KEY"}}
    assert "bill=" in penny_tools._shape_companion_item(item)["action"]["route"]
    assert _mcp(penny_tools._shape_companion_item, item)["action"]["route"] == "/upcoming"


def test_safe_to_spend_income_key_dropped():
    out = mask_output("get_safe_to_spend", {"income_evidence": {"x": {"items": [{"key": CANARY, "payer": "Income"}]}}})
    assert CANARY not in json.dumps(out)


def test_spend_verdict_cause_names_neutral_over_mcp():
    causes = [{"name": CANARY, "amount": "£5"}]
    assert penny_tools._mcp_cause(causes) == causes
    out = _mcp(penny_tools._mcp_cause, causes)
    assert CANARY not in json.dumps(out) and out[0]["amount"] == "£5"


def test_reading_bill_name_neutral_over_mcp():
    text = f"Bang on pace. At this pace, your {CANARY} bill on Fri 5 Dec gets tight. Worth a look."
    assert penny_tools._mcp_reading(text) == text
    out = _mcp(penny_tools._mcp_reading, text)
    assert CANARY not in out and "a bill on Fri 5 Dec gets tight" in out
