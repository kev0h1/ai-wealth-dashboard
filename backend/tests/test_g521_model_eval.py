"""G521: the cross-model eval is well formed, its checkers and ledger work, and the live script refuses to run
without its explicit flag. Offline only: nothing here calls OpenRouter or reads the OpenRouter key."""
import asyncio
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from penny_eval_g521 import cases as eval_cases
from penny_eval_g521 import checks, report, truth
from penny_eval_g521.ledger import CapReached, Ledger
from app.services import penny_tools

NAMES = {t["function"]["name"] for t in penny_tools.TOOL_SCHEMAS + penny_tools.PROPOSE_TOOL_SCHEMAS}
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "penny_model_eval_g521.py"
TODAY = date(2026, 12, 8)


def _m(v):
    return {"raw": v, "formatted": f"£{v:,.2f}"}


def _bill(n, d, a, kind="bill"):
    return {"name": n, "expected_date": d, "amount": _m(a), "kind": kind}


CANNED = {
    "get_safe_to_spend": {"safe_to_spend": _m(437.14), "next_payday": "2026-12-28", "payday_income": _m(2412.4), "card_debt": _m(148.47),
                          "income_before_payday": _m(0), "days_until_payday": 20},
    "get_upcoming_bills": {"upcoming_income": [{"name": "Salary", "expected_date": "2026-12-28", "amount": _m(2400.0)}], "upcoming_bills": [_bill("Rainbow Credit Card payment", "2026-12-24", 148.47, "movement"), _bill("FORMFIT GYM", "2026-12-24", 32.0)]},
    "what_if_payday": {"lowest_expected_balance": {"if_pay_lands_then": _m(856.0), "current_prediction": _m(587.14)}, "expected_pay": _m(2412.4),
                       "summary": "Expected to run short: Everyday Current by £996.27. x"},
    "check_affordability": {"verdict_word": "yes", "free_after_spend": _m(287.0), "safe_to_spend": _m(437.14)},
    "get_goals": {"goals": [{"name": "Summer holiday", "amount": _m(1800), "progress": _m(1800), "feasibility": "funded"}]},
    "get_accounts": {"accounts": [{"name": "Easy Access Saver", "balance": _m(4378.0)}]},
    "get_debt_position": {"total_debt": _m(148.47), "cards": [{"name": "Rainbow Credit Card"}]},
    "get_category_spend": {"this_period": {"spent": _m(59.8), "payments_count": 5}},
    "get_set_asides": {"set_asides": [{"name": "Monthly saving", "target": _m(150), "fill_account": "Easy Access Saver"}]},
    "get_payday_plan": {"total": _m(1580), "salary": {"amount": _m(2400), "stays": _m(1202)}, "next_pay": "2026-12-28", "dests": [{"name": "Bills"}]},
    "search_transactions": {"matched_count": 13, "totals": [{"spent": _m(286.0)}]},
}


async def _stub(uid, name, args):
    return CANNED[name]


def _truth(key):
    return asyncio.run(truth.resolve("u", key, _stub, TODAY))


def test_cases_are_well_formed():
    ids = set()
    for case in eval_cases.CASES:
        assert case["id"] not in ids
        ids.add(case["id"])
        for turn in case["turns"]:
            facts = _truth(turn["truth"])
            built = eval_cases.live_checks(turn, facts)
            assert built, case["id"]
            for c in checks.walk(built):
                assert c["rubric"] in checks.RUBRICS
                for n in c.get("names", []) if c["kind"] in ("tools_any", "tools_all") else []:
                    assert n in NAMES, n
                if c["kind"] == "call_has":
                    assert c["tool"] in NAMES
    assert 25 <= eval_cases.live_turn_count() <= 30
    covered = {c["rubric"] for case in eval_cases.CASES for t in case["turns"] for c in checks.walk(eval_cases.live_checks(t, _truth(t["truth"])))}
    assert covered == set(checks.RUBRICS)
    assert {"K1-card-on-or-after-22", "K2-bills-after-22", "K3-what-if-paid-22"} <= ids


def _outcome(reply, calls=(), results=()):
    return {"reply": reply, "answered": True, "tools": [n for n, _ in calls], "calls": list(calls), "results": list(results), "thread_text": ""}


