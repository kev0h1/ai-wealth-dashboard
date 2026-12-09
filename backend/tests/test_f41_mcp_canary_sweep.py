"""F41 sweep: every MCP-exposed tool, run against a seeded user whose bank
text is a canary (description only, no merchant_name), must never put the
canary in its masked connector output. Also a classification gate: a new MCP
tool must be added to REVIEWED below, so its free-text keys get a deliberate
treatment."""
import asyncio
import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import MONGO_DB, MONGO_URI
from app.routers.mcp import MCP_TOOLS
from app.services import penny_tools
from app.services.mcp_mask import mask_output

CANARY = "ZQXCANARY RAWBANK 55231"

# Tool -> treatment of its free-text/name keys (see the F41 board note).
REVIEWED = {
    "get_safe_to_spend", "get_upcoming_bills", "get_accounts", "get_spend_verdict",
    "get_savings_position", "get_debt_position", "get_goals", "get_investment_value",
    "check_affordability", "get_category_spend", "get_insights", "explain",
    "get_tax_position", "get_today_brief", "get_recurring_payments",
    "get_account_activity", "get_mirror", "get_fill_candidates", "calculate",
    "preview_trend_intent", "plan_consolidation", "get_set_asides",
    "get_payday_plan", "get_pay_split", "preview_goal_schedule",
    "get_spend_by_weekday", "get_grow_ladder",  # G528
}

_ARGS = {
    "check_affordability": {"amount": 20},
    "explain": {"topic": "safe_to_spend"},
    "calculate": {"expression": "1+1"},
    "preview_trend_intent": {"category": "Eating Out", "answer": "one_off"},
}

TOOL_NAMES = [t["function"]["name"] for t in MCP_TOOLS]


def test_every_mcp_tool_is_reviewed():
    assert set(TOOL_NAMES) == REVIEWED


@pytest.fixture(scope="module")
def sweep():
    """Run every MCP tool, in-app and over MCP, in one subprocess against a
    disposable wealth_test_* database (the app's Motor client is bound to a
    single event loop, so it cannot be driven from many asyncio.run calls)."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, MONGO_DB=f"wealth_test_f41sweep_{uuid4().hex[:8]}", FORBID_LIVE_QUEUE="1")
    proc = subprocess.run(
        [sys.executable, "tests/f41_sweep_runner.py", CANARY, json.dumps(_ARGS)],
        env=env, capture_output=True, text=True, timeout=240,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    line = next((l for l in proc.stdout.splitlines() if l.startswith("F41_JSON=")), None)
    assert line, proc.stderr[-1500:]
    return json.loads(line[len("F41_JSON="):])


@pytest.mark.parametrize("tool", TOOL_NAMES)
def test_canary_never_reaches_connector_output(tool, sweep):
    assert tool in sweep
    assert CANARY not in sweep[tool]["mcp"]


@pytest.mark.parametrize("tool", ["get_upcoming_bills", "get_recurring_payments", "get_account_activity", "get_fill_candidates"])
def test_control_in_app_unchanged_and_fixture_reaches_rows(tool, sweep):
    """Positive control: in-app Penny (unchanged) still carries the raw text for
    these tools, proving the fixture reaches real rows, while the same call
    over MCP is clean (asserted for every tool above)."""
    assert CANARY in sweep[tool]["in_app"]
    assert CANARY not in sweep[tool]["mcp"]
