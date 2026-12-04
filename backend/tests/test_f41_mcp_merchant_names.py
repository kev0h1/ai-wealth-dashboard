"""F41: MCP merchant names come only from the cleaned merchant name, and the
transaction-row filter drops partial, mixed and single row-shaped entries."""
import json
from pathlib import Path

from app.services import penny_tools
from app.services.mcp_mask import mask_output

CANARY = "CARD PAYMENT TO RAWBANK REF 9981 CANARY-XYZ"


def test_top_merchants_uses_cleaned_name_only():
    rows = [
        {"merchant_name": "Tesco", "description": CANARY, "amount": 10},
        {"description": CANARY, "amount": 5},
    ]
    out = penny_tools._top_merchants(rows, 5)
    assert {m["merchant"] for m in out} == {"Tesco", "Other"}
    assert CANARY not in json.dumps(out)


def test_no_description_fallback_in_merchant_paths():
    src = Path(penny_tools.__file__).read_text()
    body = src.split("def _top_merchants")[1][:500]
    assert 'get("description")' not in body
    row = src.split("def _row_to_txn")[1][:400]
    assert 'get("description")' not in row


def test_masked_output_has_no_canary():
    res = {"top_merchants": penny_tools._top_merchants([{"description": CANARY, "amount": 3}]),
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
