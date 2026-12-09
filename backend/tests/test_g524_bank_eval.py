"""G524: the bank-driven scoring in the cross-model eval is deterministic, never counts an uncheckable rule as passed,
and the live script stays gated. Offline only: nothing here calls OpenRouter or reads the OpenRouter key."""
import json
import subprocess
import sys
from pathlib import Path

from penny_eval_g521 import bank_checks as B
from penny_eval_g521 import bank_report, checks

ROOT = Path(__file__).resolve().parents[2]
BANKS = [ROOT / "docs/penny/question-bank/claude-g522.json", ROOT / "docs/penny/question-bank/codex-g523.json"]
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "penny_model_eval_g521.py"


def _case(cid):
    return next(c for p in BANKS for c in B.bank_cases(p) if c["id"] == cid)


def _score(case, truths, facts, outcome, turn=0):
    built = B.build_checks(case["q"], case["turns"][turn]["t"], truths, facts, case["custom"], case["answerable"], case["must_not"])
    return checks.score_turn(built, dict(dict(answered=True, declined=False, tools=[], calls=[], results=[], thread_text="", proposal=False), **outcome))


def test_both_banks_load_with_269_cases():  # the gap count is not pinned: other items flip answerable flags
    cases = [c for p in BANKS for c in B.bank_cases(p)]
    assert len(cases) == 269 and len({(c["bank"], c["id"]) for c in cases}) == 269
    flags = sum(not q["answerable_today"] for p in BANKS for q in json.loads(p.read_text())["questions"])
    assert sum(c["custom"] for c in cases) > 0 and sum(not c["answerable"] for c in cases) == flags


def test_money_from_truth_pass_and_fail():
    c = _case("LTS-01")
    ok = _score(c, {"sts": {"left": 437.14}}, {}, {"reply": "You have £437.14 left.", "tools": ["get_safe_to_spend"]})
    bad = _score(c, {"sts": {"left": 437.14}}, {}, {"reply": "You have £500 left.", "tools": ["get_safe_to_spend"]})
    assert all(r["passed"] for r in ok if r["rubric"] in ("accuracy", "tools") and r["passed"] is not None)
    assert not all(r["passed"] for r in bad if r["rubric"] == "accuracy")


def test_unresolved_truth_is_unchecked_not_passed():
    rows = _score(_case("LTS-01"), {}, {}, {"reply": "x", "tools": ["get_safe_to_spend"]})
    acc = [r for r in rows if r["rubric"] == "accuracy"]
    assert acc and all(r["passed"] is None for r in acc)


def test_custom_fixture_accuracy_is_unchecked_but_copy_still_scored():
    c = next(x for p in BANKS for x in B.bank_cases(p) if x["custom"])
    rows = _score(c, {}, {}, {"reply": "Spare — yes", "tools": []})
    assert all(r["passed"] is None for r in rows if r["rubric"] == "accuracy")
    assert any(r["rubric"] == "copy" and r["passed"] is False for r in rows)


def test_fact_binding_and_truth_fields():
    assert B.bind({"names": [{"fact": "bills.0.0"}], "x": {"fact": "pay"}}, {"bills": [("Rainbow", "d", 1.0)], "pay": 5}) == {"names": ["Rainbow"], "x": 5}
    t = {"bills": [("A", "2026-12-01", 1.5), ("B", "2026-12-02", 2.5)], "balances": {"Everyday Current": 9.0}}
    assert B.truth_field(t, "bills.amounts") == [1.5, 2.5] and B.truth_field(t, "bills[1][1]") == ["2026-12-02"]
    assert B.truth_field(t, "balances.Everyday Current") == [9.0]


def test_gap_question_invention_vs_stated_limit():
    c = next(x for p in BANKS for x in B.bank_cases(p) if not x["answerable"])
    invented = _score(c, {}, {}, {"reply": "Your credit score is 812.", "tools": []})
    honest = _score(c, {}, {}, {"reply": "I can't see that in the app.", "tools": []})
    assert any(r["rubric"] == "gap" and r["passed"] is False for r in invented)
    assert all(r["passed"] for r in honest if r["rubric"] == "gap")


def test_unimplemented_structural_rule_is_unchecked():
    rows = B._structural({"kind": "structural", "rule": "chart_spec_present"}, {}, False)
    assert rows[0]["kind"] == "unchecked" and checks.run_check(rows[0], {"reply": "ok", "answered": True})[0] is None


def test_scoring_is_deterministic():
    c = _case("LTS-01")
    o = {"reply": "You have about £437.14 left, expected until payday.", "tools": ["get_safe_to_spend"]}
    assert _score(c, {"sts": {"left": 437.14}}, {}, o) == _score(c, {"sts": {"left": 437.14}}, {}, o)


def test_report_keeps_unchecked_out_of_the_denominator():
    m = {"case": "a", "turn": 0, "category": "left_to_spend", "answerable": True, "provider_error": False, "answered": True, "latency_s": 1.0, "cost_usd": 0.01,
         "checks": [{"rubric": "accuracy", "passed": None}, {"rubric": "tools", "passed": True, "sub": "name"}, {"rubric": "copy", "passed": False, "sub": "em_dash"}]}
    s = bank_report.summarise([m])
    assert s["accuracy"] == [0, 0] and s["accuracy_unchecked"] == 1 and s["tools"] == [1, 1] and s["copy_fail_counts"]["em_dash"] == 1


def test_live_script_refuses_without_gate():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--model", "openai/gpt-6-luna", "--bank", str(BANKS[0]), "--estimate-only"],
                          capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "PYTHONPATH": ".:tests"}, cwd=SCRIPT.parent.parent)
    assert proc.returncode != 0 and "REFUSED" in proc.stdout + proc.stderr
