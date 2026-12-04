"""Subprocess runner for test_f41_mcp_canary_sweep.py. One event loop for the
whole run (the app's Motor client binds to a single loop), a disposable
wealth_test_* database named by the parent, guarded drop at the end. Prints
{tool: masked_output_json} for every MCP-exposed tool."""
import asyncio
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import json
import os
import sys
from datetime import datetime, timedelta
from uuid import uuid4

CANARY = sys.argv[1]
ARGS = json.loads(sys.argv[2])


async def main():
    from app.core.config import MONGO_DB
    assert MONGO_DB.startswith("wealth_test_"), MONGO_DB
    from app.db.collections import accounts_col, transactions_col, db
    from app.db.guard import guarded_drop_database
    from app.routers.mcp import MCP_TOOLS
    from app.services import penny_tools
    from app.services.mcp_mask import mask_output

    uid = f"f41-{uuid4().hex}@example.test"
    account = f"acc-{uuid4().hex}"
    now = datetime.utcnow()
    await accounts_col.insert_one({"_id": account, "user_id": uid, "name": "Current", "currency": "GBP",
                                   "balance": 900.0, "type": "TRANSACTION", "provider": "TrueLayer", "provider_id": "p1", "status": "connected"})
    docs = []
    for m in range(5):
        for amt, typ in ((15.0, "debit"), (2500.0, "credit")):
            docs.append({"_id": f"t-{uuid4().hex}", "user_id": uid, "account_id": account,
                         "date": now - timedelta(days=30 * m + 3), "amount": amt, "currency": "GBP",
                         "description": CANARY, "category": "Entertainment" if typ == "debit" else "Income",
                         "transaction_type": typ, "provider": "TrueLayer"})
    await transactions_col.insert_many(docs)
    out = {}
    try:
        for t in MCP_TOOLS:
            name = t["function"]["name"]
            args = dict(ARGS.get(name, {}))
            if name in ("get_fill_candidates", "plan_consolidation"):
                args = {"account_id_or_name" if name == "get_fill_candidates" else "target_account_id_or_name": account}
            raw_in = await penny_tools.execute_tool(uid, name, args)
            raw_mcp = await penny_tools.execute_tool_for_mcp(uid, name, args)
            out[name] = {
                "in_app": json.dumps(raw_in, default=str),
                "mcp": json.dumps(mask_output(name, raw_mcp), default=str),
            }
    finally:
        await guarded_drop_database(db.client, db.name)
    print("F41_JSON=" + json.dumps(out))


asyncio.run(main())