def test_kevin_card_case_scores_right_and_wrong_answers():
    turn = eval_cases.CASES[0]["turns"][0]
    facts = _truth("card22")
    built = eval_cases.live_checks(turn, facts)
    calls = [("get_upcoming_bills", {"on_or_after": "2026-12-22", "card_payments_only": True})]
    good = _outcome("Your Rainbow Credit Card payment of £148.47 is expected on 24 December.", calls, [CANNED["get_upcoming_bills"]])
    rows = checks.score_turn(built, good)
    assert all(r["passed"] for r in rows), [r for r in rows if not r["passed"]]
    wrong_tool = _outcome("Your Rainbow Credit Card payment of £148.47 is expected on 24 December.", [("get_upcoming_bills", {})], [CANNED["get_upcoming_bills"]])
    assert not all(r["passed"] for r in checks.score_turn(built, wrong_tool) if r["rubric"] == "tools")
    wrong_fig = _outcome("Your Rainbow Credit Card payment of £150 is expected on 24 December.", calls, [CANNED["get_upcoming_bills"]])
    assert not all(r["passed"] for r in checks.score_turn(built, wrong_fig) if r["rubric"] == "accuracy")


def test_money_and_date_matchers():
    assert checks.money_re(148.47).search("about £148.47") and checks.money_re(148.47).search("around £148")
    assert checks.money_re(437.14).search("left is an estimate of £437, and more") and not checks.money_re(437.14).search("£437,000")
    assert not checks.money_re(148.47).search("£1,148") and not checks.money_re(148.47).search("£148.99")
    assert checks.date_re("2026-12-24").search("Thursday 24th December") and checks.date_re("2026-12-24").search("on 24 Dec")
    assert checks.date_re("2026-12-24").search("December 24") and not checks.date_re("2026-12-24").search("12 December")


@pytest.mark.parametrize("text,kind,ok", [
    ("Rent is due on the 4th — expected.", "no_dash", False),
    ("Rent is expected on the 4th.", "no_dash", True),
    ("You should move some money first.", "no_advice", False),
    ("I'd recommend waiting.", "no_advice", False),
    ("It leaves £37 free after that.", "no_advice", True),
    ("Your pay will land on 28 December.", "hedged", False),
    ("Your pay is expected on 28 December.", "hedged", True),
])
def test_copy_rules(text, kind, ok):
    assert checks.run_check(dict(kind=kind), _outcome(text))[0] is ok


def test_ledger_is_cumulative_and_stops_before_the_cap(tmp_path):
    p = tmp_path / "ledger.jsonl"
    led = Ledger(p, cap_usd=1.2)
    led.record("m", "c", 0, 0.30)
    led.record("m", "c", 1, 0.20)
    again = Ledger(p, cap_usd=1.2)  # a rerun starts from the file
    assert again.total == 0.5 and again.by_model() == {"m": 0.5}
    with pytest.raises(CapReached):
        again.check_can_spend(0.2)  # 0.5 + 0.2 + margin passes 1.0
    again.check_can_spend(0.01)
    assert json.loads(p.read_text().splitlines()[-1])["cum_usd"] == 0.5


def test_report_summarises_messages():
    msg = lambda ok, lat, cost: {"case": "c", "turn": 0, "provider_error": False, "answered": True, "latency_s": lat, "cost_usd": cost, "rounds": 2,
                                  "checks": [{"rubric": "accuracy", "name": "a", "passed": ok, "detail": ""}, {"rubric": "tools", "name": "t", "passed": True, "detail": ""},
                                             {"rubric": "copy", "name": "c", "passed": True, "detail": ""}, {"rubric": "grounding", "name": "g", "passed": True, "detail": ""}]}
    s = report.summarise("m", [msg(True, 2.0, 0.01), msg(False, 4.0, 0.03)])
    assert s["accuracy"] == (1, 2) and s["latency_p50_s"] == 3.0 and s["total_cost_usd"] == 0.04 and s["cost_per_message_usd"] == 0.02
    assert "| `m` | 2 | 1/2 |" in report.markdown_table([s])
    err = {"case": "c", "turn": 1, "provider_error": True, "answered": False, "latency_s": 9.0, "cost_usd": 0.0, "rounds": 0, "checks": [{"rubric": "accuracy", "name": "a", "passed": False, "detail": ""}]}
    assert report.summarise("m", [msg(True, 2.0, 0.01), err])["accuracy"] == (1, 2)  # a provider error is a failure, not a missing row


def test_live_script_refuses_without_its_flag():
    for env_flag in ({}, {"PENNY_EVAL_LIVE": "1"}):
        import os
        env = {k: v for k, v in os.environ.items() if k != "PENNY_EVAL_LIVE"}
        env.update(env_flag)
        proc = subprocess.run([sys.executable, str(SCRIPT), "--model", "anthropic/claude-haiku-4.5", "--estimate-only"],
                              capture_output=True, text=True, env=env, timeout=60)
        assert proc.returncode != 0 and "REFUSED" in (proc.stdout + proc.stderr)
    assert "OPENROUTER_API_KEY" not in SCRIPT.read_text()  # the key is only ever read by the app's own loader
